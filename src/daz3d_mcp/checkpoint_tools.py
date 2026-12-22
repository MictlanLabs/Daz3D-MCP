from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from daz3d_mcp.checkpoints import HOLD_SUFFIX, LIVE, MANUAL, Checkpoint, CheckpointStore, scene_key, summary
from daz3d_mcp.cull_tools import Culler
from daz3d_mcp.errors import DazToolError
from daz3d_mcp.jobs import JobStore
from daz3d_mcp.settings import Settings
from daz3d_mcp.transport import DazError

CHANGES_SCENE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

Call = Callable[..., Awaitable[Any]]

STILL_RUNNING = ("dialog_open", "timeout", "busy")
NOT_REACHABLE = ("bridge_not_found", "bridge_unreachable", "unauthorized", "daz_not_found")
NEVER_SAVED = "never_saved"
GIGABYTE = 1024 ** 3

REPLACED_VERSION = "the version of the file this save replaced"
DISCARDED_CHANGES = "the unsaved changes of the scene that was replaced"
BEFORE_CALL = "the scene with its unsaved changes, as it was before this call"
NOT_MARKED = ("Daz Studio now shows the scene as saved, but its file does not have the latest changes: save it with "
              "scene_save before closing it.")


@dataclass(frozen=True)
class OpenScene:
    filename: str | None
    modified: bool
    node_count: int | None


def _never_saved() -> DazToolError:
    return DazToolError(DazError(
        NEVER_SAVED, "The scene has never been saved, so it has no file to keep restore points for.",
        "Save it once with scene_save(path=...); from then on it can have restore points."))


def _with_extension(path: str) -> str:
    return path if path.lower().endswith(".duf") else path + ".duf"


