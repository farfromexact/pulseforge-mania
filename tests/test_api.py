from __future__ import annotations

import asyncio
import hashlib
import io
import math
import os
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import audio as audio_module
from app import config, jobs, official_validator, storage
from app.audio import AudioInfo, ingest_upload
from app.main import create_app
from app.models import AnalysisResult, AnalysisStatus, JobStatus, TimingPoint
from app.official_validator import (
    EXPECTED_CALCULATOR_VERSION,
    OfficialValidationResult,
)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_root = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_ROOT", data_root)
    monkeypatch.setattr(config, "PROJECTS_ROOT", data_root / "projects")
    monkeypatch.setattr(config, "JOBS_ROOT", data_root / "jobs")
    monkeypatch.setattr(config, "FRONTEND_DIST", tmp_path / "missing-frontend")
    jobs.reset_job_manager(wait=True)

    async def fake_ingest(upload, destination_directory, *, progress=None):
        destination = destination_directory / "audio.mp3"
        destination.write_bytes(b"fake canonical audio")
        return AudioInfo(
            original_filename=upload.filename or "song.mp3",
            audio_filename="audio.mp3",
            audio_sha256="f" * 64,
            duration_ms=12_000,
            title="Embedded title",
            artist="Embedded artist",
        )

    monkeypatch.setattr("app.api.ingest_upload", fake_ingest)
    monkeypatch.setattr(
        official_validator,
        "validate_osu_file",
        lambda _path: OfficialValidationResult(
            available=False,
            valid=None,
            warnings=(
                "Official osu! validator sidecar is unavailable; "
                "internal structural validation was used.",
            ),
        ),
    )
    application = create_app(frontend_dist=tmp_path / "missing-frontend")
    with TestClient(application) as test_client:
        yield test_client
    jobs.reset_job_manager(wait=True)


