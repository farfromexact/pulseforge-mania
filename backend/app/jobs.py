from __future__ import annotations

import atexit
import multiprocessing as mp
import queue
import threading
import time
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from . import config, storage
from .analysis import analyze_audio
from .models import (
    AnalysisResult,
    AnalysisStatus,
    JobRecord,
    JobStatus,
    utc_now,
)


def _safe_error(exc: BaseException) -> str:
    return (str(exc).strip() or exc.__class__.__name__)[:1_000]


def _analysis_process_entry(
    sender: Connection,
    audio_path: str,
    audio_sha256: str,
    checkpoint_directory: str,
    analyzer_version: str,
) -> None:
    """Spawn-safe DSP entrypoint.

    The child writes only stage checkpoints. Job records, manifests and the
    final AnalysisResult remain owned by the supervising application process.
    """

    try:
        def report(value: int, message: str) -> None:
            sender.send(
                {
                    "type": "progress",
                    "value": max(0, min(100, int(value))),
                    "message": str(message)[:500],
                }
            )

        result = analyze_audio(
            Path(audio_path),
            audio_sha256,
            report,
            checkpoint_directory=Path(checkpoint_directory),
            analyzer_version=analyzer_version,
        )
        sender.send({"type": "result", "payload": result.model_dump_json()})
    except BaseException as exc:
        try:
            sender.send({"type": "error", "error": _safe_error(exc)})
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        sender.close()


