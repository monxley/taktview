"""Allow-listed ffmpeg invocation. Never uses a shell; credentials stay redacted."""

from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from taktview.config import CompressionConfig, redact_source

logger = logging.getLogger(__name__)

ALLOWED_CODECS = {
    "h264": ("libx264", "libopenh264"),
    "h265": ("libx265",),
    "mjpeg": ("mjpeg",),
    "copy": ("copy",),
    "libx264": ("libx264",),
    "libx265": ("libx265",),
}
ALLOWED_PRESETS = frozenset({"ultrafast", "veryfast", "fast", "medium"})
ALLOWED_SCALES = {
    "": None,
    "640x360": (640, 360),
    "1280x720": (1280, 720),
    "1920x1080": (1920, 1080),
}
SAFE_ARG = frozenset(
    {
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        "-r",
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "-preset",
        "-crf",
        "-b:v",
        "-vf",
        "-frames:v",
        "-movflags",
        "+faststart",
        "+frag_keyframe+empty_moov",
        "libx264",
        "libx265",
        "libopenh264",
        "mjpeg",
        "copy",
        "ultrafast",
        "veryfast",
        "fast",
        "medium",
    }
)


class FFmpegError(RuntimeError):
    """Raised when ffmpeg is missing or encoding fails."""


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def probe_encoders() -> set[str]:
    if not ffmpeg_available():
        return set()
    try:
        completed = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    found: set[str] = set()
    for line in completed.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("V"):
            found.add(parts[1])
    return found


def resolve_encoder(codec: str, available: set[str] | None = None) -> str:
    mapped = {
        "libx264": "h264",
        "libx265": "h265",
    }.get(codec, codec)
    candidates = ALLOWED_CODECS.get(mapped)
    if not candidates:
        raise FFmpegError(f"codec '{codec}' is not allow-listed")
    if mapped == "copy":
        return "copy"
    encoders = available if available is not None else probe_encoders()
    for name in candidates:
        if not encoders or name in encoders:
            return name
    if mapped == "h264" and (not encoders or "mjpeg" in encoders):
        logger.warning("h264 encoder unavailable; falling back to mjpeg")
        return "mjpeg"
    raise FFmpegError(
        f"ffmpeg encoder for codec '{codec}' is not available in the installed ffmpeg"
    )


def _even(value: int) -> int:
    return value if value % 2 == 0 else value - 1


def build_encode_argv(
    *,
    width: int,
    height: int,
    fps: float,
    output: Path,
    compression: CompressionConfig,
    encoder: str | None = None,
) -> list[str]:
    if width < 2 or height < 2:
        raise FFmpegError("frame size is invalid")
    if fps <= 0 or fps > 60:
        raise FFmpegError("fps is out of range")
    chosen = encoder or resolve_encoder(compression.codec if compression.enabled else "mjpeg")
    if chosen not in {"libx264", "libx265", "libopenh264", "mjpeg", "copy"}:
        raise FFmpegError("encoder is not allow-listed")
    if compression.preset not in ALLOWED_PRESETS:
        raise FFmpegError("preset is not allow-listed")
    scale = ALLOWED_SCALES.get(compression.scale)
    if compression.scale not in ALLOWED_SCALES:
        raise FFmpegError("scale is not allow-listed")
    out_w, out_h = _even(width), _even(height)
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{out_w}x{out_h}",
        "-r",
        f"{fps:.3f}",
        "-i",
        "pipe:0",
        "-an",
    ]
    filters: list[str] = []
    if scale is not None:
        filters.append(f"scale={scale[0]}:{scale[1]}")
    if compression.max_fps is not None:
        filters.append(f"fps={int(compression.max_fps)}")
    if filters:
        argv.extend(["-vf", ",".join(filters)])
    if not compression.enabled or chosen == "copy":
        argv.extend(["-c:v", "mjpeg"])
    else:
        argv.extend(["-c:v", chosen])
        if chosen in {"libx264", "libx265"}:
            argv.extend(["-preset", compression.preset])
            if compression.bitrate_kbps:
                argv.extend(["-b:v", f"{int(compression.bitrate_kbps)}k"])
            else:
                argv.extend(["-crf", str(int(compression.crf))])
        elif chosen == "mjpeg":
            quality = max(2, min(31, int(round((compression.crf - 18) * 0.8 + 2))))
            argv.extend(["-q:v", str(quality)])
    argv.extend(["-movflags", "+frag_keyframe+empty_moov", str(output)])
    _assert_safe_argv(argv, output)
    return argv


