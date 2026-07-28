from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence, TypeVar

import numpy as np
from pydantic import BaseModel, ValidationError

from . import config
from .models import (
    AnalysisResult,
    Chart,
    JobRecord,
    ProjectDetail,
    ProjectManifest,
    utc_now,
)


_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$")
_NPZ_MEMBER_PATTERN = re.compile(r"^[A-Za-z0-9_]+\.npy$")
_JSON_LOCK = threading.RLock()
_PROJECT_LOCKS_GUARD = threading.Lock()
_PROJECT_LOCKS: dict[str, threading.RLock] = {}
ModelT = TypeVar("ModelT", bound=BaseModel)


class StorageError(RuntimeError):
    """Base class for recoverable on-disk project errors."""


class InvalidIdentifier(StorageError):
    pass


class RecordNotFound(StorageError):
    pass


class RecordConflict(StorageError):
    pass


class CorruptRecord(StorageError):
    pass


def ensure_roots() -> None:
    config.ensure_data_directories()


def make_id(prefix: str) -> str:
    safe_prefix = re.sub(r"[^A-Za-z0-9_-]", "", prefix).strip("_-") or "item"
    return f"{safe_prefix}_{uuid.uuid4().hex}"


def validate_id(value: str, *, kind: str = "identifier") -> str:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise InvalidIdentifier(f"Invalid {kind}")
    return value


@contextmanager
def project_lock(project_id: str) -> Iterator[None]:
    """Serialize read-modify-write transactions for one local project."""

    project_id = validate_id(project_id, kind="project id")
    with _PROJECT_LOCKS_GUARD:
        lock = _PROJECT_LOCKS.setdefault(project_id, threading.RLock())
    with lock:
        yield


def _contained_child(root: Path, *parts: str) -> Path:
    root = root.resolve()
    candidate = root.joinpath(*parts).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise InvalidIdentifier("Path escapes configured storage root") from exc
    return candidate


def project_directory(project_id: str) -> Path:
    return _contained_child(config.PROJECTS_ROOT, validate_id(project_id, kind="project id"))


def charts_directory(project_id: str) -> Path:
    return _contained_child(project_directory(project_id), "charts")


def project_manifest_path(project_id: str) -> Path:
    return _contained_child(project_directory(project_id), "manifest.json")


def analysis_path(project_id: str) -> Path:
    return _contained_child(project_directory(project_id), "analysis.json")


def analysis_checkpoints_directory(project_id: str) -> Path:
    return _contained_child(project_directory(project_id), "analysis-checkpoints")


def chart_path(project_id: str, chart_id: str) -> Path:
    chart_id = validate_id(chart_id, kind="chart id")
    return _contained_child(charts_directory(project_id), f"{chart_id}.json")


def job_path(job_id: str) -> Path:
    job_id = validate_id(job_id, kind="job id")
    return _contained_child(config.JOBS_ROOT, f"{job_id}.json")


def create_project_directory(project_id: str) -> Path:
    ensure_roots()
    path = project_directory(project_id)
    try:
        path.mkdir(parents=False, exist_ok=False)
    except FileExistsError as exc:
        raise StorageError(f"Project already exists: {project_id}") from exc
    charts_directory(project_id).mkdir(parents=False, exist_ok=False)
    return path


def remove_incomplete_project(project_id: str) -> None:
    """Remove only an uncommitted project directory created by this process."""

    path = project_directory(project_id)
    if path.exists() and not project_manifest_path(project_id).exists():
        shutil.rmtree(path)


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    with _JSON_LOCK:
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=f".{path.name}.",
                suffix=".tmp",
                dir=path.parent,
                delete=False,
            ) as handle:
                temporary_name = handle.name
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            for attempt in range(6):
                try:
                    os.replace(temporary_name, path)
                    break
                except PermissionError:
                    # Windows antivirus/indexers can briefly retain a handle to
                    # either side of an otherwise atomic replace. Keep the
                    # operation atomic and retry only this transient sharing
                    # violation; all other filesystem errors still fail fast.
                    if attempt == 5:
                        raise
                    time.sleep(0.01 * (2**attempt))
        finally:
            if temporary_name:
                try:
                    Path(temporary_name).unlink(missing_ok=True)
                except OSError:
                    pass


