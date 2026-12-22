"""Turns a folder of rendered frames into a video with ffmpeg.

Daz Studio ships its own ffmpeg (on Windows in <install>/bin/ffmpeg.exe), so
most users need nothing extra. A ffmpeg on PATH, the "ffmpeg" setting or the
DAZ3D_MCP_FFMPEG environment variable win over it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from daz3d_mcp.daz_locate import find_daz_installs

FORMATS = ("mp4", "gif", "webm")
DEFAULT_CRF = {"mp4": 18, "webm": 30}
WEBM_ENCODERS = ("libvpx-vp9", "libvpx")
CODEC_NAMES = {"libvpx-vp9": "vp9", "libvpx": "vp8", "libx264": "h264", "gif": "gif"}


class VideoError(Exception):
    pass


def _exe_name() -> str:
    return "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"


def find_ffmpeg(configured: str | None = None) -> str | None:
    """Path of an ffmpeg to use, or None."""
    for candidate in (configured, os.environ.get("DAZ3D_MCP_FFMPEG")):
        if candidate and Path(candidate).expanduser().is_file():
            return str(Path(candidate).expanduser())
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    name = _exe_name()
    for install in find_daz_installs():
        for folder in (install.root / "bin", install.root, install.executable.parent,
                       install.executable.parent.parent / "Resources"):
            exe = folder / name
            if exe.is_file():
                return str(exe)
    return None


_encoder_cache: dict[str, frozenset[str]] = {}


def encoders(ffmpeg: str) -> frozenset[str]:
    if ffmpeg in _encoder_cache:
        return _encoder_cache[ffmpeg]
    try:
        proc = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return frozenset()
    names = frozenset(parts[1] for parts in (line.split() for line in proc.stdout.splitlines())
                      if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS")
    _encoder_cache[ffmpeg] = names
    return names


def webm_encoder(ffmpeg: str) -> str:
    found = encoders(ffmpeg)
    for name in WEBM_ENCODERS:
        if name in found:
            return name
    raise VideoError(f"This ffmpeg ({ffmpeg}) cannot make WebM: it has no VP9 or VP8 encoder (libvpx). Install a "
                     "full ffmpeg build, then put it on PATH or set \"ffmpeg\" in ~/.daz3d-mcp/settings.json.")


def codec_of(ffmpeg: str, fmt: str) -> str:
    if fmt == "webm":
        return CODEC_NAMES[webm_encoder(ffmpeg)]
    return CODEC_NAMES["libx264" if fmt == "mp4" else "gif"]


def _concat_list(frames: list[Path], list_path: Path) -> None:
    lines = ["file '" + f.as_posix().replace("'", "'\\''") + "'" for f in frames]
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def webm_filter(side_mask: bool) -> str:
    even = "pad=ceil(iw/2)*2:ceil(ih/2)*2"
    if not side_mask:
        return even
    return (f"format=rgba,{even}:color=black@0,split[color][alpha];[color]format=rgb24[rgb];"
            "[alpha]alphaextract,format=rgb24[mask];[rgb][mask]hstack=inputs=2")


def encode(ffmpeg: str, frames: list[Path], out: Path, fps: float, fmt: str = "mp4",
           gif_width: int = 640, timeout: float = 1800.0, crf: int | None = None, side_mask: bool = False) -> Path:
    """Encodes the frames (in order) into out. Returns out."""
    if fmt not in FORMATS:
        raise VideoError(f"Unknown video format {fmt!r}; use one of {', '.join(FORMATS)}.")
    if not frames:
        raise VideoError("No frames to encode.")
    if side_mask and fmt != "webm":
        raise VideoError("side_mask needs video_format webm.")
    webm = webm_encoder(ffmpeg) if fmt == "webm" else None
    list_path = out.with_name(out.stem + "-frames.txt")
    _concat_list(frames, list_path)
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-r", f"{fps:g}",
           "-f", "concat", "-safe", "0", "-i", str(list_path)]
    if fmt == "mp4":
        # yuv420p plays everywhere (Windows, macOS, browsers); it needs even sizes.
        cmd += ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-r", f"{fps:g}", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", "-crf", str(DEFAULT_CRF["mp4"] if crf is None else crf),
                "-movflags", "+faststart", str(out)]
    elif webm is not None:
        cmd += ["-vf", webm_filter(side_mask), "-r", f"{fps:g}", "-an", "-c:v", webm, "-pix_fmt", "yuv420p",
                "-crf", str(DEFAULT_CRF["webm"] if crf is None else crf), "-b:v", "0", "-deadline", "good",
                "-cpu-used", "2", "-auto-alt-ref", "0" if webm == "libvpx" else "1"]
        if webm == "libvpx-vp9":
            cmd += ["-row-mt", "1"]
        cmd.append(str(out))
    else:
        cmd += ["-vf", f"fps={fps:g},scale='min({gif_width},iw)':-2:flags=lanczos,split[a][b];"
                       "[a]palettegen[p];[b][p]paletteuse", "-loop", "0", str(out)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VideoError(f"ffmpeg did not run: {exc}") from exc
    finally:
        try:
            list_path.unlink()
        except OSError:
            pass
    if proc.returncode != 0 or not out.is_file():
        raise VideoError("ffmpeg failed: " + (proc.stderr or proc.stdout or "").strip()[-800:])
    return out