def build_rtsp_argv(
    *,
    source: str,
    output: Path,
    compression: CompressionConfig,
    segment_seconds: int,
    encoder: str | None = None,
) -> list[str]:
    if not source.lower().startswith(("rtsp://", "rtsps://")):
        raise FFmpegError("RTSP recording requires an rtsp:// or rtsps:// source")
    chosen = encoder or resolve_encoder("copy" if not compression.enabled else compression.codec)
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-rtsp_transport",
        "tcp",
        "-i",
        source,
        "-t",
        str(int(segment_seconds)),
        "-an",
    ]
    if not compression.enabled or chosen == "copy":
        argv.extend(["-c:v", "copy"])
    else:
        argv.extend(["-c:v", chosen])
        if chosen in {"libx264", "libx265"}:
            argv.extend(["-preset", compression.preset, "-crf", str(int(compression.crf))])
    argv.append(str(output))
    _assert_safe_argv(argv, output, source=source)
    return argv


def _assert_safe_argv(argv: Sequence[str], output: Path, source: str | None = None) -> None:
    if not argv or argv[0] != "ffmpeg":
        raise FFmpegError("ffmpeg argv must start with ffmpeg")
    allowed_paths = {str(output)}
    if source is not None:
        allowed_paths.add(source)
    for item in argv[1:]:
        if item in allowed_paths:
            continue
        if item in SAFE_ARG:
            continue
        if item.replace(".", "", 1).replace("x", "", 1).isdigit():
            continue
        if item.endswith("k") and item[:-1].isdigit():
            continue
        if item.startswith("scale=") or item.startswith("fps="):
            continue
        if item in {"tcp"}:
            continue
        if item == "-rtsp_transport" or item == "-t" or item == "-q:v":
            continue
        raise FFmpegError(f"refusing unsafe ffmpeg argument: {item}")
    joined = " ".join(argv)
    if any(token in joined for token in (";", "|", "`", "$(", "&&", "||")):
        raise FFmpegError("refusing shell metacharacters in ffmpeg argv")


def redact_argv(argv: Sequence[str]) -> list[str]:
    redacted: list[str] = []
    for item in argv:
        if "://" in item and "@" in item:
            redacted.append(redact_source(item))
        else:
            redacted.append(item)
    return redacted


def encode_frames(
    frames: Sequence[np.ndarray],
    *,
    fps: float,
    output: Path,
    compression: CompressionConfig,
) -> None:
    if not frames:
        raise FFmpegError("no frames to encode")
    if not ffmpeg_available():
        raise FFmpegError("ffmpeg is not installed")
    height, width = frames[0].shape[:2]
    even_w, even_h = _even(width), _even(height)
    argv = build_encode_argv(
        width=even_w,
        height=even_h,
        fps=fps,
        output=output,
        compression=compression,
    )
    logger.info("encoding recording with %s", " ".join(redact_argv(argv)))
    proc = subprocess.Popen(  # noqa: S603 — argv is allow-listed, shell is never used
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdin is not None
    deadline = 120.0
    try:
        for frame in frames:
            cropped = frame[:even_h, :even_w]
            if cropped.shape[0] != even_h or cropped.shape[1] != even_w:
                raise FFmpegError("frame size changed during encode")
            proc.stdin.write(np.ascontiguousarray(cropped).tobytes())
        proc.stdin.close()
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        code = proc.wait(timeout=deadline)
    except Exception:
        _kill_process_group(proc)
        raise
    if code != 0:
        message = stderr.decode("utf-8", errors="replace")
        if "://" in message:
            message = redact_source(message)
        raise FFmpegError(f"ffmpeg encode failed: {message.strip() or code}")
    if not output.exists() or output.stat().st_size <= 0:
        raise FFmpegError("ffmpeg produced an empty recording")


def _kill_process_group(proc: subprocess.Popen[bytes]) -> None:
    import os
    import signal

    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        proc.kill()
        proc.wait(timeout=5)