def write_npz(path: Path, arrays: dict[str, np.ndarray]) -> None:
    """Atomically write a bounded, pickle-free compressed NumPy checkpoint."""

    normalized = {key: np.asarray(value) for key, value in arrays.items()}
    total_bytes = sum(value.nbytes for value in normalized.values())
    if total_bytes > config.ANALYSIS_CHECKPOINT_MAX_ARRAY_BYTES:
        raise StorageError("Analysis checkpoint arrays exceed the configured size limit")

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    with _JSON_LOCK:
        try:
            with tempfile.NamedTemporaryFile(
                mode="w+b",
                prefix=f".{path.name}.",
                suffix=".tmp",
                dir=path.parent,
                delete=False,
            ) as handle:
                temporary_name = handle.name
                np.savez_compressed(handle, **normalized)
                handle.flush()
                os.fsync(handle.fileno())
                size = handle.tell()
            if size > config.ANALYSIS_CHECKPOINT_MAX_FILE_BYTES:
                raise StorageError("Analysis checkpoint file exceeds the configured size limit")
            os.replace(temporary_name, path)
        except (OSError, ValueError) as exc:
            raise StorageError(f"Unable to write analysis checkpoint: {path.name}") from exc
        finally:
            if temporary_name:
                try:
                    Path(temporary_name).unlink(missing_ok=True)
                except OSError:
                    pass


def load_npz(path: Path) -> dict[str, np.ndarray]:
    """Load every array eagerly so validation happens before the file closes."""

    path = Path(path)
    if not path.is_file():
        raise RecordNotFound(f"Analysis checkpoint not found: {path.name}")
    try:
        if path.stat().st_size > config.ANALYSIS_CHECKPOINT_MAX_FILE_BYTES:
            raise CorruptRecord(f"Analysis checkpoint is too large: {path.name}")
        # NPZ is a ZIP container. Inspect the central directory before NumPy
        # allocates or inflates members so a tiny corrupt/hostile cache cannot
        # expand past the checkpoint budget.
        with zipfile.ZipFile(path, mode="r", allowZip64=True) as archive:
            members = archive.infolist()
            if not 1 <= len(members) <= 32:
                raise CorruptRecord(
                    f"Analysis checkpoint has an invalid member count: {path.name}"
                )
            names = [member.filename for member in members]
            if len(names) != len(set(names)):
                raise CorruptRecord(
                    f"Analysis checkpoint contains duplicate members: {path.name}"
                )
            if any(
                member.is_dir()
                or not _NPZ_MEMBER_PATTERN.fullmatch(member.filename)
                or member.flag_bits & 0x1
                for member in members
            ):
                raise CorruptRecord(
                    f"Analysis checkpoint contains an invalid member: {path.name}"
                )
            expanded_bytes = sum(member.file_size for member in members)
            header_allowance = 4_096 * len(members)
            if (
                expanded_bytes
                > config.ANALYSIS_CHECKPOINT_MAX_ARRAY_BYTES + header_allowance
            ):
                raise CorruptRecord(
                    f"Analysis checkpoint expands beyond its limit: {path.name}"
                )
        with np.load(path, allow_pickle=False) as archive:
            arrays = {key: np.asarray(archive[key]).copy() for key in archive.files}
        total_bytes = sum(value.nbytes for value in arrays.values())
        if total_bytes > config.ANALYSIS_CHECKPOINT_MAX_ARRAY_BYTES:
            raise CorruptRecord(f"Analysis checkpoint expands beyond its limit: {path.name}")
        return arrays
    except CorruptRecord:
        raise
    except (
        OSError,
        ValueError,
        EOFError,
        OverflowError,
        MemoryError,
        RuntimeError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
    ) as exc:
        raise CorruptRecord(f"Analysis checkpoint is corrupt: {path.name}") from exc


