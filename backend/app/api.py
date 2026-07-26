from __future__ import annotations

import mimetypes
import tempfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import ValidationError
from starlette.background import BackgroundTask

from . import config, storage
from .analysis import apply_timing_update
from .audio import AudioError, ingest_upload
from .jobs import get_job_manager
from .models import (
    AnalysisResult,
    Chart,
    GenerateChartsRequest,
    GenerateChartsResponse,
    HealthResponse,
    JobRecord,
    LockRangeRequest,
    ProjectDetail,
    ProjectManifest,
    RegenerateRequest,
    TimingUpdate,
)
from .official_validator import ensure_official_chart_validation


router = APIRouter(prefix="/api")


def _storage_http_error(exc: storage.StorageError) -> HTTPException:
    if isinstance(exc, storage.InvalidIdentifier):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, storage.RecordNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, storage.RecordConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


def _manifest(project_id: str) -> ProjectManifest:
    try:
        return storage.load_manifest(project_id)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc


def _analysis(project_id: str) -> AnalysisResult:
    try:
        result = storage.load_analysis(project_id)
        assert result is not None
        return result
    except storage.RecordNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="请先完成音频分析。",
        ) from exc
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc


def _chart(project_id: str, chart_id: str) -> Chart:
    try:
        return storage.load_chart(project_id, chart_id)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc


def _safe_download_stem(value: str, fallback: str) -> str:
    cleaned = "".join(
        character
        for character in value
        if character not in '<>:"/\\|?*' and character >= " "
    )
    cleaned = cleaned.strip().strip(".")
    return cleaned[:120] or fallback


def _content_disposition(filename: str) -> str:
    fallback = "".join(character if ord(character) < 128 else "_" for character in filename)
    fallback = fallback.replace('"', "_") or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename)}"


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", app=config.APP_NAME, version=config.GENERATOR_VERSION)


@router.get("/projects", response_model=list[ProjectManifest])
def list_projects() -> list[ProjectManifest]:
    return storage.list_manifests()


