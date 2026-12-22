"""Render culling: leave out of the render what a camera cannot see.

render_cull works out, for one camera (and a set of frames), which nodes are
out of the picture or covered by other clothing, and switches off their
"Visible in Render". The viewport, "Visible" and the saved scene are not
changed: the record of what was hidden lives in ~/.daz3d-mcp/cull-active.json
so it can always be undone, and scene_save puts everything back before it
writes the file.
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, AsyncIterator, Awaitable, Callable, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from daz3d_mcp.jobs import JobStore
from daz3d_mcp.paths import config_dir
from daz3d_mcp.state_files import read_json_object, remove_file, write_json_atomic
from daz3d_mcp.transport import read_bridge_info

CHANGES_SCENE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

Call = Callable[..., Awaitable[Any]]

MAX_SAMPLED_FRAMES = 12


def sample_frames(start: int, end: int, samples: int) -> list[int]:
    """Up to `samples` frames spread evenly from start to end, both included."""
    if end < start:
        start, end = end, start
    count = end - start + 1
    if count <= samples:
        return list(range(start, end + 1))
    if samples <= 1:
        return [start]
    return sorted({start + round(i * (count - 1) / (samples - 1)) for i in range(samples)})


RECORD_VERSION = 2
DAZ_RESTARTED = "daz_restarted"
SCENE_CHANGED = "scene_changed"
MAX_ORPHANED = 20


def current_daz_session() -> str | None:
    info = read_bridge_info()
    if info is None or info.pid is None:
        return None
    return f"{info.pid}:{info.port}"


def _labels(entries: list[dict[str, object]]) -> list[str]:
    return [str(e.get("label") or e.get("id")) for e in entries]


class Culler:

    def __init__(self, call: Call, record_path: Path | None = None,
                 daz_session: Callable[[], str | None] | None = None) -> None:
        self.call = call
        self.path = record_path or config_dir() / "cull-active.json"
        self.orphan_path = self.path.with_name("cull-orphaned.json")
        self.daz_session = daz_session or current_daz_session

    def active(self) -> dict | None:
        data = read_json_object(self.path)
        if not data or not isinstance(data.get("nodes"), list) or not data["nodes"]:
            return None
        return data

    def _write(self, record: dict | None) -> None:
        if not record or not record.get("nodes"):
            remove_file(self.path)
            return
        write_json_atomic(self.path, record)

    def forget(self) -> None:
        self._write(None)

    def _set_aside(self, record: dict, reason: str) -> dict:
        earlier = read_json_object(self.orphan_path) or {}
        kept = earlier.get("records") if isinstance(earlier.get("records"), list) else []
        entry = dict(record, set_aside=reason, set_aside_time=time.strftime("%Y-%m-%d %H:%M:%S"))
        write_json_atomic(self.orphan_path, {"records": ([entry] + kept)[:MAX_ORPHANED]})
        self._write(None)
        why = ("Daz Studio was restarted" if reason == DAZ_RESTARTED
               else "the scene in Daz Studio is not the one the cull was made in")
        return {"restored": [], "missing": [], "skipped": reason, "orphaned": _labels(record["nodes"]),
                "camera": record.get("camera"),
                "note": f"Nothing was changed: {why}. The record was moved to {self.orphan_path.name}. If that "
                        "scene was saved from Daz Studio while these nodes were out of the render, open it and "
                        "switch their Visible in Render back on."}

    def _session_changed(self, record: dict) -> bool:
        then = record.get("daz_session")
        now = self.daz_session()
        return bool(then and now and then != now)

    async def _put_back(self, record: dict) -> tuple[dict, list[dict[str, object]]]:
        if self._session_changed(record):
            return self._set_aside(record, DAZ_RESTARTED), []
        res = await self.call("render_cull", {"action": "set", "ids": record["nodes"], "visible": True})
        matched = [e for e in record["nodes"] if str(e.get("id")) in {str(i) for i in res.get("matched_ids", [])}]
        if not matched:
            return self._set_aside(record, SCENE_CHANGED), []
        self._write(None)
        out = {"restored": res.get("changed", []), "missing": res.get("missing", []),
               "camera": record.get("camera")}
        if res.get("mismatched"):
            out["mismatched"] = res["mismatched"]
        return out, matched

    def _record(self, result: dict, ids: list[dict[str, object]]) -> dict:
        scene = result.get("scene") if isinstance(result.get("scene"), dict) else {}
        return {"version": RECORD_VERSION, "daz_session": self.daz_session(),
                "scene": {"filename": scene.get("filename")}, "camera": result.get("camera"),
                "frames": result.get("frames"), "nodes": ids, "owner_pid": os.getpid(),
                "time": time.strftime("%Y-%m-%d %H:%M:%S")}

    async def check(self, args: dict) -> dict:
        return await self.call("render_cull", dict(args, action="check"))

    async def hide(self, args: dict) -> dict:
        restored = await self.restore()
        result = await self.call("render_cull", dict(args, action="hide"))
        ids = result.pop("hidden_ids", [])
        self._write(self._record(result, ids))
        result.pop("scene", None)
        if restored.get("restored"):
            result["restored_first"] = len(restored["restored"])
        if restored.get("skipped"):
            result["earlier_cull"] = {k: restored[k] for k in ("skipped", "orphaned", "note")}
        return result

    async def restore(self) -> dict:
        record = self.active()
        if not record:
            return {"restored": [], "missing": []}
        out, _ = await self._put_back(record)
        return out

    async def lift_for_save(self) -> tuple[dict, dict | None]:
        record = self.active()
        if not record:
            return {"restored": [], "missing": []}, None
        out, matched = await self._put_back(record)
        if not matched:
            return out, None
        return out, dict(record, nodes=matched)

    async def reapply(self, record: dict) -> None:
        res = await self.call("render_cull", {"action": "set", "ids": record["nodes"], "visible": False})
        kept = {str(i) for i in res.get("matched_ids", [])}
        self._write(dict(record, nodes=[e for e in record["nodes"] if str(e.get("id")) in kept]))

    @asynccontextmanager
    async def lifted(self) -> AsyncIterator[str | dict | None]:
        if not self.active():
            yield None
            return
        lifted, record = await self.lift_for_save()
        if record is None:
            yield {k: lifted[k] for k in ("skipped", "orphaned", "note") if k in lifted}
            return
        try:
            yield (f"{len(record['nodes'])} nodes hidden from the render by render_cull were saved visible, and are "
                   "hidden again now.")
        finally:
            await self.reapply(record)

    @asynccontextmanager
    async def during(self, enabled: bool, args: dict) -> AsyncIterator[dict | None]:
        if not enabled:
            yield None
            return
        result = await self.hide(args)
        try:
            yield result
        finally:
            await self.restore()


def summary(result: dict | None) -> dict | None:
    """The short form of a cull put into a render's result."""
    if not result:
        return None
    out = {"hidden": result.get("hidden", []), "savings": result.get("savings")}
    if result.get("kept"):
        out["kept"] = result["kept"]
    if result.get("warnings"):
        out["warnings"] = result["warnings"]
    return out


