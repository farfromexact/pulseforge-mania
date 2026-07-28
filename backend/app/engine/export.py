from __future__ import annotations

import io
import os
import re
import shutil
import tempfile
import zipfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Sequence

from ..models import AnalysisResult, Chart, ProjectManifest, TimingPoint
from .validation import ChartValidationError, validate_and_repair


_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


def _metadata_text(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").strip()


def _safe_filename(value: str, fallback: str) -> str:
    cleaned = _INVALID_FILENAME.sub("_", value).strip(" .")
    return cleaned[:180] or fallback


def _decimal_text(value: Decimal, places: int = 12) -> str:
    quantum = Decimal(1).scaleb(-places)
    rendered = format(value.quantize(quantum, rounding=ROUND_HALF_UP), "f")
    rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _timing_points(analysis: AnalysisResult) -> list[TimingPoint]:
    return analysis.timing_points or [
        TimingPoint(
            offset_ms=analysis.offset_ms,
            bpm=analysis.bpm,
            meter=analysis.meter,
            confidence=analysis.confidence,
            source="detected",
        )
    ]


def _version_name(chart: Chart) -> str:
    name = _metadata_text(chart.profile.name)
    return f"{name} {chart.profile.keys}K D{chart.profile.difficulty} S{chart.profile.seed}"


def _osu_filename(
    manifest: ProjectManifest,
    chart: Chart,
) -> str:
    artist = _safe_filename(manifest.artist, "Unknown Artist")
    title = _safe_filename(manifest.title, "Untitled")
    creator = _safe_filename(manifest.creator, "PulseForge")
    version = _safe_filename(_version_name(chart), chart.id)
    return f"{artist} - {title} ({creator}) [{version}].osu"


def _serialize_timing_point(point: TimingPoint) -> str:
    beat_length = Decimal(60_000) / Decimal(str(point.bpm))
    return (
        f"{point.offset_ms},{_decimal_text(beat_length)},"
        f"{point.meter},2,0,100,1,0"
    )


def _lane_x(lane: int, keys: int) -> int:
    return min(511, ((lane * 2 + 1) * 256) // keys)


def _serialize_hit_object(chart: Chart, index: int) -> str:
    note = chart.notes[index]
    x = _lane_x(note.lane, chart.profile.keys)
    if note.end_time_ms is None:
        return f"{x},192,{note.time_ms},1,0,0:0:0:0:"
    return (
        f"{x},192,{note.time_ms},128,0,"
        f"{note.end_time_ms}:0:0:0:0:"
    )


def serialize_osu(
    manifest: ProjectManifest,
    analysis: AnalysisResult,
    chart: Chart,
) -> str:
    """Serialize a validated chart as deterministic osu! file format v14 text."""

    repaired = validate_and_repair(chart, analysis)
    if repaired.quality.hard_errors:
        raise ChartValidationError(repaired.quality.hard_errors)
    timing_points = _timing_points(analysis)
    # Validation rejects unsorted maps; retaining input order makes such an
    # invalid project impossible to silently reinterpret at export time.
    if [point.offset_ms for point in timing_points] != sorted(
        point.offset_ms for point in timing_points
    ):
        raise ChartValidationError(["Timing points are not sorted."])

    # osu!'s OD field remains 0-10 even though PulseForge exposes a wider
    # 1-20 generation scale.
    overall_difficulty = min(
        10.0,
        2.5 + repaired.profile.difficulty * 0.375,
    )
    lines = [
        "osu file format v14",
        "",
        "[General]",
        f"AudioFilename: {_metadata_text(manifest.audio_filename)}",
        "AudioLeadIn: 0",
        "PreviewTime: -1",
        "Countdown: 0",
        "SampleSet: Normal",
        "StackLeniency: 0.7",
        "Mode: 3",
        "LetterboxInBreaks: 0",
        "SpecialStyle: 0",
        "WidescreenStoryboard: 1",
        "",
        "[Editor]",
        "DistanceSpacing: 1",
        "BeatDivisor: 4",
        "GridSize: 32",
        "TimelineZoom: 1",
        "",
        "[Metadata]",
        f"Title:{_metadata_text(manifest.title)}",
        f"TitleUnicode:{_metadata_text(manifest.title)}",
        f"Artist:{_metadata_text(manifest.artist)}",
        f"ArtistUnicode:{_metadata_text(manifest.artist)}",
        f"Creator:{_metadata_text(manifest.creator)}",
        f"Version:{_version_name(repaired)}",
        "Source:",
        "Tags:PulseForge auto-generated practice unranked",
        "BeatmapID:0",
        "BeatmapSetID:-1",
        "",
        "[Difficulty]",
        "HPDrainRate:5",
        f"CircleSize:{repaired.profile.keys}",
        f"OverallDifficulty:{_decimal_text(Decimal(str(overall_difficulty)), 2)}",
        "ApproachRate:5",
        "SliderMultiplier:1.4",
        "SliderTickRate:1",
        "",
        "[Events]",
        "//Background and Video events",
        "",
        "[TimingPoints]",
        *(_serialize_timing_point(point) for point in timing_points),
        "",
        "[HitObjects]",
        *(
            _serialize_hit_object(repaired, index)
            for index in range(len(repaired.notes))
        ),
        "",
    ]
    return "\r\n".join(lines)


def serialize_osu_bytes(
    manifest: ProjectManifest,
    analysis: AnalysisResult,
    chart: Chart,
) -> bytes:
    return serialize_osu(manifest, analysis, chart).encode("utf-8")


def _write_zip_entry(
    archive: zipfile.ZipFile,
    filename: str,
    payload: bytes,
) -> None:
    info = zipfile.ZipInfo(filename=filename, date_time=_ZIP_TIMESTAMP)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 0
    info.external_attr = 0
    archive.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _write_zip_file_entry(
    archive: zipfile.ZipFile,
    filename: str,
    source: Path,
) -> None:
    """Stream a file into a zip entry with deterministic metadata."""

    info = zipfile.ZipInfo(filename=filename, date_time=_ZIP_TIMESTAMP)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 0
    info.external_attr = 0
    info.file_size = source.stat().st_size
    with source.open("rb") as input_file, archive.open(
        info,
        mode="w",
        force_zip64=True,
    ) as output_file:
        shutil.copyfileobj(input_file, output_file, length=1024 * 1024)


def _resolve_audio_source(
    manifest: ProjectManifest,
    audio_path: str | os.PathLike[str],
) -> Path:
    """Resolve an explicit audio file, with safe legacy project-dir support."""

    supplied = Path(audio_path)
    if supplied.is_dir():
        # build_osz originally accepted a project directory. Keep that call
        # shape temporarily, but never let manifest data escape that directory.
        filename = manifest.audio_filename
        if (
            not filename
            or filename in {".", ".."}
            or Path(filename).name != filename
            or "/" in filename
            or "\\" in filename
        ):
            raise ValueError("manifest audio_filename must be a plain filename")
        project_root = supplied.resolve(strict=True)
        source = (project_root / filename).resolve(strict=True)
        try:
            source.relative_to(project_root)
        except ValueError as exc:
            raise ValueError("manifest audio path escapes the project directory") from exc
        if source.parent != project_root:
            raise ValueError("manifest audio file must be directly inside the project")
    else:
        # The preferred API passes the storage-resolved audio file explicitly,
        # so untrusted manifest text is used only as an archive display name.
        source = supplied.resolve(strict=True)

    if not source.is_file():
        raise FileNotFoundError(f"audio file not found: {source}")
    return source


def _archive_entries(
    manifest: ProjectManifest,
    analysis: AnalysisResult,
    charts: Sequence[Chart],
    source: Path,
) -> tuple[str, list[tuple[str, bytes]]]:
    audio_name = _safe_filename(manifest.audio_filename, source.name)
    used_names: set[str] = {audio_name.casefold()}
    chart_entries: list[tuple[str, bytes]] = []
    for chart in charts:
        filename = _osu_filename(manifest, chart)
        if filename.casefold() in used_names:
            stem = Path(filename).stem
            filename = f"{stem}-{chart.id[-8:]}.osu"
        used_names.add(filename.casefold())
        chart_entries.append(
            (filename, serialize_osu_bytes(manifest, analysis, chart))
        )
    return audio_name, chart_entries


def _write_osz_archive(
    target: str | os.PathLike[str] | io.BytesIO,
    manifest: ProjectManifest,
    analysis: AnalysisResult,
    charts: Sequence[Chart],
    source: Path,
) -> None:
    audio_name, chart_entries = _archive_entries(
        manifest,
        analysis,
        charts,
        source,
    )
    entries: list[tuple[str, bytes | None]] = [
        (audio_name, None),
        *chart_entries,
    ]
    with zipfile.ZipFile(
        target,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        for filename, payload in sorted(
            entries,
            key=lambda item: item[0].casefold(),
        ):
            if payload is None:
                _write_zip_file_entry(archive, filename, source)
            else:
                _write_zip_entry(archive, filename, payload)


def package_osz(
    manifest: ProjectManifest,
    analysis: AnalysisResult,
    charts: Sequence[Chart],
    audio_path: str | os.PathLike[str],
) -> bytes:
    if not charts:
        raise ValueError("at least one chart is required to build an .osz")
    source = _resolve_audio_source(manifest, audio_path)

    buffer = io.BytesIO()
    _write_osz_archive(buffer, manifest, analysis, charts, source)
    return buffer.getvalue()


def build_osz(
    manifest: ProjectManifest,
    analysis: AnalysisResult,
    charts: Sequence[Chart],
    audio_path: str | os.PathLike[str],
    output_path: str | os.PathLike[str],
) -> Path:
    """Build an .osz atomically without buffering the audio or archive in RAM.

    ``audio_path`` should be the storage-resolved audio file. A project
    directory is accepted for backward compatibility and is resolved with
    traversal and symlink-escape checks.
    """

    if not charts:
        raise ValueError("at least one chart is required to build an .osz")
    source = _resolve_audio_source(manifest, audio_path)
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination_resolved = destination.resolve(strict=False)
    if destination_resolved == source:
        raise ValueError("output path must not overwrite the source audio")

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        _write_osz_archive(
            temporary,
            manifest,
            analysis,
            charts,
            source,
        )
        temporary.replace(destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return destination
