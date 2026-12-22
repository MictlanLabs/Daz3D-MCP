from __future__ import annotations

import gzip
import os
import shutil
import time
import uuid
import zlib
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from daz3d_mcp.paths import config_dir
from daz3d_mcp.render_outputs import GZIP_MAGIC, file_sha1, scene_content_sha1
from daz3d_mcp.state_files import copy_file_atomic, read_json_object, remove_file, write_json_atomic

RECORD_VERSION = 1
INFO_NAME = "info.json"
PENDING_NAME = "pending.json"
SCENE_NAME = "scene.duf"
ASIDE_NAME = "saved-before.duf"
HOLD_SUFFIX = ".dazmcp-hold"
ID_PREFIX = "cp-"
LIVE = "unsaved_changes"
SAVED = "saved_file"
MANUAL = "manual"
INTERRUPTED = "interrupted"
QUIET_SECONDS = 120.0
ABANDON_AFTER_SECONDS = 3600.0
TAIL_BYTES = 64
MEGABYTE = 1024 * 1024


@dataclass(frozen=True)
class Checkpoint:
    id: str
    kind: str
    reason: str
    created_at: float
    scene: str | None = None
    label: str | None = None
    node_count: int | None = None
    version_from: float | None = None
    hold: str | None = None
    size: int = 0
    sha1: str = ""
    content: str = ""

    @property
    def automatic(self) -> bool:
        return self.reason != MANUAL


def checkpoint_from(data: dict[str, object] | None) -> Checkpoint | None:
    if not data or not isinstance(data.get("id"), str) or not isinstance(data.get("created_at"), (int, float)):
        return None
    known = {f.name for f in fields(Checkpoint)}
    try:
        return Checkpoint(**{k: v for k, v in data.items() if k in known})
    except TypeError:
        return None


def stamp(seconds: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(seconds))


def scene_key(path: str | None) -> str:
    return os.path.normcase(os.path.normpath(path)) if path else ""


def inspect_scene(path: Path) -> tuple[str, str | None]:
    try:
        size = path.stat().st_size
        if size == 0:
            return "", "it is empty"
        with open(path, "rb") as fh:
            packed = fh.read(len(GZIP_MAGIC)) == GZIP_MAGIC
            fh.seek(max(size - TAIL_BYTES, 0))
            if not packed and not fh.read().rstrip().endswith(b"}"):
                return "", "it is cut short"
        return scene_content_sha1(path), None
    except FileNotFoundError:
        return "", "it is missing"
    except (EOFError, zlib.error, gzip.BadGzipFile):
        return "", "it is cut short or damaged"
    except OSError as exc:
        return "", f"it cannot be read ({exc})"


def summary(cp: Checkpoint) -> dict[str, object]:
    out: dict[str, object] = {"id": cp.id, "created": stamp(cp.created_at), "kind": cp.kind, "reason": cp.reason,
                              "scene": cp.scene, "size_mb": round(cp.size / MEGABYTE, 2)}
    if cp.label:
        out["label"] = cp.label
    if cp.node_count is not None:
        out["node_count"] = cp.node_count
    if cp.version_from is not None:
        out["version_from"] = stamp(cp.version_from)
    return out


