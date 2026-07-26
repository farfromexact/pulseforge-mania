from __future__ import annotations

import os
from pathlib import Path


APP_NAME = "PulseForge Mania"
SCHEMA_VERSION = "1.0"
GENERATOR_VERSION = "0.1.0"
ANALYZER_VERSION = "1.1.0"
ANALYSIS_CHECKPOINT_FORMAT_VERSION = 1
# Checkpoints use float16 for decoded/HPSS audio and compressed NPZ containers.
# The limits make corrupt files and accidental zip bombs fail closed while
# leaving ample room for ordinary long-form songs.
ANALYSIS_CHECKPOINT_MAX_FILE_BYTES = 256 * 1024 * 1024
ANALYSIS_CHECKPOINT_MAX_ARRAY_BYTES = 384 * 1024 * 1024
ANALYSIS_WORKER_HARD_TIMEOUT_SECONDS = int(
    os.environ.get("PULSEFORGE_ANALYSIS_HARD_TIMEOUT_SECONDS", "1800")
)
ANALYSIS_WORKER_STALL_TIMEOUT_SECONDS = int(
    os.environ.get("PULSEFORGE_ANALYSIS_STALL_TIMEOUT_SECONDS", "300")
)

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = Path(os.environ.get("PULSEFORGE_DATA_ROOT", WORKSPACE_ROOT / "data")).resolve()
PROJECTS_ROOT = DATA_ROOT / "projects"
JOBS_ROOT = DATA_ROOT / "jobs"
FRONTEND_DIST = WORKSPACE_ROOT / "frontend" / "dist"

SUPPORTED_AUDIO_EXTENSIONS = {".mp3", ".ogg", ".wav", ".flac", ".m4a"}
CANONICAL_PASSTHROUGH_EXTENSIONS = {".mp3", ".ogg"}
MAX_UPLOAD_BYTES = 500 * 1024 * 1024


def ensure_data_directories() -> None:
    PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)