def _create_project(client: TestClient) -> dict:
    response = client.post(
        "/api/projects",
        files={"file": ("song.mp3", b"placeholder", "audio/mpeg")},
        data={"title": "My Song", "artist": "The Artist", "creator": "Mapper"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _install_real_click_audio(
    project_id: str,
    *,
    seconds: float = 12.0,
    bpm: float = 120.0,
) -> str:
    path = storage.project_audio_path(project_id)
    sample_rate = 22_050
    samples = np.zeros(round(seconds * sample_rate), dtype=np.float32)
    click_length = round(0.04 * sample_rate)
    click_time = np.arange(click_length) / sample_rate
    envelope = np.exp(-click_time * 55)
    for index, beat_time in enumerate(np.arange(0.25, seconds, 60 / bpm)):
        start = round(beat_time * sample_rate)
        frequency = 1_300 if index % 4 == 0 else 850
        click = np.sin(2 * math.pi * frequency * click_time) * envelope
        end = min(samples.size, start + click.size)
        samples[start:end] += click[: end - start]
    samples += 0.02 * np.sin(
        2 * math.pi * 220 * np.arange(samples.size) / sample_rate
    )
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(
            (np.clip(samples, -1, 1) * 32_767).astype("<i2").tobytes()
        )
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = storage.load_manifest(project_id)
    storage.save_manifest(
        manifest.model_copy(
            update={
                "audio_sha256": fingerprint,
                "duration_ms": round(seconds * 1_000),
                "analysis_status": AnalysisStatus.PENDING,
                "analysis_error": None,
            }
        )
    )
    return fingerprint


def _wait_for_job(
    client: TestClient,
    job_id: str,
    *,
    timeout: float = 30.0,
) -> dict:
    deadline = time.monotonic() + timeout
    record: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        record = response.json()
        if record["status"] in {"complete", "error", "interrupted"}:
            return record
        time.sleep(0.02)
    pytest.fail(f"Analysis job did not finish before timeout: {record}")


def _mark_project_ready(project_id: str) -> None:
    manifest = storage.load_manifest(project_id)
    storage.save_analysis(
        project_id,
        AnalysisResult(
            analyzer_version=config.ANALYZER_VERSION,
            audio_sha256=manifest.audio_sha256,
            sample_rate=22_050,
            duration_ms=manifest.duration_ms,
            bpm=120,
            bpm_candidates=[60, 120, 240],
            offset_ms=0,
            meter=4,
            confidence=0.95,
            timing_points=[TimingPoint(offset_ms=0, bpm=120)],
        ),
    )
    storage.save_manifest(
        manifest.model_copy(
            update={
                "analysis_status": AnalysisStatus.COMPLETE,
                "timing_confirmed": True,
            }
        )
    )


def test_wav_conversion_and_ogg_passthrough(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample_rate = 16_000
    samples = (
        np.sin(2 * math.pi * 440 * np.arange(sample_rate) / sample_rate) * 8_000
    ).astype("<i2")
    source = io.BytesIO()
    with wave.open(source, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(samples.tobytes())
    wav_bytes = source.getvalue()

    class MemoryUpload:
        def __init__(self, filename: str, payload: bytes):
            self.filename = filename
            self.payload = payload
            self.position = 0

        async def read(self, size: int = -1) -> bytes:
            if self.position >= len(self.payload):
                return b""
            end = len(self.payload) if size < 0 else self.position + size
            chunk = self.payload[self.position : end]
            self.position += len(chunk)
            return chunk

    caller_thread = threading.get_ident()
    worker_threads: list[int] = []
    original_canonicalize = audio_module._canonicalize_staged

    def observed_canonicalize(*args):
        worker_threads.append(threading.get_ident())
        return original_canonicalize(*args)

    monkeypatch.setattr(audio_module, "_canonicalize_staged", observed_canonicalize)
    converted_dir = tmp_path / "converted"
    converted = asyncio.run(
        ingest_upload(MemoryUpload("tone.wav", wav_bytes), converted_dir)
    )
    assert converted.audio_filename == "audio.ogg"
    assert converted.duration_ms == pytest.approx(1_000, abs=30)
    ogg_bytes = (converted_dir / "audio.ogg").read_bytes()
    assert ogg_bytes.startswith(b"OggS")
    assert len(converted.audio_sha256) == 64

    passthrough_dir = tmp_path / "passthrough"
    passthrough = asyncio.run(
        ingest_upload(MemoryUpload("tone.ogg", ogg_bytes), passthrough_dir)
    )
    assert passthrough.audio_filename == "audio.ogg"
    assert (passthrough_dir / "audio.ogg").read_bytes() == ogg_bytes
    assert passthrough.audio_sha256 == converted.audio_sha256
    assert worker_threads
    assert all(thread_id != caller_thread for thread_id in worker_threads)


def test_project_import_list_detail_and_audio(client: TestClient) -> None:
    created = _create_project(client)
    project_id = created["manifest"]["id"]

    listing = client.get("/api/projects")
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [project_id]

    detail = client.get(f"/api/projects/{project_id}")
    assert detail.status_code == 200
    assert detail.json()["manifest"]["title"] == "My Song"
    assert detail.json()["analysis"] is None
    assert detail.json()["charts"] == []

    audio = client.get(f"/api/projects/{project_id}/audio")
    assert audio.status_code == 200
    assert audio.content == b"fake canonical audio"
    assert audio.headers["content-type"].startswith("audio/mpeg")

    assert client.get("/api/projects/does_not_exist").status_code == 404
    with pytest.raises(storage.InvalidIdentifier):
        storage.project_directory("../escape")


def test_analysis_job_persists_progress_and_timing_update(
    client: TestClient,
) -> None:
    created = _create_project(client)
    project_id = created["manifest"]["id"]
    fingerprint = _install_real_click_audio(project_id)
    submitted = client.post(f"/api/projects/{project_id}/analyze")
    assert submitted.status_code == 202
    job_id = submitted.json()["id"]

    manager = jobs.get_job_manager()
    process_id = None
    process_deadline = time.monotonic() + 10
    while time.monotonic() < process_deadline:
        process_id = manager.active_process_id
        if process_id is not None:
            break
        time.sleep(0.01)
    assert process_id is not None
    assert process_id != os.getpid()

    record = _wait_for_job(client, job_id)
    assert record["status"] == JobStatus.COMPLETE.value, record
    assert record["progress"] == 100

    detail = client.get(f"/api/projects/{project_id}").json()
    assert detail["manifest"]["analysis_status"] == "complete"
    assert detail["analysis"]["audio_sha256"] == fingerprint
    assert min(
        abs(detail["analysis"]["bpm"] - candidate)
        for candidate in (60, 120, 240)
    ) < 5

    timing = client.put(
        f"/api/projects/{project_id}/timing",
        json={
            "bpm": 150,
            "offset_ms": 100,
            "meter": 3,
            "timing_points": [],
            "confirmed": True,
        },
    )
    assert timing.status_code == 200, timing.text
    assert timing.json()["bpm"] == 150
    assert timing.json()["meter"] == 3
    assert timing.json()["needs_confirmation"] is False

    refreshed = client.get(f"/api/projects/{project_id}").json()
    assert refreshed["manifest"]["timing_confirmed"] is True

    generated = client.post(
        f"/api/projects/{project_id}/charts/generate",
        json={
            "profile": {
                "name": "API Smoke",
                "keys": 4,
                "difficulty": 4,
                "chaos": 30,
                "seed": 42,
            },
            "variants": 2,
        },
    )
    assert generated.status_code == 200, generated.text
    charts = generated.json()["charts"]
    assert len(charts) == 2
    assert all(chart["quality"]["hard_errors"] == [] for chart in charts)
    assert all(chart["quality"]["calculator_version"] is None for chart in charts)
    assert all(
        any("Official osu! validator" in warning for warning in chart["quality"]["warnings"])
        for chart in charts
    )
    chart_id = charts[0]["id"]

    locked = client.put(
        f"/api/projects/{project_id}/charts/{chart_id}/lock",
        json={"start_ms": 1_000, "end_ms": 3_000, "locked": True},
    )
    assert locked.status_code == 200, locked.text
    assert locked.json()["locked_ranges"]

    regenerated = client.post(
        f"/api/projects/{project_id}/charts/{chart_id}/regenerate",
        json={
            "start_ms": 3_000,
            "end_ms": 6_000,
            "adjustment": "chaotic",
            "seed": 99,
        },
    )
    assert regenerated.status_code == 200, regenerated.text
    assert regenerated.json()["revision"] == locked.json()["revision"] + 1

    osu = client.get(f"/api/projects/{project_id}/charts/{chart_id}/export.osu")
    assert osu.status_code == 200, osu.text
    assert b"osu file format v14" in osu.content
    assert b"Mode: 3" in osu.content

    osz = client.get(f"/api/projects/{project_id}/export.osz")
    assert osz.status_code == 200, osz.text
    assert osz.content.startswith(b"PK")

    duplicate = client.post(
        f"/api/projects/{project_id}/charts/generate",
        json={
            "profile": {
                "name": "API Smoke",
                "keys": 4,
                "difficulty": 4,
                "chaos": 30,
                "seed": 42,
            },
            "variants": 2,
        },
    )
    assert duplicate.status_code == 409, duplicate.text
    preserved = client.get(f"/api/projects/{project_id}/charts/{chart_id}")
    assert preserved.status_code == 200
    assert preserved.json()["revision"] == regenerated.json()["revision"]
    assert preserved.json()["locked_ranges"] == regenerated.json()["locked_ranges"]

    retimed = client.put(
        f"/api/projects/{project_id}/timing",
        json={
            "bpm": 151,
            "offset_ms": 110,
            "meter": 3,
            "timing_points": [],
            "confirmed": True,
        },
    )
    assert retimed.status_code == 200, retimed.text
    assert any("2 个旧谱面失效" in warning for warning in retimed.json()["warnings"])
    invalidated = client.get(f"/api/projects/{project_id}").json()
    assert invalidated["manifest"]["chart_ids"] == []
    assert invalidated["charts"] == []
    assert client.get(
        f"/api/projects/{project_id}/charts/{chart_id}/export.osu"
    ).status_code == 404
    assert client.get(f"/api/projects/{project_id}/export.osz").status_code == 409

    regenerated_after_timing = client.post(
        f"/api/projects/{project_id}/charts/generate",
        json={
            "profile": {
                "name": "API Smoke",
                "keys": 4,
                "difficulty": 4,
                "chaos": 30,
                "seed": 42,
            },
            "variants": 1,
        },
    )
    assert regenerated_after_timing.status_code == 200, regenerated_after_timing.text

    cached_analysis = storage.load_analysis(project_id)
    assert cached_analysis is not None
    checkpoint_directory = storage.analysis_checkpoints_directory(project_id)
    checkpoint_mtimes = {
        path.name: path.stat().st_mtime_ns
        for path in checkpoint_directory.glob("*.npz")
    }
    assert set(checkpoint_mtimes) == {
        "decode.npz",
        "hpss.npz",
        "onset.npz",
        "beat.npz",
    }
    storage.save_analysis(
        project_id,
        cached_analysis.model_copy(update={"analyzer_version": "legacy"}),
    )
    stale_cache = client.post(f"/api/projects/{project_id}/analyze")
    assert stale_cache.status_code == 202
    stale_job_id = stale_cache.json()["id"]
    stale_record = _wait_for_job(client, stale_job_id)
    assert stale_record["status"] == "complete", stale_record
    refreshed_analysis = storage.load_analysis(project_id)
    assert refreshed_analysis is not None
    assert refreshed_analysis.analyzer_version == config.ANALYZER_VERSION
    assert {
        path.name: path.stat().st_mtime_ns
        for path in checkpoint_directory.glob("*.npz")
    } == checkpoint_mtimes

    cached = client.post(f"/api/projects/{project_id}/analyze")
    assert cached.status_code == 202
    assert cached.json()["status"] == "complete"
    assert "缓存" in cached.json()["message"]

    storage.analysis_path(project_id).write_text("{broken", encoding="utf-8")
    recovered_cache = client.post(f"/api/projects/{project_id}/analyze")
    assert recovered_cache.status_code == 202
    recovered_record = _wait_for_job(client, recovered_cache.json()["id"])
    assert recovered_record["status"] == JobStatus.COMPLETE.value
    assert storage.load_analysis(project_id).analyzer_version == config.ANALYZER_VERSION


def test_analysis_process_shutdown_is_joined_and_resume_reuses_checkpoints(
    client: TestClient,
) -> None:
    created = _create_project(client)
    project_id = created["manifest"]["id"]
    _install_real_click_audio(project_id, seconds=60.0)

    submitted = client.post(f"/api/projects/{project_id}/analyze")
    assert submitted.status_code == 202
    job_id = submitted.json()["id"]
    manager = jobs.get_job_manager()
    checkpoint_directory = storage.analysis_checkpoints_directory(project_id)
    decode_path = checkpoint_directory / "decode.npz"

    deadline = time.monotonic() + 20
    process = None
    while time.monotonic() < deadline:
        with manager._lock:
            process = manager._active_process
        if process is not None and process.is_alive() and decode_path.is_file():
            break
        time.sleep(0.01)
    assert process is not None
    assert process.is_alive()
    assert process.pid != os.getpid()
    assert decode_path.is_file()
    preserved_mtimes = {
        path.name: path.stat().st_mtime_ns
        for path in checkpoint_directory.glob("*.npz")
    }
    assert preserved_mtimes

    started = time.monotonic()
    jobs.reset_job_manager(wait=False)
    assert time.monotonic() - started < 12
    assert not process.is_alive()
    interrupted = storage.load_job(job_id)
    assert interrupted.status == JobStatus.INTERRUPTED
    assert storage.load_manifest(project_id).analysis_status == AnalysisStatus.PENDING

    resumed_response = client.post(f"/api/projects/{project_id}/analyze")
    assert resumed_response.status_code == 202
    resumed = _wait_for_job(client, resumed_response.json()["id"], timeout=45)
    assert resumed["status"] == JobStatus.COMPLETE.value, resumed
    assert set(path.name for path in checkpoint_directory.glob("*.npz")) == {
        "decode.npz",
        "hpss.npz",
        "onset.npz",
        "beat.npz",
    }
    assert {
        path.name: path.stat().st_mtime_ns
        for path in checkpoint_directory.glob("*.npz")
        if path.name in preserved_mtimes
    } == preserved_mtimes
    result = storage.load_analysis(project_id)
    assert result is not None
    assert result.analyzer_version == config.ANALYZER_VERSION


def test_analysis_process_no_progress_watchdog(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _create_project(client)
    project_id = created["manifest"]["id"]
    _install_real_click_audio(project_id, seconds=20.0)
    monkeypatch.setattr(config, "ANALYSIS_WORKER_STALL_TIMEOUT_SECONDS", 0.001)

    submitted = client.post(f"/api/projects/{project_id}/analyze")
    assert submitted.status_code == 202
    record = _wait_for_job(client, submitted.json()["id"], timeout=15)
    assert record["status"] == JobStatus.ERROR.value
    assert "no progress" in (record["error"] or "")
    assert jobs.get_job_manager().active_process_id is None


def test_official_sidecar_generation_registration_and_export_revalidation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _create_project(client)
    project_id = created["manifest"]["id"]
    _mark_project_ready(project_id)

    validated_paths: list[Path] = []

    def valid_sidecar(path: Path) -> OfficialValidationResult:
        source = Path(path)
        assert source.is_file()
        assert source.parent == storage.project_directory(project_id).resolve()
        payload = source.read_text(encoding="utf-8")
        assert payload.startswith("osu file format v14")
        assert "\nMode: 3\n" in payload
        validated_paths.append(source)
        return OfficialValidationResult(
            available=True,
            valid=True,
            star_rating=3.75,
            calculator_version=EXPECTED_CALCULATOR_VERSION,
        )

    monkeypatch.setattr(official_validator, "validate_osu_file", valid_sidecar)
    generated = client.post(
        f"/api/projects/{project_id}/charts/generate",
        json={
            "profile": {
                "name": "Official valid",
                "keys": 4,
                "difficulty": 5,
                "chaos": 25,
                "seed": 17,
            },
            "variants": 2,
        },
    )

    assert generated.status_code == 200, generated.text
    charts = generated.json()["charts"]
    assert len(charts) == 2
    assert len(validated_paths) == 2
    assert all(not path.exists() for path in validated_paths)
    assert all(chart["quality"]["star_rating"] == pytest.approx(3.75) for chart in charts)
    assert all(
        chart["quality"]["calculator_version"] == EXPECTED_CALCULATOR_VERSION
        for chart in charts
    )
    chart_id = charts[0]["id"]

    # A persisted result from the pinned calculator is reused for both export
    # formats, rather than paying the sidecar cost again.
    assert client.get(
        f"/api/projects/{project_id}/charts/{chart_id}/export.osu"
    ).status_code == 200
    assert client.get(f"/api/projects/{project_id}/export.osz").status_code == 200
    assert len(validated_paths) == 2

    # A stale calculator result is refreshed once and saved before export.
    stale = storage.load_chart(project_id, chart_id)
    storage.save_chart(
        stale.model_copy(
            update={
                "quality": stale.quality.model_copy(
                    update={"calculator_version": "ppy.osu.Game/old"}
                )
            }
        )
    )
    refreshed = client.get(
        f"/api/projects/{project_id}/charts/{chart_id}/export.osu"
    )
    assert refreshed.status_code == 200, refreshed.text
    assert len(validated_paths) == 3
    persisted = storage.load_chart(project_id, chart_id)
    assert persisted.quality.calculator_version == EXPECTED_CALCULATOR_VERSION
    assert persisted.quality.star_rating == pytest.approx(3.75)

    # Batch registration remains atomic when any generated variant fails the
    # official validator: even the preceding valid variant stays unregistered.
    original_ids = storage.load_manifest(project_id).chart_ids
    batch_results = iter(
        [
            OfficialValidationResult(
                available=True,
                valid=True,
                star_rating=2.1,
                calculator_version=EXPECTED_CALCULATOR_VERSION,
            ),
            OfficialValidationResult(
                available=True,
                valid=False,
                errors=("synthetic official rejection",),
                calculator_version=EXPECTED_CALCULATOR_VERSION,
            ),
        ]
    )
    batch_calls = 0

    def batch_sidecar(path: Path) -> OfficialValidationResult:
        nonlocal batch_calls
        assert Path(path).is_file()
        batch_calls += 1
        return next(batch_results)

    monkeypatch.setattr(official_validator, "validate_osu_file", batch_sidecar)
    rejected_batch = client.post(
        f"/api/projects/{project_id}/charts/generate",
        json={
            "profile": {
                "name": "Official atomic rejection",
                "keys": 4,
                "difficulty": 6,
                "chaos": 40,
                "seed": 991,
            },
            "variants": 2,
        },
    )
    assert rejected_batch.status_code == 422, rejected_batch.text
    assert "synthetic official rejection" in rejected_batch.text
    assert batch_calls == 2
    assert storage.load_manifest(project_id).chart_ids == original_ids
    assert len(storage.list_charts(project_id)) == len(original_ids)

    # Export persists an official rejection, refuses both formats, and reuses
    # that current-version invalid result on subsequent attempts.
    stale = storage.load_chart(project_id, chart_id)
    storage.save_chart(
        stale.model_copy(
            update={
                "quality": stale.quality.model_copy(
                    update={"calculator_version": "ppy.osu.Game/old"}
                )
            }
        )
    )
    invalid_calls = 0

    def invalid_sidecar(path: Path) -> OfficialValidationResult:
        nonlocal invalid_calls
        assert Path(path).is_file()
        invalid_calls += 1
        return OfficialValidationResult(
            available=True,
            valid=False,
            errors=("export rejected by official validator",),
            calculator_version=EXPECTED_CALCULATOR_VERSION,
        )

    monkeypatch.setattr(official_validator, "validate_osu_file", invalid_sidecar)
    rejected_osu = client.get(
        f"/api/projects/{project_id}/charts/{chart_id}/export.osu"
    )
    assert rejected_osu.status_code == 422, rejected_osu.text
    assert "export rejected by official validator" in rejected_osu.text
    assert invalid_calls == 1
    persisted_invalid = storage.load_chart(project_id, chart_id)
    assert any(
        "export rejected by official validator" in error
        for error in persisted_invalid.quality.hard_errors
    )

    rejected_osz = client.get(f"/api/projects/{project_id}/export.osz")
    assert rejected_osz.status_code == 422, rejected_osz.text
    assert invalid_calls == 1


def test_local_cors_and_health(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    local = client.options(
        "/api/projects",
        headers={
            "Origin": "http://127.0.0.1:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert local.status_code == 200
    assert local.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"

    external = client.options(
        "/api/projects",
        headers={
            "Origin": "https://example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in external.headers
