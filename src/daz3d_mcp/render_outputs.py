from __future__ import annotations

import gzip
import hashlib
import json
import re
import time
import zlib
from pathlib import Path
from typing import IO, TypeAlias

MANIFEST_NAME = "render-manifest.json"
MANIFEST_VERSION = 1
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_END = b"IEND\xaeB`\x82"
JPEG_START = b"\xff\xd8"
JPEG_END = b"\xff\xd9"
TAIL_BYTES = 64
GZIP_MAGIC = b"\x1f\x8b"
CHUNK_BYTES = 1 << 20
VOLATILE_HEAD_BYTES = 4096
VOLATILE_FIELDS = re.compile(rb'"(?:modified|revision)"\s*:\s*"[^"]*"')
SETTINGS_NOISE = ("not_found", "dialogs")

DONE = "done"
MISSING = "missing"
BROKEN = "broken"
STALE = "stale"

JsonValue: TypeAlias = str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]


def image_problem(path: Path) -> str | None:
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return "missing"
    except OSError as exc:
        return f"unreadable ({exc})"
    if size == 0:
        return "empty (0 bytes)"
    try:
        with open(path, "rb") as fh:
            head = fh.read(len(PNG_SIGNATURE))
            fh.seek(max(size - TAIL_BYTES, 0))
            tail = fh.read()
    except OSError as exc:
        return f"unreadable ({exc})"
    if head.startswith(PNG_SIGNATURE):
        return None if tail.endswith(PNG_END) else "an incomplete PNG (no end chunk)"
    if head.startswith(JPEG_START):
        return None if tail.rstrip(b"\x00").endswith(JPEG_END) else "an incomplete JPEG (no end marker)"
    return "not a PNG or JPEG image"


def file_sha1(path: Path) -> str | None:
    h = hashlib.sha1()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def fingerprint(value: object) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _scene_sha1(fh: IO[bytes]) -> str:
    h = hashlib.sha1(VOLATILE_FIELDS.sub(b"", fh.read(VOLATILE_HEAD_BYTES)))
    for chunk in iter(lambda: fh.read(CHUNK_BYTES), b""):
        h.update(chunk)
    return h.hexdigest()


def scene_content_sha1(path: Path) -> str:
    with open(path, "rb") as fh:
        packed = fh.read(len(GZIP_MAGIC)) == GZIP_MAGIC
        fh.seek(0)
        if not packed:
            return _scene_sha1(fh)
        with gzip.GzipFile(fileobj=fh) as unpacked:
            return _scene_sha1(unpacked)


def scene_revision(filename: str | None) -> dict[str, str | None]:
    if not filename:
        return {"file": None, "content": None}
    try:
        try:
            return {"file": filename, "content": scene_content_sha1(Path(filename))}
        except (EOFError, gzip.BadGzipFile, zlib.error):
            with open(filename, "rb") as fh:
                return {"file": filename, "content": _scene_sha1(fh)}
    except OSError:
        return {"file": filename, "content": None}


def settings_key(settings: object) -> object:
    if isinstance(settings, dict):
        return {k: v for k, v in settings.items() if k not in SETTINGS_NOISE}
    return settings


class RenderManifest:
    def __init__(self, folder: Path):
        self.path = folder / MANIFEST_NAME
        self.outputs: dict[str, dict[str, JsonValue]] = {}
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("outputs"), dict):
            self.outputs = {k: v for k, v in data["outputs"].items() if isinstance(v, dict)}

    def status(self, file: Path, **expected: str) -> str:
        if not file.exists():
            return MISSING
        if image_problem(file) is not None:
            return BROKEN
        record = self.outputs.get(file.name)
        if record is None or any(record.get(k) != v for k, v in expected.items()):
            return STALE
        try:
            size = file.stat().st_size
        except OSError:
            return BROKEN
        if record.get("size") != size or record.get("sha1") != file_sha1(file):
            return STALE
        return DONE

    def record(self, file: Path, **values: JsonValue) -> None:
        entry: dict[str, JsonValue] = dict(values)
        entry["size"] = file.stat().st_size
        entry["sha1"] = file_sha1(file)
        entry["rendered_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.outputs[file.name] = entry
        self.save()

    def forget(self, file: Path) -> None:
        if self.outputs.pop(file.name, None) is not None:
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"version": MANIFEST_VERSION, "outputs": self.outputs}, indent=1,
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)