@router.post(
    "/projects",
    response_model=ProjectDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_project(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    artist: str | None = Form(default=None),
    creator: str | None = Form(default=None),
) -> ProjectDetail:
    project_id = storage.make_id("project")
    committed = False
    try:
        project_directory = storage.create_project_directory(project_id)
        info = await ingest_upload(file, project_directory)
        manifest = ProjectManifest(
            id=project_id,
            title=((title or "").strip() or info.title)[:200],
            artist=((artist or "").strip() or info.artist)[:200],
            creator=((creator or "").strip() or "PulseForge")[:100],
            original_filename=info.original_filename,
            audio_filename=info.audio_filename,
            audio_sha256=info.audio_sha256,
            duration_ms=info.duration_ms,
        )
        storage.save_manifest(manifest)
        committed = True
        return ProjectDetail(manifest=manifest)
    except (AudioError, ValidationError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    finally:
        await file.close()
        if not committed:
            try:
                storage.remove_incomplete_project(project_id)
            except (storage.StorageError, OSError):
                pass


@router.get("/projects/{project_id}", response_model=ProjectDetail)
def get_project(project_id: str) -> ProjectDetail:
    try:
        return storage.load_project_detail(project_id)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc


@router.get("/projects/{project_id}/audio")
def get_project_audio(project_id: str) -> FileResponse:
    try:
        path = storage.project_audio_path(project_id)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, filename=path.name)


@router.post(
    "/projects/{project_id}/analyze",
    response_model=JobRecord,
    status_code=status.HTTP_202_ACCEPTED,
)
@router.post(
    "/projects/{project_id}/analysis",
    response_model=JobRecord,
    status_code=status.HTTP_202_ACCEPTED,
    include_in_schema=False,
)
def start_analysis(project_id: str) -> JobRecord:
    _manifest(project_id)
    try:
        return get_job_manager().submit(project_id)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc


@router.get("/jobs/{job_id}", response_model=JobRecord)
def get_job(job_id: str) -> JobRecord:
    try:
        return get_job_manager().get(job_id)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc


@router.put("/projects/{project_id}/timing", response_model=AnalysisResult)
@router.patch(
    "/projects/{project_id}/timing",
    response_model=AnalysisResult,
    include_in_schema=False,
)
def update_timing(project_id: str, update: TimingUpdate) -> AnalysisResult:
    try:
        with storage.project_lock(project_id):
            manifest = _manifest(project_id)
            result = apply_timing_update(_analysis(project_id), update)
            invalidated_count = len(set(manifest.chart_ids))
            notice = (
                f"Timing 已更新；已有 {invalidated_count} 个旧谱面失效，"
                "请基于新 timing 重新生成。"
            )
            warnings = [
                warning
                for warning in result.warnings
                if not warning.startswith("Timing 已更新；已有 ")
            ]
            result = result.model_copy(
                update={
                    "warnings": [*warnings, notice],
                }
            )
            storage.persist_timing_and_invalidate_charts(
                project_id,
                result,
                confirmed=update.confirmed,
            )
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    return result


@router.post(
    "/projects/{project_id}/charts/generate",
    response_model=GenerateChartsResponse,
)
@router.post(
    "/projects/{project_id}/charts",
    response_model=GenerateChartsResponse,
    include_in_schema=False,
)
def generate_project_charts(
    project_id: str,
    request: GenerateChartsRequest,
) -> GenerateChartsResponse:
    try:
        from .engine import generate_charts, validate_chart

        with storage.project_lock(project_id):
            manifest = _manifest(project_id)
            analysis = _analysis(project_id)
            if analysis.needs_confirmation and not manifest.timing_confirmed:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Timing 置信度偏低或存在变速，请先试听并确认。",
                )
            charts = generate_charts(
                project_id,
                analysis,
                request.profile,
                variants=request.variants,
            )
            saved: list[Chart] = []
            for chart in charts:
                if chart.project_id != project_id:
                    raise RuntimeError("Generator returned a chart for another project")
                quality = validate_chart(chart, analysis)
                if quality.hard_errors:
                    raise ValueError("; ".join(quality.hard_errors))
                candidate = chart.model_copy(update={"quality": quality})
                candidate, _ = ensure_official_chart_validation(
                    manifest,
                    analysis,
                    candidate,
                    temporary_directory=storage.project_directory(project_id),
                    force=True,
                )
                if candidate.quality.hard_errors:
                    raise ValueError("; ".join(candidate.quality.hard_errors))
                saved.append(candidate)
            storage.register_generated_charts(project_id, saved)
            return GenerateChartsResponse(charts=saved)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/projects/{project_id}/charts", response_model=list[Chart])
def get_charts(project_id: str) -> list[Chart]:
    try:
        return storage.list_charts(project_id)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc


@router.get("/projects/{project_id}/charts/{chart_id}", response_model=Chart)
def get_chart(project_id: str, chart_id: str) -> Chart:
    return _chart(project_id, chart_id)


