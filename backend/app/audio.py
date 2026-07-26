from __future__ import annotations

import hashlib
import os
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from anyio import to_thread

from . import config


class AudioError(RuntimeError):
    pass


class UnsupportedAudio(AudioError):
    pass


class CorruptAudio(AudioError):
    pass


class UploadTooLarge(AudioError):
    pass


class AsyncUpload(Protocol):
    filename: str | None

    async def read(self, size: int = -1) -> bytes: ...


@dataclass(frozen=True, slots=True)
class AudioInfo:
    original_filename: str
    audio_filename: str
    audio_sha256: str
    duration_ms: int
    title: str
    artist: str


def safe_original_filename(value: str | None) -> str:
    name = Path((value or "audio").replace("\\", "/")).name
    name = "".join(character for character in name if character >= " " and character != "\x7f")
    name = name.strip().strip(".")
    return name[:240] or "audio"


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _first_tag(tags: object, *names: str) -> str | None:
    if not tags:
        return None
    for name in names:
        try:
            value = tags.get(name)  # type: ignore[attr-defined]
        except (AttributeError, TypeError):
            continue
        if isinstance(value, (list, tuple)) and value:
            value = value[0]
        if value is not None:
            text = str(value).strip()
            if text:
                return text[:200]
    return None


def inspect_audio(path: Path) -> tuple[int, str | None, str | None]:
    """Return duration, title and artist while rejecting undecodable containers."""

    errors: list[str] = []
    duration_seconds = 0.0
    title: str | None = None
    artist: str | None = None

    try:
        from mutagen import File as MutagenFile

        media = MutagenFile(path, easy=True)
        if media is not None and getattr(media, "info", None) is not None:
            duration_seconds = float(getattr(media.info, "length", 0.0) or 0.0)
            title = _first_tag(media.tags, "title", "\xa9nam")
            artist = _first_tag(media.tags, "artist", "albumartist", "\xa9ART")
        else:
            errors.append("unsupported audio container")
    except Exception as exc:  # mutagen exposes format-specific exception classes
        errors.append(str(exc))

    if duration_seconds <= 0:
        try:
            import soundfile as sf

            details = sf.info(path)
            duration_seconds = float(details.duration)
        except Exception as exc:
            errors.append(str(exc))

    if not (duration_seconds > 0):
        summary = "; ".join(part for part in errors if part)[:300]
        raise CorruptAudio(f"Audio could not be decoded{': ' + summary if summary else ''}")

    return max(1, round(duration_seconds * 1000)), title, artist


def _convert_to_ogg(source: Path, destination: Path) -> None:
    try:
        import imageio_ffmpeg

        executable = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise AudioError("Bundled FFmpeg is unavailable") from exc

    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp.ogg")
    command = [
        executable,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        os.fspath(source),
        "-map_metadata",
        "0",
        "-vn",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-c:a",
        "libvorbis",
        "-q:a",
        "5",
        os.fspath(temporary),
    ]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15 * 60,
            check=False,
        )
        if completed.returncode != 0 or not temporary.is_file():
            message = (completed.stderr or "unknown FFmpeg error").strip().splitlines()
            detail = message[-1][:300] if message else "unknown FFmpeg error"
            raise CorruptAudio(f"FFmpeg could not convert the audio: {detail}")
        os.replace(temporary, destination)
    except subprocess.TimeoutExpired as exc:
        raise AudioError("Audio conversion exceeded 15 minutes") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _canonicalize_staged(
    original_filename: str,
    extension: str,
    staged: Path,
    destination_directory: Path,
    progress: Callable[[int, str], None] | None,
) -> AudioInfo:
    """Run decode validation, FFmpeg and hashing outside the event loop."""

    source_duration, embedded_title, embedded_artist = inspect_audio(staged)
    if extension in config.CANONICAL_PASSTHROUGH_EXTENSIONS:
        audio_filename = f"audio{extension}"
        destination = destination_directory / audio_filename
        os.replace(staged, destination)
    else:
        audio_filename = "audio.ogg"
        destination = destination_directory / audio_filename
        if progress:
            progress(45, "正在转换为 OGG")
        _convert_to_ogg(staged, destination)

    canonical_duration, _, _ = inspect_audio(destination)
    # The canonical file is the playback and analysis source of truth.
    duration_ms = canonical_duration or source_duration
    if progress:
        progress(80, "正在计算音频指纹")
    fingerprint = sha256_file(destination)
    title = (embedded_title or Path(original_filename).stem or "Untitled").strip()[:200]
    artist = (embedded_artist or "Unknown Artist").strip()[:200]
    return AudioInfo(
        original_filename=original_filename,
        audio_filename=audio_filename,
        audio_sha256=fingerprint,
        duration_ms=duration_ms,
        title=title,
        artist=artist,
    )


async def ingest_upload(
    upload: AsyncUpload,
    destination_directory: Path,
    *,
    progress: Callable[[int, str], None] | None = None,
) -> AudioInfo:
    """Stream, validate and canonicalize one user upload into a project."""

    original_filename = safe_original_filename(upload.filename)
    extension = Path(original_filename).suffix.lower()
    if extension not in config.SUPPORTED_AUDIO_EXTENSIONS:
        supported = ", ".join(sorted(config.SUPPORTED_AUDIO_EXTENSIONS))
        raise UnsupportedAudio(f"Unsupported audio type. Supported: {supported}")

    destination_directory.mkdir(parents=True, exist_ok=True)
    staged = destination_directory / f".upload-{uuid.uuid4().hex}{extension}"
    size = 0
    try:
        with staged.open("xb") as handle:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > config.MAX_UPLOAD_BYTES:
                    raise UploadTooLarge(
                        f"Audio exceeds the {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit"
                    )
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())

        if size == 0:
            raise CorruptAudio("Uploaded audio is empty")
        if progress:
            progress(20, "正在验证音频")

        return await to_thread.run_sync(
            _canonicalize_staged,
            original_filename,
            extension,
            staged,
            destination_directory,
            progress,
        )
    finally:
        staged.unlink(missing_ok=True)