class CheckpointStore:
    def __init__(self, root: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self.root = root
        self.clock = clock

    @property
    def folder(self) -> Path:
        return self.root or config_dir() / "checkpoints"

    def _home(self, checkpoint_id: str) -> Path:
        return self.folder / checkpoint_id

    def file(self, checkpoint_id: str) -> Path:
        return self._home(checkpoint_id) / SCENE_NAME

    def aside_file(self, checkpoint_id: str) -> Path:
        return self._home(checkpoint_id) / ASIDE_NAME

    def _valid_id(self, checkpoint_id: str) -> bool:
        return checkpoint_id.startswith(ID_PREFIX) and all(c.isalnum() or c == "-" for c in checkpoint_id)

    def _new_id(self, now: float) -> str:
        return f"{ID_PREFIX}{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{uuid.uuid4().hex[:6]}"

    def contains(self, path: str | None) -> bool:
        if not path:
            return False
        inside = scene_key(str(self.folder.resolve()))
        return scene_key(str(Path(path).resolve())).startswith(inside + os.sep)

    def origin(self, path: str | None) -> str | None:
        if not path or not self.contains(path):
            return path
        cp = self.read(Path(path).parent.name)
        return cp.scene if cp else None

    def read(self, checkpoint_id: str) -> Checkpoint | None:
        if not self._valid_id(checkpoint_id):
            return None
        return checkpoint_from(read_json_object(self._home(checkpoint_id) / INFO_NAME))

    def _records(self, name: str) -> list[Checkpoint]:
        if not self.folder.is_dir():
            return []
        found = [checkpoint_from(read_json_object(path)) for path in self.folder.glob(f"{ID_PREFIX}*/{name}")]
        return sorted((cp for cp in found if cp is not None), key=lambda cp: cp.created_at, reverse=True)

    def all(self) -> list[Checkpoint]:
        return self._records(INFO_NAME)

    def pending(self) -> list[Checkpoint]:
        return self._records(PENDING_NAME)

    def of_scene(self, path: str | None) -> list[Checkpoint]:
        key = scene_key(path)
        return [cp for cp in self.all() if scene_key(cp.scene) == key]

    def begin(self, kind: str, reason: str, scene: str | None, label: str | None = None,
              node_count: int | None = None, hold: str | None = None, version_from: float | None = None) -> Checkpoint:
        now = self.clock()
        cp = Checkpoint(id=self._new_id(now), kind=kind, reason=reason, created_at=now, scene=scene, label=label,
                        node_count=node_count, version_from=version_from, hold=hold)
        write_json_atomic(self._home(cp.id) / PENDING_NAME, {"version": RECORD_VERSION, **asdict(cp)})
        return cp

    def finish(self, cp: Checkpoint) -> Checkpoint | None:
        file = self.file(cp.id)
        content, problem = inspect_scene(file)
        if problem is not None:
            return None
        done = replace(cp, hold=None, size=file.stat().st_size, sha1=file_sha1(file) or "", content=content)
        write_json_atomic(self._home(cp.id) / INFO_NAME, {"version": RECORD_VERSION, **asdict(done)})
        remove_file(self._home(cp.id) / PENDING_NAME)
        return done

    def finish_or_delete(self, cp: Checkpoint) -> Checkpoint | None:
        done = self.finish(cp)
        if done is None:
            self.delete(cp.id)
        return done

    def keep_file(self, source: Path, reason: str, label: str | None = None,
                  node_count: int | None = None) -> Checkpoint | None:
        content, problem = inspect_scene(source)
        if problem is not None:
            return None
        for cp in self.of_scene(source.as_posix()):
            same_use = reason != MANUAL or (cp.reason == MANUAL and label in (None, cp.label))
            if cp.content == content and same_use and self.file(cp.id).is_file():
                return cp
        cp = self.begin(SAVED, reason, source.as_posix(), label, node_count, version_from=source.stat().st_mtime)
        try:
            shutil.copyfile(source, self.file(cp.id))
        except OSError:
            self.delete(cp.id)
            raise
        return self.finish_or_delete(cp)

    def problem(self, cp: Checkpoint) -> str | None:
        file = self.file(cp.id)
        if file.is_file() and file.stat().st_size and file_sha1(file) != cp.sha1:
            return "it changed after it was made"
        return inspect_scene(file)[1]

    def place(self, cp: Checkpoint, target: Path) -> None:
        copy_file_atomic(self.file(cp.id), target)

    def _finish_aside(self, cp: Checkpoint) -> Checkpoint | None:
        aside = self.aside_file(cp.id)
        if not cp.scene or inspect_scene(aside)[1] is not None:
            return None
        kept = self.begin(SAVED, INTERRUPTED, cp.scene, cp.label, version_from=aside.stat().st_mtime)
        aside.replace(self.file(kept.id))
        return self.finish_or_delete(kept)

    def settle(self, resolved: Collection[str] = ()) -> list[Checkpoint]:
        found: list[Checkpoint | None] = []
        for cp in self.pending():
            age = self.clock() - cp.created_at
            if (cp.hold and Path(cp.hold).exists()) or (cp.id not in resolved and age < QUIET_SECONDS):
                continue
            found.append(self._finish_aside(cp))
            done = self.finish(cp)
            found.append(done)
            if done is None and (cp.id in resolved or age > ABANDON_AFTER_SECONDS):
                self.delete(cp.id)
        return [cp for cp in found if cp is not None]

    def delete(self, checkpoint_id: str) -> bool:
        home = self._home(checkpoint_id)
        if not self._valid_id(checkpoint_id) or not home.is_dir():
            return False
        shutil.rmtree(home, ignore_errors=True)
        return not home.exists()

    def prune(self, keep: int, max_bytes: int, protect: Collection[str] = ()) -> list[str]:
        groups: dict[tuple[str, bool], list[Checkpoint]] = {}
        newest: dict[str, str] = {}
        every = self.all()
        for cp in every:
            key = scene_key(cp.scene)
            groups.setdefault((key, cp.automatic), []).append(cp)
            newest.setdefault(key, cp.id)
        extra = [cp for group in groups.values() for cp in group[max(keep, 1):] if cp.id not in protect]
        dropped = {cp.id for cp in extra}
        total = sum(cp.size for cp in every if cp.id not in dropped)
        for cp in reversed(every):
            if total <= max_bytes:
                break
            if cp.automatic and cp.id not in dropped and cp.id not in protect and newest[scene_key(cp.scene)] != cp.id:
                dropped.add(cp.id)
                total -= cp.size
        return [checkpoint_id for checkpoint_id in dropped if self.delete(checkpoint_id)]

    def unsaved_after_save(self, path: str) -> Checkpoint | None:
        try:
            saved_at = Path(path).stat().st_mtime
        except OSError:
            return None
        newest = next((cp for cp in self.of_scene(path) if cp.kind == LIVE), None)
        return newest if newest is not None and newest.created_at > saved_at else None