def cull_args(camera: str | None, frames: list[int] | None, keep: list[str] | None) -> dict:
    return {k: v for k, v in {"camera": camera, "frames": frames, "keep": keep}.items() if v is not None}


def register(mcp: FastMCP, call: Call, job_store: JobStore | None = None) -> Culler:
    culler = Culler(call)
    store = job_store or JobStore()

    @mcp.tool(annotations=CHANGES_SCENE)
    async def render_cull(
        action: Annotated[Literal["check", "hide", "restore"],
                          Field(description="check: only report; hide: take out of the render what the camera "
                                            "does not see; restore: put back what an earlier hide took out.")
                          ] = "check",
        camera: Annotated[str | None, Field(description="Camera label; default the viewport camera.")] = None,
        start_frame: Annotated[int | None, Field(ge=0, description="With end_frame: an animation range; what "
                                                                   "is seen at any sampled frame is kept.")] = None,
        end_frame: Annotated[int | None, Field(ge=0)] = None,
        samples: Annotated[int, Field(ge=1, le=60, description="Frames of the range to test (spread evenly, "
                                                               "ends included).")] = MAX_SAMPLED_FRAMES,
        occlusion: Annotated[Literal["worn", "none"],
                             Field(description="worn: also drop clothing hidden under other clothing of the "
                                               "same figure (underwear under a long skirt). none: only what "
                                               "is out of the picture.")] = "worn",
        keep: Annotated[list[str] | None, Field(description="Labels never to drop (a figure keeps what it "
                                                            "wears).")] = None,
        shadow_margin: Annotated[float, Field(ge=0, description="cm: keep out-of-picture things this close to "
                                                                "the picture (contact shadows, bounce "
                                                                "light).")] = 30,
        frame_margin: Annotated[float, Field(ge=0, le=1, description="Share of the picture added on each side "
                                                                     "before testing.")] = 0.05,
        resolution: Annotated[int, Field(ge=32, le=2000, description="Width of the depth buffer for the "
                                                                     "covered-clothing test.")] = 400,
        depth_margin: Annotated[float, Field(ge=0, description="cm a worn item must sit behind other "
                                                               "clothing to count as covered.")] = 0.3,
        ignore_reflections: Annotated[bool, Field(description="Drop out-of-picture things even with a "
                                                              "mirror in view.")] = False,
        detail: Annotated[bool, Field(description="List every node with its status.")] = False,
    ) -> dict:
        """Finds what a camera cannot see and leaves it out of the render, so Iray loads less geometry
        and fewer textures (faster, and less memory on CPU or a small GPU). Out of the picture, behind
        the camera, or worn under other clothing: those nodes get "Visible in Render" off. The
        viewport and the saved file do not change, and restore puts everything back. Keeps things
        that still matter off screen: walls and ceilings that hold light in, things between a light
        and the subject, things close to it, lamps that glow, and everything when a mirror is in
        view. render, render_shots and render_animation do this per shot with cull=true."""
        if action != "check":
            store.ensure_idle(f"render_cull {action}")
        if action == "restore":
            return await culler.restore()
        frames: list[int] | None = None
        if start_frame is not None or end_frame is not None:
            tl = await call("anim_timeline", {"list_animated": False})
            a = int(tl["start_frame"]) if start_frame is None else start_frame
            b = int(tl["end_frame"]) if end_frame is None else end_frame
            frames = sample_frames(a, b, samples)
        args: dict[str, Any] = {
            "occlusion": occlusion, "shadow_margin": shadow_margin, "frame_margin": frame_margin,
            "resolution": resolution, "depth_margin": depth_margin, "ignore_reflections": ignore_reflections,
            "detail": detail,
        }
        args.update(cull_args(camera, frames, keep))
        if action == "check":
            result = await culler.check(args)
            record = culler.active()
            if record:
                result["active_cull"] = {"camera": record.get("camera"), "hidden": len(record["nodes"]),
                                         "note": "An earlier hide is still in effect; restore puts it back."}
            return result
        return await culler.hide(args)

    return culler
