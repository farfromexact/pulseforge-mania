from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from .models import AnalysisResult, Chart, ProjectManifest


VALIDATOR_ENV = "PULSEFORGE_OSU_VALIDATOR"
DEFAULT_TIMEOUT_SECONDS = 45
EXPECTED_CALCULATOR_VERSION = "ppy.osu.Game/2026.621.0"
OFFICIAL_MESSAGE_PREFIX = "Official osu! validator: "


@dataclass(frozen=True, slots=True)
class OfficialValidationResult:
    available: bool
    valid: bool | None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    star_rating: float | None = None
    calculator_version: str | None = None
    raw: dict[str, object] = field(default_factory=dict)


def _workspace_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _default_sidecar_dll() -> Path:
    workspace_root = _workspace_root()
    return (
        workspace_root
        / "tools"
        / "osu-validator"
        / "bin"
        / "Release"
        / "net8.0"
        / "PulseForge.OsuValidator.dll"
    )


def _default_sidecar_executable() -> Path:
    workspace_root = _workspace_root()
    return (
        workspace_root
        / "tools"
        / "osu-validator"
        / "bin"
        / "Release"
        / "net8.0"
        / "win-x64"
        / "publish"
        / "PulseForge.OsuValidator.exe"
    )


def _dotnet_host() -> str | None:
    executable = "dotnet.exe" if os.name == "nt" else "dotnet"
    local_host = _workspace_root() / ".tools" / "dotnet" / executable
    if local_host.is_file():
        return str(local_host)
    return shutil.which("dotnet")


def _command_for_file(path: Path) -> list[str] | None:
    if path.suffix.casefold() == ".dll":
        dotnet = _dotnet_host()
        return [dotnet, str(path)] if dotnet else None
    return [str(path)]


def _validator_command() -> list[str] | None:
    configured = os.environ.get(VALIDATOR_ENV)
    if configured:
        literal = configured.strip().strip('"')
        literal_path = Path(literal)
        if literal_path.is_file():
            return _command_for_file(literal_path)
        command = shlex.split(configured, posix=os.name != "nt")
        if os.name == "nt":
            command = [part.strip('"') for part in command]
        return command or None

    executable = _default_sidecar_executable()
    if executable.is_file():
        return [str(executable)]

    dll = _default_sidecar_dll()
    dotnet = _dotnet_host()
    if dotnet and dll.is_file():
        return [dotnet, str(dll)]
    return None


def official_validator_available() -> bool:
    return _validator_command() is not None


def validate_osu_file(
    osu_path: str | os.PathLike[str],
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> OfficialValidationResult:
    source = Path(osu_path).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    command = _validator_command()
    if command is None:
        return OfficialValidationResult(
            available=False,
            valid=None,
            warnings=(
                "Official osu! validator sidecar is unavailable; "
                "internal structural validation was used.",
            ),
            calculator_version=None,
        )

    try:
        completed = subprocess.run(
            [*command, "--json", str(source)],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return OfficialValidationResult(
            available=False,
            valid=None,
            warnings=(f"Official validator failed to start: {exc}",),
            calculator_version=None,
        )

    stdout = completed.stdout.strip()
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        detail = completed.stderr.strip() or stdout or f"exit code {completed.returncode}"
        return OfficialValidationResult(
            available=True,
            valid=False,
            errors=(f"Official validator returned invalid output: {detail}",),
            calculator_version=None,
        )
    if not isinstance(payload, dict):
        return OfficialValidationResult(
            available=True,
            valid=False,
            errors=("Official validator returned a non-object JSON payload.",),
            calculator_version=None,
        )

    errors = tuple(str(value) for value in payload.get("errors", []))
    warnings = tuple(str(value) for value in payload.get("warnings", []))
    valid = bool(payload.get("valid", completed.returncode == 0))
    if completed.returncode != 0 and not errors:
        errors = (
            completed.stderr.strip()
            or f"Official validator exited with code {completed.returncode}.",
        )
        valid = False
    star_value = payload.get("star_rating")
    star_rating = float(star_value) if star_value is not None else None
    version_value = payload.get("calculator_version")
    calculator_version = (
        str(version_value)
        if version_value is not None and str(version_value).strip()
        else None
    )
    return OfficialValidationResult(
        available=True,
        valid=valid,
        errors=errors,
        warnings=warnings,
        star_rating=star_rating,
        calculator_version=calculator_version,
        raw=dict(payload),
    )


def official_result_is_current(chart: Chart) -> bool:
    """Return whether a chart carries a result from the pinned calculator."""

    return chart.quality.calculator_version == EXPECTED_CALCULATOR_VERSION


def apply_official_result(
    chart: Chart,
    result: OfficialValidationResult,
) -> Chart:
    # Revalidation replaces prior official diagnostics while preserving every
    # internal validator finding. Prefixing also makes the provenance visible
    # in persisted chart JSON and API responses.
    hard_errors = [
        message
        for message in chart.quality.hard_errors
        if not message.startswith(OFFICIAL_MESSAGE_PREFIX)
    ]
    warnings = [
        message
        for message in chart.quality.warnings
        if not message.startswith(OFFICIAL_MESSAGE_PREFIX)
    ]

    def official_message(message: str) -> str:
        return f"{OFFICIAL_MESSAGE_PREFIX}{message}"

    if result.available and result.valid is False:
        errors = result.errors or ("Sidecar reported the chart as invalid.",)
        hard_errors.extend(official_message(message) for message in errors)
    else:
        warnings.extend(official_message(message) for message in result.errors)
    result_warnings = result.warnings
    if not result.available and not result.errors and not result_warnings:
        result_warnings = (
            "sidecar is unavailable; internal structural validation was used.",
        )
    warnings.extend(official_message(message) for message in result_warnings)
    quality = chart.quality.model_copy(
        update={
            "hard_errors": list(dict.fromkeys(hard_errors)),
            "warnings": list(dict.fromkeys(warnings)),
            "star_rating": result.star_rating if result.available else None,
            "calculator_version": (
                result.calculator_version if result.available else None
            ),
        }
    )
    return chart.model_copy(update={"quality": quality})


def ensure_official_chart_validation(
    manifest: ProjectManifest,
    analysis: AnalysisResult,
    chart: Chart,
    *,
    temporary_directory: str | os.PathLike[str] | None = None,
    force: bool = False,
) -> tuple[Chart, bool]:
    """Validate one serialized chart with the optional official sidecar.

    Returns the chart with persisted-quality fields and whether a sidecar
    attempt was made. A current pinned-version result is reused unless
    ``force`` is true (generation and regeneration must always force because
    their note content has just changed).
    """

    if not force and official_result_is_current(chart):
        return chart, False

    # Import lazily so the low-level process wrapper remains usable without
    # importing the whole engine, and to avoid an engine/export import cycle.
    from .engine import serialize_osu_bytes

    payload = serialize_osu_bytes(manifest, analysis, chart)
    directory = (
        Path(temporary_directory).resolve()
        if temporary_directory is not None
        else None
    )
    if directory is not None and not directory.is_dir():
        raise FileNotFoundError(f"temporary directory not found: {directory}")

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=".official-validation-",
            suffix=".osu",
            dir=directory,
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
        result = validate_osu_file(temporary_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return apply_official_result(chart, result), True


def validate_many(
    paths: Sequence[str | os.PathLike[str]],
) -> list[OfficialValidationResult]:
    return [validate_osu_file(path) for path in paths]
