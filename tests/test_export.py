from __future__ import annotations

import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import pytest

from backend.app import official_validator
from backend.app.engine import (
    ChartValidationError,
    build_osz,
    generate_charts,
    package_osz,
    serialize_osu,
)
from backend.app.models import (
    AnalysisResult,
    BeatPoint,
    CandidateNote,
    ChartProfile,
    ProjectManifest,
    TimingPoint,
)
from backend.app.official_validator import validate_osu_file


def make_analysis() -> AnalysisResult:
    return AnalysisResult(
        audio_sha256="b" * 64,
        sample_rate=44_100,
        duration_ms=12_000,
        bpm=120,
        bpm_candidates=[60, 120, 240],
        offset_ms=0,
        meter=4,
        confidence=0.9,
        beats=[
            BeatPoint(index=index, time_ms=index * 500, strength=0.8)
            for index in range(24)
        ],
        timing_points=[TimingPoint(offset_ms=0, bpm=120)],
        candidates=[
            CandidateNote(
                id=f"candidate-{index}",
                raw_time_ms=index * 250,
                snapped_time_ms=index * 250,
                beat=index / 2,
                bar=index // 8,
                subdivision=8,
                strength=0.8,
                confidence=0.9,
            )
            for index in range(48)
        ],
        analyzed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def make_manifest() -> ProjectManifest:
    return ProjectManifest(
        id="project-a",
        title="Deterministic Song",
        artist="Test Artist",
        creator="PulseForge",
        original_filename="audio.mp3",
        audio_filename="audio.mp3",
        audio_sha256="b" * 64,
        duration_ms=12_000,
    )


def test_osu_v14_serialization_is_deterministic_and_contains_holds() -> None:
    analysis = make_analysis()
    manifest = make_manifest()
    chart = generate_charts(
        manifest.id,
        analysis,
        ChartProfile(
            keys=4,
            difficulty=8,
            ln_ratio=0.5,
            chord_ratio=0.25,
            min_subdivision=16,
            seed=5,
        ),
    )[0]

    first = serialize_osu(manifest, analysis, chart)
    second = serialize_osu(manifest, analysis, chart)

    assert first == second
    assert first.startswith("osu file format v14\r\n")
    assert "\r\nMode: 3\r\n" in first
    assert "\r\nCircleSize:4\r\n" in first
    assert "\r\n[TimingPoints]\r\n0,500,4,2,0,100,1,0\r\n" in first
    assert ",128,0," in first
    assert "\r\n[HitObjects]\r\n" in first

    hit_objects = first.split("[HitObjects]\r\n", 1)[1].strip().splitlines()
    assert len(hit_objects) == len(chart.notes)
    for row in hit_objects:
        x = int(row.split(",", 1)[0])
        assert 0 <= x <= 511


def test_osz_packaging_is_byte_deterministic(tmp_path) -> None:
    analysis = make_analysis()
    manifest = make_manifest()
    charts = generate_charts(
        manifest.id,
        analysis,
        ChartProfile(keys=7, difficulty=6, min_subdivision=16, seed=8),
        variants=2,
    )
    audio_path = tmp_path / manifest.audio_filename
    audio_path.write_bytes(b"not-real-mp3-but-packaging-is-binary-safe")

    first = package_osz(manifest, analysis, charts, audio_path)
    second = package_osz(manifest, analysis, charts, audio_path)

    assert first == second
    with zipfile.ZipFile(BytesIO(first)) as archive:
        names = archive.namelist()
        assert manifest.audio_filename in names
        assert len([name for name in names if name.endswith(".osu")]) == 2
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in archive.infolist())

    output = tmp_path / "exports" / "chart.osz"
    assert build_osz(manifest, analysis, charts, audio_path, output) == output
    assert output.read_bytes() == first