class AnalysisJobManager:
    """Persistent single-worker queue with CPU work isolated in a child process."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._context = mp.get_context("spawn")
        self._pending: queue.Queue[str | None] = queue.Queue()
        self._stop_requested = threading.Event()
        self._closed = False
        self._active_process: mp.Process | None = None
        self._active_job_id: str | None = None
        self._recover_interrupted()
        self._dispatcher = threading.Thread(
            target=self._dispatch_loop,
            name="pulseforge-analysis-supervisor",
            daemon=True,
        )
        self._dispatcher.start()

    @property
    def active_process_id(self) -> int | None:
        """Expose the supervised PID for diagnostics and lifecycle regression tests."""

        with self._lock:
            return self._active_process.pid if self._active_process is not None else None

    def _recover_interrupted(self) -> None:
        for job in storage.list_jobs():
            if job.status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
                continue
            interrupted = job.model_copy(
                update={
                    "status": JobStatus.INTERRUPTED,
                    "message": "应用重启，分析任务已中断；可重新提交并复用阶段检查点。",
                    "updated_at": utc_now(),
                }
            )
            storage.save_job(interrupted)
            try:
                with storage.project_lock(job.project_id):
                    manifest = storage.load_manifest(job.project_id)
                    if manifest.analysis_status == AnalysisStatus.RUNNING:
                        storage.save_manifest(
                            manifest.model_copy(
                                update={
                                    "analysis_status": AnalysisStatus.PENDING,
                                    "analysis_error": "Previous analysis was interrupted",
                                    "updated_at": utc_now(),
                                }
                            )
                        )
            except storage.StorageError:
                continue

    def submit(self, project_id: str) -> JobRecord:
        with self._lock:
            if self._closed:
                raise RuntimeError("Analysis job manager is shut down")
            manifest = storage.load_manifest(project_id)
            for existing in storage.list_jobs():
                if (
                    existing.project_id == project_id
                    and existing.status in {JobStatus.QUEUED, JobStatus.RUNNING}
                ):
                    return existing

            try:
                cached = storage.load_analysis(project_id, required=False)
            except storage.CorruptRecord:
                # A damaged final cache must not prevent a fresh analysis. The
                # completed result will atomically replace it.
                cached = None
            job = JobRecord(
                id=storage.make_id("job"),
                project_id=project_id,
                kind="analysis",
                status=JobStatus.QUEUED,
                progress=0,
                message="等待分析",
            )
            if (
                cached is not None
                and cached.audio_sha256 == manifest.audio_sha256
                and cached.analyzer_version == config.ANALYZER_VERSION
            ):
                completed = job.model_copy(
                    update={
                        "status": JobStatus.COMPLETE,
                        "progress": 100,
                        "message": "已复用音频指纹匹配的分析缓存",
                        "updated_at": utc_now(),
                    }
                )
                storage.save_job(completed)
                with storage.project_lock(project_id):
                    current_manifest = storage.load_manifest(project_id)
                    storage.save_manifest(
                        current_manifest.model_copy(
                            update={
                                "analysis_status": AnalysisStatus.COMPLETE,
                                "analysis_error": None,
                                "updated_at": utc_now(),
                            }
                        )
                    )
                return completed

            storage.save_job(job)
            self._pending.put(job.id)
            return job

    def _dispatch_loop(self) -> None:
        while True:
            job_id = self._pending.get()
            try:
                if job_id is None:
                    return
                if self._stop_requested.is_set():
                    self._interrupt_job(job_id)
                    continue
                self._run_job(job_id)
            finally:
                self._pending.task_done()

    def _update_job(self, job_id: str, **updates: object) -> JobRecord:
        with self._lock:
            current = storage.load_job(job_id)
            updates["updated_at"] = utc_now()
            updated = current.model_copy(update=updates)
            storage.save_job(updated)
            return updated

    def _set_manifest_running(self, project_id: str) -> None:
        with storage.project_lock(project_id):
            manifest = storage.load_manifest(project_id)
            storage.save_manifest(
                manifest.model_copy(
                    update={
                        "analysis_status": AnalysisStatus.RUNNING,
                        "analysis_error": None,
                        "updated_at": utc_now(),
                    }
                )
            )

    def _interrupt_job(self, job_id: str) -> None:
        try:
            job = storage.load_job(job_id)
        except storage.StorageError:
            return
        if job.status in {JobStatus.COMPLETE, JobStatus.ERROR, JobStatus.INTERRUPTED}:
            return
        try:
            self._update_job(
                job_id,
                status=JobStatus.INTERRUPTED,
                message="应用退出，分析任务已中断；重新提交时将复用阶段检查点。",
                error=None,
            )
        except storage.StorageError:
            pass
        try:
            with storage.project_lock(job.project_id):
                manifest = storage.load_manifest(job.project_id)
                if manifest.analysis_status == AnalysisStatus.RUNNING:
                    storage.save_manifest(
                        manifest.model_copy(
                            update={
                                "analysis_status": AnalysisStatus.PENDING,
                                "analysis_error": "Analysis was interrupted",
                                "updated_at": utc_now(),
                            }
                        )
                    )
        except storage.StorageError:
            pass

    def _fail_job(self, job: JobRecord, detail: str) -> None:
        detail = detail[:1_000]
        try:
            with storage.project_lock(job.project_id):
                manifest = storage.load_manifest(job.project_id)
                storage.save_manifest(
                    manifest.model_copy(
                        update={
                            "analysis_status": AnalysisStatus.ERROR,
                            "analysis_error": detail,
                            "updated_at": utc_now(),
                        }
                    )
                )
        except storage.StorageError:
            pass
        try:
            self._update_job(
                job.id,
                status=JobStatus.ERROR,
                message="分析失败",
                error=detail,
            )
        except storage.StorageError:
            pass

    def _complete_job(self, job: JobRecord, result: AnalysisResult) -> None:
        if result.audio_sha256 != storage.load_manifest(job.project_id).audio_sha256:
            raise RuntimeError("Analysis worker returned a result for another audio file")
        if result.analyzer_version != config.ANALYZER_VERSION:
            raise RuntimeError("Analysis worker returned a stale analyzer version")
        with storage.project_lock(job.project_id):
            current_manifest, _ = storage.persist_timing_and_invalidate_charts(
                job.project_id,
                result,
                confirmed=not result.needs_confirmation,
            )
            storage.save_manifest(
                current_manifest.model_copy(
                    update={
                        "duration_ms": result.duration_ms,
                        "analysis_status": AnalysisStatus.COMPLETE,
                        "analysis_error": None,
                        "timing_confirmed": not result.needs_confirmation,
                        "updated_at": utc_now(),
                    }
                )
            )
        self._update_job(
            job.id,
            status=JobStatus.COMPLETE,
            progress=100,
            message="分析完成",
            error=None,
        )

    @staticmethod
    def _terminate_process(process: mp.Process) -> None:
        if process.is_alive():
            process.terminate()
        process.join(timeout=3)
        if process.is_alive():
            try:
                process.kill()
            except AttributeError:
                process.terminate()
            process.join(timeout=3)

    def _receive_message(
        self,
        receiver: Connection,
    ) -> dict[str, Any] | None:
        try:
            if not receiver.poll(0.05):
                return None
            raw = receiver.recv()
        except (EOFError, OSError):
            return {"type": "closed"}
        return raw if isinstance(raw, dict) else {"type": "invalid"}

    def _handle_worker_message(
        self,
        job: JobRecord,
        message: dict[str, Any],
    ) -> dict[str, Any] | None:
        message_type = message.get("type")
        if message_type == "progress":
            self._update_job(
                job.id,
                status=JobStatus.RUNNING,
                progress=max(1, min(99, int(message.get("value", 1)))),
                message=str(message.get("message", "正在分析"))[:500],
            )
            return None
        if message_type in {"result", "error", "closed", "invalid"}:
            return message
        return {"type": "invalid"}

    def _run_job(self, job_id: str) -> None:
        try:
            job = storage.load_job(job_id)
            manifest = storage.load_manifest(job.project_id)
            audio_path = storage.project_audio_path(job.project_id)
            checkpoint_directory = storage.analysis_checkpoints_directory(job.project_id)
            self._update_job(
                job_id,
                status=JobStatus.RUNNING,
                progress=1,
                message="正在启动独立分析进程",
                error=None,
            )
            self._set_manifest_running(job.project_id)
        except Exception as exc:
            try:
                job
            except UnboundLocalError:
                return
            self._fail_job(job, _safe_error(exc))
            return

        receiver, sender = self._context.Pipe(duplex=False)
        process = self._context.Process(
            target=_analysis_process_entry,
            args=(
                sender,
                str(audio_path),
                manifest.audio_sha256,
                str(checkpoint_directory),
                config.ANALYZER_VERSION,
            ),
            name=f"pulseforge-analysis-{job.id[-8:]}",
            daemon=True,
        )
        try:
            process.start()
        except Exception as exc:
            receiver.close()
            sender.close()
            self._fail_job(job, f"Unable to start analysis process: {_safe_error(exc)}")
            return
        sender.close()
        with self._lock:
            self._active_process = process
            self._active_job_id = job.id

        terminal: dict[str, Any] | None = None
        started_at = time.monotonic()
        last_progress_at = started_at
        try:
            while terminal is None:
                if self._stop_requested.is_set():
                    self._terminate_process(process)
                    self._interrupt_job(job.id)
                    return
                now = time.monotonic()
                if now - started_at >= config.ANALYSIS_WORKER_HARD_TIMEOUT_SECONDS:
                    self._terminate_process(process)
                    self._fail_job(
                        job,
                        "Analysis process exceeded the 30 minute hard timeout",
                    )
                    return
                if now - last_progress_at >= config.ANALYSIS_WORKER_STALL_TIMEOUT_SECONDS:
                    self._terminate_process(process)
                    self._fail_job(
                        job,
                        "Analysis process reported no progress for 5 minutes",
                    )
                    return

                message = self._receive_message(receiver)
                if message is not None:
                    if message.get("type") == "progress":
                        last_progress_at = time.monotonic()
                    terminal = self._handle_worker_message(job, message)

                if terminal is None and not process.is_alive():
                    # A fast child can exit after queueing several progress
                    # events and its final result. Drain all of them in order;
                    # a progress event is never itself terminal.
                    while terminal is None:
                        drained = self._receive_message(receiver)
                        if drained is None:
                            break
                        terminal = self._handle_worker_message(job, drained)
                    if terminal is None:
                        terminal = {
                            "type": "error",
                            "error": (
                                "Analysis process exited unexpectedly "
                                f"(exit code {process.exitcode})"
                            ),
                        }

            process.join(timeout=3)
            message_type = terminal.get("type")
            if message_type == "result":
                payload = terminal.get("payload")
                if not isinstance(payload, str):
                    raise RuntimeError("Analysis process returned an invalid result")
                result = AnalysisResult.model_validate_json(payload)
                self._complete_job(job, result)
            elif message_type == "error":
                self._fail_job(job, str(terminal.get("error") or "Analysis failed"))
            else:
                self._fail_job(job, "Analysis process communication closed unexpectedly")
        except Exception as exc:
            self._fail_job(job, _safe_error(exc))
        finally:
            receiver.close()
            if process.is_alive():
                self._terminate_process(process)
            else:
                process.join(timeout=0)
            with self._lock:
                if self._active_process is process:
                    self._active_process = None
                    self._active_job_id = None

    def get(self, job_id: str) -> JobRecord:
        return storage.load_job(job_id)

    def shutdown(self, *, wait: bool = True) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if not wait:
                self._stop_requested.set()
            self._pending.put(None)

        if wait:
            self._dispatcher.join()
            return

        # The dispatcher observes stop_requested, terminates the child, marks
        # active/queued records interrupted, then consumes the sentinel.
        self._dispatcher.join(timeout=8)
        if self._dispatcher.is_alive():
            with self._lock:
                process = self._active_process
            if process is not None:
                self._terminate_process(process)
            self._dispatcher.join(timeout=4)


_MANAGER: AnalysisJobManager | None = None
_MANAGER_LOCK = threading.Lock()


def get_job_manager() -> AnalysisJobManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = AnalysisJobManager()
        return _MANAGER


def reset_job_manager(*, wait: bool = True) -> None:
    """Close and forget the process singleton (primarily for app/test lifecycle)."""

    global _MANAGER
    with _MANAGER_LOCK:
        manager = _MANAGER
        _MANAGER = None
    if manager is not None:
        manager.shutdown(wait=wait)


def _shutdown_at_exit() -> None:
    reset_job_manager(wait=False)


atexit.register(_shutdown_at_exit)