def write_json(path: Path, value: BaseModel | dict[str, Any]) -> None:
    if isinstance(value, BaseModel):
        data = value.model_dump(mode="json")
    else:
        data = value
    payload = json.dumps(
        data,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8")
    _atomic_write(path, payload + b"\n")


def _load_model(path: Path, model_type: type[ModelT], *, label: str) -> ModelT:
    # API polling and the supervisor update JobRecord files concurrently.
    # Windows can otherwise surface a transient sharing violation between
    # os.replace and read_text even though every individual file is atomic.
    with _JSON_LOCK:
        if not path.is_file():
            raise RecordNotFound(f"{label} not found")
        try:
            raw = path.read_text(encoding="utf-8")
            return model_type.model_validate_json(raw)
        except (OSError, UnicodeError, ValidationError, ValueError) as exc:
            raise CorruptRecord(f"{label} is corrupt: {path.name}") from exc


def save_manifest(manifest: ProjectManifest) -> None:
    validate_id(manifest.id, kind="project id")
    write_json(project_manifest_path(manifest.id), manifest)


def load_manifest(project_id: str) -> ProjectManifest:
    return _load_model(
        project_manifest_path(project_id),
        ProjectManifest,
        label=f"Project {project_id}",
    )


def list_manifests() -> list[ProjectManifest]:
    ensure_roots()
    manifests: list[ProjectManifest] = []
    for path in config.PROJECTS_ROOT.glob("*/manifest.json"):
        try:
            project_id = path.parent.name
            validate_id(project_id, kind="project id")
            manifests.append(_load_model(path, ProjectManifest, label=f"Project {project_id}"))
        except StorageError:
            # A partially written/corrupt project must not make the whole library unusable.
            continue
    return sorted(manifests, key=lambda item: (item.updated_at, item.id), reverse=True)


def save_analysis(project_id: str, result: AnalysisResult) -> None:
    validate_id(project_id, kind="project id")
    write_json(analysis_path(project_id), result)


def load_analysis(project_id: str, *, required: bool = True) -> AnalysisResult | None:
    path = analysis_path(project_id)
    if not path.is_file() and not required:
        return None
    return _load_model(path, AnalysisResult, label=f"Analysis for {project_id}")


def save_chart(chart: Chart) -> None:
    validate_id(chart.project_id, kind="project id")
    validate_id(chart.id, kind="chart id")
    write_json(chart_path(chart.project_id, chart.id), chart)


def _load_chart_file(project_id: str, chart_id: str) -> Chart:
    chart = _load_model(
        chart_path(project_id, chart_id),
        Chart,
        label=f"Chart {chart_id}",
    )
    if chart.project_id != project_id:
        raise CorruptRecord(f"Chart {chart_id} belongs to another project")
    return chart


def load_chart(
    project_id: str,
    chart_id: str,
    *,
    require_registered: bool = True,
) -> Chart:
    with project_lock(project_id):
        if require_registered:
            manifest = load_manifest(project_id)
            if chart_id not in manifest.chart_ids:
                raise RecordNotFound(f"Chart {chart_id} is not active for project {project_id}")
        return _load_chart_file(project_id, chart_id)


def list_charts(project_id: str) -> list[Chart]:
    with project_lock(project_id):
        manifest = load_manifest(project_id)
        charts: list[Chart] = []
        seen: set[str] = set()
        for chart_id in manifest.chart_ids:
            if chart_id in seen:
                continue
            seen.add(chart_id)
            try:
                charts.append(_load_chart_file(project_id, chart_id))
            except (RecordNotFound, CorruptRecord):
                continue
        return sorted(charts, key=lambda chart: (chart.created_at, chart.id))


def register_generated_charts(
    project_id: str,
    charts: Sequence[Chart],
) -> ProjectManifest:
    """Atomically preflight, persist and register one generated chart batch."""

    if not charts:
        raise StorageError("No charts were generated")
    with project_lock(project_id):
        manifest = load_manifest(project_id)
        existing_ids = set(manifest.chart_ids)
        generated_ids: set[str] = set()
        for chart in charts:
            if chart.project_id != project_id:
                raise CorruptRecord(f"Chart {chart.id} belongs to another project")
            validate_id(chart.id, kind="chart id")
            if chart.id in generated_ids:
                raise RecordConflict(f"Generator returned duplicate chart id {chart.id}")
            generated_ids.add(chart.id)

        collisions = sorted(existing_ids & generated_ids)
        existing_profiles: dict[str, str] = {}
        for existing_id in manifest.chart_ids:
            try:
                existing = _load_chart_file(project_id, existing_id)
            except (RecordNotFound, CorruptRecord):
                continue
            key = existing.profile.model_dump_json()
            existing_profiles[key] = existing.id
        for chart in charts:
            profile_key = chart.profile.model_dump_json()
            existing_id = existing_profiles.get(profile_key)
            if existing_id and existing_id not in collisions:
                collisions.append(existing_id)
        if collisions:
            joined = ", ".join(sorted(set(collisions)))
            raise RecordConflict(
                "A chart with this deterministic profile already exists "
                f"({joined}). Keep the edited chart or choose a different seed."
            )

        # Files are written before registration. A crash can therefore leave an
        # unreachable orphan, but can never expose a partially written chart.
        for chart in charts:
            save_chart(chart)
        updated = manifest.model_copy(
            update={
                "chart_ids": [*manifest.chart_ids, *(chart.id for chart in charts)],
                "updated_at": utc_now(),
            }
        )
        save_manifest(updated)
        return updated


def persist_timing_and_invalidate_charts(
    project_id: str,
    result: AnalysisResult,
    *,
    confirmed: bool,
) -> tuple[ProjectManifest, list[str]]:
    """Commit timing safely, making every chart from the prior grid unreachable."""

    with project_lock(project_id):
        current = load_manifest(project_id)
        invalidated = list(dict.fromkeys(current.chart_ids))

        # Fail closed: unregister first and temporarily require confirmation.
        # A process interruption at any later point cannot export a chart built
        # against the previous timing map.
        safe_manifest = current.model_copy(
            update={
                "chart_ids": [],
                "timing_confirmed": False,
                "updated_at": utc_now(),
            }
        )
        save_manifest(safe_manifest)
        save_analysis(project_id, result)
        committed = safe_manifest.model_copy(
            update={
                "timing_confirmed": confirmed,
                "updated_at": utc_now(),
            }
        )
        save_manifest(committed)
        return committed, invalidated


def load_project_detail(project_id: str) -> ProjectDetail:
    with project_lock(project_id):
        return ProjectDetail(
            manifest=load_manifest(project_id),
            analysis=load_analysis(project_id, required=False),
            charts=list_charts(project_id),
        )


def project_audio_path(project_id: str) -> Path:
    manifest = load_manifest(project_id)
    filename = Path(manifest.audio_filename).name
    if filename != manifest.audio_filename or filename in {"", ".", ".."}:
        raise CorruptRecord("Project audio filename is invalid")
    path = _contained_child(project_directory(project_id), filename)
    if not path.is_file():
        raise RecordNotFound(f"Audio for project {project_id} not found")
    return path


def save_job(job: JobRecord) -> None:
    validate_id(job.id, kind="job id")
    validate_id(job.project_id, kind="project id")
    ensure_roots()
    write_json(job_path(job.id), job)


def load_job(job_id: str) -> JobRecord:
    return _load_model(job_path(job_id), JobRecord, label=f"Job {job_id}")


def list_jobs() -> list[JobRecord]:
    ensure_roots()
    jobs: list[JobRecord] = []
    for path in config.JOBS_ROOT.glob("*.json"):
        try:
            validate_id(path.stem, kind="job id")
            jobs.append(_load_model(path, JobRecord, label=f"Job {path.stem}"))
        except StorageError:
            continue
    return sorted(jobs, key=lambda item: (item.created_at, item.id), reverse=True)