class Keeper:
    def __init__(self, call: Call, culler: Culler, settings: Callable[[], Settings],
                 job_store: JobStore | None = None, store: CheckpointStore | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.call = call
        self.culler = culler
        self.settings = settings
        self.job_store = job_store or JobStore()
        self.store = store or CheckpointStore(clock=clock)
        self.clock = clock
        self.checked_at: dict[str, float] = {}
        self.can_mark_unsaved = True

    async def scene(self) -> OpenScene:
        data = (await self.call("status")).get("scene") or {}
        return OpenScene(data.get("filename"), bool(data.get("modified")), data.get("node_count"))

    async def settle(self) -> list[Checkpoint]:
        waiting = await anyio.to_thread.run_sync(self.store.pending)
        if not waiting:
            return []
        held = [cp for cp in waiting if cp.hold and Path(cp.hold).exists()]
        if held:
            await self.call("checkpoint_settle", {"items": [
                {"file": cp.scene, "hold": cp.hold, "aside_path": self.store.aside_file(cp.id).as_posix()}
                for cp in held]})
        resolved = [cp.id for cp in held]
        return await anyio.to_thread.run_sync(lambda: self.store.settle(resolved))

    async def prune(self, *protect: str) -> None:
        settings = self.settings()
        limit = int(settings.max_checkpoints_gb * GIGABYTE)
        await anyio.to_thread.run_sync(lambda: self.store.prune(settings.keep_checkpoints, limit, protect))

    async def capture(self, scene: OpenScene, reason: str, label: str | None = None) -> tuple[Checkpoint, bool]:
        if not scene.filename:
            raise _never_saved()
        if scene.filename != _with_extension(scene.filename):
            raise ToolError(f"{scene.filename} is not a .duf file. Save the scene as .duf first with "
                            "scene_save(path=...).")
        hold = scene.filename + HOLD_SUFFIX
        cp = self.store.begin(LIVE, reason, scene.filename, label, scene.node_count, hold=hold)
        try:
            async with self.culler.lifted():
                result = await self.call("scene_checkpoint",
                                         {"out_path": self.store.file(cp.id).as_posix(), "hold_path": hold})
        except DazToolError as exc:
            if exc.code not in STILL_RUNNING + NOT_REACHABLE and not Path(hold).exists():
                self.store.delete(cp.id)
            raise
        kept = await anyio.to_thread.run_sync(lambda: self.store.finish_or_delete(cp))
        if kept is None:
            raise ToolError("Daz Studio reported the restore point done, but its file is missing or cut short. "
                            "The scene and its file were not changed.")
        return kept, bool(result.get("modified"))

    async def create(self, label: str | None) -> dict[str, object]:
        await self.settle()
        scene = await self.scene()
        if not scene.filename:
            raise _never_saved()
        if self.store.contains(scene.filename):
            raise ToolError("The open scene is itself the file of a restore point. Save it to its own file with "
                            f"scene_save(path=...) first (it came from {self.store.origin(scene.filename)}).")
        source = Path(scene.filename)
        note: str | None = None
        if scene.modified or not source.is_file():
            cp, marked = await self.capture(scene, MANUAL, label)
            note = None if marked else NOT_MARKED
        else:
            kept = await self._keep_file(source, MANUAL, label, scene.node_count)
            if kept is None:
                raise ToolError(f"{source} is not a complete scene file. Save the scene again with scene_save.")
            cp = kept
        await self.prune(cp.id)
        out: dict[str, object] = {"checkpoint": summary(cp), "file": self.store.file(cp.id).as_posix()}
        if note:
            out["warning"] = note
        return out

    async def _keep_file(self, source: Path, reason: str, label: str | None = None,
                         node_count: int | None = None) -> Checkpoint | None:
        return await anyio.to_thread.run_sync(lambda: self.store.keep_file(source, reason, label, node_count))

    async def before_save(self, path: str | None, overwrite: bool, keep: bool) -> dict[str, object] | None:
        await self.settle()
        target = _with_extension(path) if path else None
        current: str | None = None
        if target is None or (not overwrite and Path(target).is_file()):
            current = (await self.scene()).filename
        if target is None and current:
            target = _with_extension(current)
        if self.store.contains(target):
            origin = self.store.origin(target) if path is None else None
            raise ToolError("That is the file of a restore point, and saving there would overwrite it. Pass another "
                            "path to scene_save" + (f" (this scene came from {origin})." if origin else "."))
        if not keep or not target or not Path(target).is_file():
            return None
        if path and not overwrite and scene_key(target) != scene_key(current):
            return None
        try:
            cp = await self._keep_file(Path(target), "scene_save")
        except OSError as exc:
            raise ToolError(f"Could not keep the current version of {target} ({exc}), so nothing was saved. Free disk "
                            "space, or pass checkpoint=false to save without keeping it.") from exc
        if cp is None:
            return {"skipped": "the file this save replaced was not a complete scene"}
        await self.prune(cp.id)
        return {"id": cp.id, "holds": REPLACED_VERSION}

    async def replace_scene(self, reason: str, tool: str, args: dict[str, object], keep: bool
                            ) -> tuple[dict[str, object], Checkpoint | None]:
        scene = await self.scene() if keep else None
        if scene is None or not scene.modified:
            return await self.call(tool, args), None
        origin = self.store.origin(scene.filename)
        try:
            cp = self.store.begin(LIVE, reason, origin, node_count=scene.node_count)
        except OSError as exc:
            raise ToolError(f"Could not keep the unsaved changes ({exc}), so the scene was left as it is. Free disk "
                            "space and try again.") from exc
        record = None
        if self.culler.active():
            _, record = await self.culler.lift_for_save()
        try:
            result = await self.call(tool, {**args, "checkpoint_path": self.store.file(cp.id).as_posix()})
        except DazToolError as exc:
            if exc.code in STILL_RUNNING:
                raise
            reachable = exc.code not in NOT_REACHABLE
            if record is not None and reachable:
                await self.culler.reapply(record)
            settle = self.store.finish_or_delete if reachable else self.store.finish
            lost = await anyio.to_thread.run_sync(lambda: settle(cp))
            if lost is not None:
                exc.details = {"details": exc.details, "checkpoint": lost.id, "holds": DISCARDED_CHANGES}
            raise
        return result, await anyio.to_thread.run_sync(lambda: self.store.finish_or_delete(cp))

    async def with_discarded(self, result: dict[str, object], kept: Checkpoint | None) -> dict[str, object]:
        if kept is None:
            return result
        await self.prune(kept.id)
        return {**result, "checkpoint": {"id": kept.id, "holds": DISCARDED_CHANGES}}

    def _recent(self, scene: OpenScene) -> bool:
        window = self.settings().checkpoint_minutes * 60
        key = scene_key(scene.filename)
        if key not in self.checked_at and scene.filename:
            newest = next((cp for cp in self.store.of_scene(scene.filename) if cp.kind == LIVE), None)
            if newest is not None:
                self.checked_at[key] = newest.created_at
        return self.clock() - self.checked_at.get(key, float("-inf")) < window

    async def before_risky(self, reason: str) -> dict[str, object] | None:
        if not self.settings().auto_checkpoints or not self.can_mark_unsaved or self.job_store.live():
            return None
        try:
            await self.settle()
            scene = await self.scene()
            if not scene.modified or self.store.contains(scene.filename) or self._recent(scene):
                return None
            self.checked_at[scene_key(scene.filename)] = self.clock()
            cp, self.can_mark_unsaved = await self.capture(scene, reason)
        except DazToolError as exc:
            if exc.code in STILL_RUNNING + NOT_REACHABLE:
                raise
            return {"skipped": exc.code, "note": " ".join(filter(None, [exc.message, exc.hint]))}
        except (OSError, ToolError) as exc:
            return {"skipped": "failed", "note": str(exc)}
        await self.prune(cp.id)
        out: dict[str, object] = {"id": cp.id, "holds": BEFORE_CALL}
        if not self.can_mark_unsaved:
            out["warning"] = NOT_MARKED
        return out

    def unsaved_after_save(self, path: str) -> dict[str, object] | None:
        cp = self.store.unsaved_after_save(path)
        if cp is None:
            return None
        return {**summary(cp), "note": "This restore point has changes that were never saved to this file, for example "
                                       "because Daz Studio closed. Ask the user whether to bring it back with "
                                       "scene_restore."}

    async def listing(self, every_scene: bool, limit: int) -> dict[str, object]:
        filename: str | None = None
        reachable = True
        try:
            await self.settle()
            filename = self.store.origin((await self.scene()).filename)
        except DazToolError:
            reachable = False
        found = await anyio.to_thread.run_sync(self.store.all)
        shown = found if every_scene or not filename else [
            cp for cp in found if scene_key(cp.scene) == scene_key(filename)]
        out: dict[str, object] = {"scene": filename, "checkpoints": [summary(cp) for cp in shown[:limit]],
                                  "shown": min(limit, len(shown)), "total": len(shown),
                                  "other_scenes": len(found) - len(shown),
                                  "all_size_mb": round(sum(cp.size for cp in found) / (1024 * 1024), 1),
                                  "folder": self.store.folder.as_posix()}
        if not reachable:
            out["note"] = "Daz Studio is closed or busy, so these are the restore points of every scene."
        return out

    def _find(self, checkpoint_id: str) -> Checkpoint:
        cp = self.store.read(checkpoint_id)
        if cp is None:
            recent = [c.id for c in self.store.all()[:5]]
            raise ToolError(f"No restore point {checkpoint_id!r}. "
                            + (f"The latest are {', '.join(recent)}; " if recent else "There are none yet; ")
                            + "scene_checkpoint(action=\"list\") shows them.")
        problem = self.store.problem(cp)
        if problem:
            raise ToolError(f"Restore point {cp.id} cannot be used: {problem}. Pick another one.")
        return cp

    def _target(self, cp: Checkpoint, path: str | None, overwrite: bool) -> Path:
        chosen = _with_extension(path) if path else cp.scene
        if not chosen:
            raise ToolError(f"Restore point {cp.id} comes from a scene that was never saved: pass path to say where to "
                            "save it.")
        target = Path(chosen)
        if self.store.contains(chosen):
            raise ToolError("Restore it outside the restore points folder.")
        if not target.parent.is_dir():
            raise ToolError(f"Folder does not exist: {target.parent}. Pass another path.")
        if path and target.exists() and not overwrite and scene_key(chosen) != scene_key(cp.scene):
            raise ToolError(f"{target} already exists. Pass overwrite=true or another path.")
        return target

    async def restore(self, checkpoint_id: str, path: str | None, overwrite: bool) -> dict[str, object]:
        await self.settle()
        cp = await anyio.to_thread.run_sync(lambda: self._find(checkpoint_id))
        target = self._target(cp, path, overwrite)
        existed = target.is_file()
        try:
            before = await self._keep_file(target, "scene_restore") if existed else None
            await anyio.to_thread.run_sync(lambda: self.store.place(cp, target))
        except OSError as exc:
            raise ToolError(f"Could not write {target} ({exc}). Nothing was restored.") from exc
        try:
            result, unsaved = await self.replace_scene(
                "scene_restore", "scene_open",
                {"path": target.as_posix(), "merge": False, "discard_changes": True}, keep=True)
        except DazToolError as exc:
            if exc.code not in STILL_RUNNING:
                await anyio.to_thread.run_sync(lambda: self._undo_place(before, existed, target))
            raise
        out: dict[str, object] = {"restored": summary(cp), "opened": result.get("opened"),
                                  "node_count": result.get("node_count"), "frames": result.get("frames")}
        kept: dict[str, str] = {}
        if before is not None and before.id != cp.id:
            kept["file_before"] = before.id
        if unsaved is not None:
            kept["unsaved_changes"] = unsaved.id
        if kept:
            out["undo"] = {**kept, "note": "Restore points with the file as it was before this and with the unsaved "
                                           "changes of the scene that was open; restore one to go back."}
        await self.prune(cp.id, *kept.values())
        return out

    def _undo_place(self, before: Checkpoint | None, existed: bool, target: Path) -> None:
        if before is not None:
            self.store.place(before, target)
        elif not existed:
            target.unlink(missing_ok=True)


def register(mcp: FastMCP, call: Call, culler: Culler, settings: Callable[[], Settings],
             job_store: JobStore) -> Keeper:
    keeper = Keeper(call, culler, settings, job_store)

    @mcp.tool(annotations=CHANGES_SCENE)
    async def scene_checkpoint(
        action: Annotated[Literal["create", "list"], Field(description="create: keep the scene as it is now; "
                                                                       "list: show what can be restored.")
                          ] = "create",
        label: Annotated[str | None, Field(max_length=120, description="What this point is, e.g. \"before the "
                                                                       "new outfit\".")] = None,
        every_scene: Annotated[bool, Field(description="With list: also other scenes' points.")] = False,
        limit: Annotated[int, Field(ge=1, le=200, description="With list: how many, newest first.")] = 20,
    ) -> dict:
        """Keeps a restore point: a full copy of the open scene, unsaved changes included, that scene_restore
        brings back. The scene, its file and its unsaved state stay as they are. Make one before a risky change
        (many deletions, a new outfit, an import, a long script). Points are also made automatically: scene_save
        keeps the version it replaces, scene_new and scene_open keep the changes they discard, and run_script
        and the render tools keep unsaved work first. list also works with Daz Studio closed or busy."""
        if action == "list":
            return await keeper.listing(every_scene, limit)
        job_store.ensure_idle("scene_checkpoint")
        return await keeper.create(label)

    @mcp.tool(annotations=DESTRUCTIVE)
    async def scene_restore(
        checkpoint: Annotated[str, Field(description="Id from scene_checkpoint (cp-...).")],
        path: Annotated[str | None, Field(description="Absolute .duf path to restore to, leaving the original "
                                                      "file alone. Default: the scene's own file.")] = None,
        overwrite: Annotated[bool, Field(description="With path: allow replacing another existing file.")] = False,
    ) -> dict:
        """Brings back a restore point: writes it to the scene's file (or to path) and opens it. The file as it
        was and any unsaved changes in the open scene are kept first as restore points (undo in the result), so
        a restore can be undone. Ask the user first: it replaces the open scene."""
        job_store.ensure_idle("scene_restore")
        if path and not Path(path).expanduser().is_absolute():
            raise ToolError(f"Use an absolute path (got {path!r}).")
        result = await keeper.restore(checkpoint, Path(path).expanduser().as_posix() if path else None, overwrite)
        culler.forget()
        return result

    return keeper