def test_build_osz_streams_audio_and_keeps_fixed_timestamps(
    tmp_path,
    monkeypatch,
) -> None:
    analysis = make_analysis()
    manifest = make_manifest()
    charts = generate_charts(
        manifest.id,
        analysis,
        ChartProfile(keys=4, difficulty=5, min_subdivision=16, seed=2),
    )
    audio_path = tmp_path / manifest.audio_filename
    audio_path.write_bytes(b"stream-me" * 100_000)
    output = tmp_path / "exports" / "streamed.osz"

    def reject_read_bytes(self: Path) -> bytes:
        raise AssertionError(f"build_osz buffered a file with read_bytes(): {self}")

    monkeypatch.setattr(Path, "read_bytes", reject_read_bytes)
    assert build_osz(manifest, analysis, charts, audio_path, output) == output

    with zipfile.ZipFile(output) as archive:
        assert archive.read(manifest.audio_filename) == b"stream-me" * 100_000
        assert all(
            info.date_time == (1980, 1, 1, 0, 0, 0)
            for info in archive.infolist()
        )


def test_build_osz_rejects_manifest_audio_path_traversal(tmp_path) -> None:
    analysis = make_analysis()
    manifest = make_manifest().model_copy(
        update={"audio_filename": "../outside.mp3"}
    )
    charts = generate_charts(
        manifest.id,
        analysis,
        ChartProfile(keys=4, difficulty=5, min_subdivision=16, seed=2),
    )
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    (tmp_path / "outside.mp3").write_bytes(b"must-not-be-packaged")

    with pytest.raises(ValueError, match="plain filename"):
        build_osz(
            manifest,
            analysis,
            charts,
            project_dir,
            tmp_path / "escaped.osz",
        )


def test_export_rejects_unsorted_timing_points() -> None:
    analysis = make_analysis().model_copy(
        update={
            "timing_points": [
                TimingPoint(offset_ms=4_000, bpm=140),
                TimingPoint(offset_ms=0, bpm=120),
            ]
        }
    )
    manifest = make_manifest()
    chart = generate_charts(
        manifest.id,
        analysis,
        ChartProfile(min_subdivision=16),
    )[0]

    with pytest.raises(ChartValidationError, match="Timing points are not sorted"):
        serialize_osu(manifest, analysis, chart)


def test_official_validator_is_optional(tmp_path, monkeypatch) -> None:
    source = tmp_path / "chart.osu"
    source.write_text("osu file format v14", encoding="utf-8")
    monkeypatch.setattr(official_validator, "_validator_command", lambda: None)

    result = validate_osu_file(source)

    assert result.available is False
    assert result.valid is None
    assert result.calculator_version is None


def test_official_validator_fake_sidecar_protocol(tmp_path, monkeypatch) -> None:
    source = tmp_path / "chart.osu"
    source.write_text("osu file format v14", encoding="utf-8")
    sidecar = tmp_path / "fake validator.py"
    sidecar.write_text(
        "\n".join(
            [
                "import json",
                "print(json.dumps({",
                "    'valid': True,",
                "    'errors': [],",
                "    'warnings': ['fake warning'],",
                "    'star_rating': 4.25,",
                "    'calculator_version': 'fake-sidecar/1',",
                "}))",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(
        "PULSEFORGE_OSU_VALIDATOR",
        subprocess.list2cmdline([sys.executable, str(sidecar)]),
    )

    result = validate_osu_file(source)

    assert result.available is True
    assert result.valid is True
    assert result.errors == ()
    assert result.warnings == ("fake warning",)
    assert result.star_rating == pytest.approx(4.25)
    assert result.calculator_version == "fake-sidecar/1"


def test_official_validator_does_not_invent_missing_version(
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "chart.osu"
    source.write_text("osu file format v14", encoding="utf-8")
    sidecar = tmp_path / "fake validator without version.py"
    sidecar.write_text(
        "\n".join(
            [
                "import json",
                "print(json.dumps({",
                "    'valid': True,",
                "    'errors': [],",
                "    'warnings': [],",
                "    'star_rating': 2.5,",
                "}))",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(
        "PULSEFORGE_OSU_VALIDATOR",
        subprocess.list2cmdline([sys.executable, str(sidecar)]),
    )

    result = validate_osu_file(source)

    assert result.available is True
    assert result.valid is True
    assert result.star_rating == pytest.approx(2.5)
    assert result.calculator_version is None