@router.post(
    "/projects/{project_id}/charts/{chart_id}/regenerate",
    response_model=Chart,
)
def regenerate_project_chart(
    project_id: str,
    chart_id: str,
    request: RegenerateRequest,
) -> Chart:
    try:
        from .engine import regenerate_chart, validate_chart

        with storage.project_lock(project_id):
            chart = _chart(project_id, chart_id)
            analysis = _analysis(project_id)
            regenerated = regenerate_chart(chart, analysis, request)
            quality = validate_chart(regenerated, analysis)
            if quality.hard_errors:
                raise ValueError("; ".join(quality.hard_errors))
            regenerated = regenerated.model_copy(update={"quality": quality})
            manifest = _manifest(project_id)
            regenerated, _ = ensure_official_chart_validation(
                manifest,
                analysis,
                regenerated,
                temporary_directory=storage.project_directory(project_id),
                force=True,
            )
            if regenerated.quality.hard_errors:
                raise ValueError("; ".join(regenerated.quality.hard_errors))
            storage.save_chart(regenerated)
            return regenerated
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.put(
    "/projects/{project_id}/charts/{chart_id}/lock",
    response_model=Chart,
)
@router.post(
    "/projects/{project_id}/charts/{chart_id}/lock",
    response_model=Chart,
    include_in_schema=False,
)
def set_chart_lock(
    project_id: str,
    chart_id: str,
    request: LockRangeRequest,
) -> Chart:
    try:
        from .engine import set_locked_range

        with storage.project_lock(project_id):
            chart = _chart(project_id, chart_id)
            updated = set_locked_range(
                chart,
                request.start_ms,
                request.end_ms,
                request.locked,
            )
            storage.save_chart(updated)
            return updated
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/projects/{project_id}/charts/{chart_id}/export.osu")
@router.get(
    "/projects/{project_id}/charts/{chart_id}/export",
    include_in_schema=False,
)
def export_chart(project_id: str, chart_id: str) -> Response:
    try:
        from .engine import serialize_osu

        with storage.project_lock(project_id):
            manifest = _manifest(project_id)
            analysis = _analysis(project_id)
            chart = _chart(project_id, chart_id)
            chart, checked = ensure_official_chart_validation(
                manifest,
                analysis,
                chart,
                temporary_directory=storage.project_directory(project_id),
            )
            if checked:
                storage.save_chart(chart)
            if chart.quality.hard_errors:
                raise ValueError("; ".join(chart.quality.hard_errors))
            serialized = serialize_osu(manifest, analysis, chart)
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    content = serialized if isinstance(serialized, bytes) else serialized.encode("utf-8-sig")
    difficulty = _safe_download_stem(chart.profile.name, f"{chart.profile.keys}K")
    filename = (
        f"{_safe_download_stem(manifest.artist, 'Unknown Artist')} - "
        f"{_safe_download_stem(manifest.title, 'Untitled')} ({manifest.creator}) [{difficulty}].osu"
    )
    return Response(
        content=content,
        media_type="application/x-osu-beatmap",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.get("/projects/{project_id}/export.osz")
@router.get(
    "/projects/{project_id}/export/osz",
    include_in_schema=False,
)
def export_project_osz(
    project_id: str,
    chart_ids: list[str] | None = Query(default=None),
) -> FileResponse:
    try:
        with storage.project_lock(project_id):
            manifest = _manifest(project_id)
            analysis = _analysis(project_id)
            if chart_ids:
                charts = [_chart(project_id, chart_id) for chart_id in chart_ids]
            else:
                charts = storage.list_charts(project_id)
            if not charts:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="没有可导出的谱面。",
                )

            verified_charts: list[Chart] = []
            validation_cache: dict[str, Chart] = {}
            for chart in charts:
                verified = validation_cache.get(chart.id)
                if verified is None:
                    verified, checked = ensure_official_chart_validation(
                        manifest,
                        analysis,
                        chart,
                        temporary_directory=storage.project_directory(project_id),
                    )
                    if checked:
                        storage.save_chart(verified)
                    validation_cache[chart.id] = verified
                if verified.quality.hard_errors:
                    raise ValueError("; ".join(verified.quality.hard_errors))
                verified_charts.append(verified)
            charts = verified_charts

            config.DATA_ROOT.mkdir(parents=True, exist_ok=True)
            handle = tempfile.NamedTemporaryFile(
                prefix="pulseforge-",
                suffix=".osz",
                dir=config.DATA_ROOT,
                delete=False,
            )
            output_path = Path(handle.name)
            handle.close()
            try:
                from .engine import build_osz

                built_path = Path(
                    build_osz(
                        manifest,
                        analysis,
                        charts,
                        storage.project_audio_path(project_id),
                        output_path,
                    )
                )
                if not built_path.is_file():
                    raise RuntimeError("OSZ exporter did not produce an archive")
            except (ValueError, RuntimeError, OSError):
                output_path.unlink(missing_ok=True)
                raise
    except storage.StorageError as exc:
        raise _storage_http_error(exc) from exc
    except HTTPException:
        raise
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    filename = (
        f"{_safe_download_stem(manifest.artist, 'Unknown Artist')} - "
        f"{_safe_download_stem(manifest.title, 'Untitled')}.osz"
    )
    return FileResponse(
        built_path,
        media_type="application/x-osu-beatmap-archive",
        filename=filename,
        background=BackgroundTask(built_path.unlink, missing_ok=True),
    )
