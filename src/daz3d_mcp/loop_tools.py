from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Annotated, Literal, TypeAlias

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from daz3d_mcp import checkpoint_tools, jobs
from daz3d_mcp.anim_tools import BONES_PER_CALL, chunk_tracks

CHANGES_SCENE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

Call = Callable[..., Awaitable[dict[str, object]]]
Row: TypeAlias = list[float | None]
Group = Literal["node", "bones", "morphs"]

AXES = "xyz"
HIP_BONES = ("hip",)
TRAVEL_AXES = (0, 2)
MAX_LOOP_FRAMES = 1800
SAMPLE_MAX_KEYS = 10_000_000
SHOWN_GAPS = 8

UNITS: dict[str, str] = {"rotation": "deg", "position": "cm", "scale": "x", "value": ""}
TOLERANCE: dict[str, float] = {"rotation": 0.05, "position": 0.02, "scale": 0.0005, "value": 0.0005}
VISIBLE: dict[str, float] = {"rotation": 0.5, "position": 0.2, "scale": 0.005, "value": 0.01}


@dataclass(frozen=True)
class ItemKey:
    group: Group
    item: str
    kind: str


@dataclass(frozen=True)
class Gap:
    node: str
    key: ItemKey
    channel: str
    kind: str
    gap: float
    slope: float

    @property
    def size(self) -> float:
        return max(abs(self.gap), abs(self.slope)) / VISIBLE[self.kind]

    @property
    def visible(self) -> bool:
        return abs(self.gap) > VISIBLE[self.kind]

    def as_dict(self) -> dict[str, object]:
        out: dict[str, object] = {"node": self.node, "channel": self.channel, "gap": round(self.gap, 4)}
        if self.slope:
            out["speed_gap"] = round(self.slope, 4)
        unit = UNITS[self.kind]
        if unit:
            out["unit"] = unit
        return out


Samples: TypeAlias = dict[ItemKey, dict[int, Row]]


def wrap_degrees(value: float) -> float:
    return (value + 180.0) % 360.0 - 180.0


def difference(kind: str, a: float, b: float) -> float:
    d = a - b
    return wrap_degrees(d) if kind == "rotation" else d


def offsets(gap: float, slope: float, blend: int) -> list[float]:
    if blend < 2:
        return [0.0, gap][-blend - 1:]
    u = float(blend)
    v = u - 1.0
    scale = u * u * v * v
    p = (gap * (u ** 3 - v ** 3) - slope * u ** 3) / scale
    q = (slope * u * u - gap * (u * u - v * v)) / scale
    return [p * i * i + q * i ** 3 for i in range(blend + 1)]


def channel_name(key: ItemKey, axis: int, width: int) -> str:
    if key.group == "morphs":
        return f"morph.{key.item}"
    base = f"node.{key.kind}" if key.group == "node" else f"{key.item}.{key.kind}"
    return base if width == 1 else f"{base}.{AXES[axis]}"


def names_of(key: ItemKey) -> set[str]:
    if key.group == "morphs":
        return {key.item.lower(), f"morph.{key.item}".lower()}
    if key.group == "node":
        return {"node", f"node.{key.kind}"}
    return {key.item.lower(), f"{key.item}.{key.kind}".lower()}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _rows(value: object) -> dict[int, Row]:
    out: dict[int, Row] = {}
    if not isinstance(value, list):
        return out
    for row in value:
        if not isinstance(row, list) or not row:
            continue
        frame = _number(row[0])
        if frame is None:
            continue
        out[round(frame)] = [_number(v) for v in row[1:]]
    return out


def parse_tracks(tracks: object) -> Samples:
    out: Samples = {}
    if not isinstance(tracks, dict):
        return out
    node = tracks.get("node")
    if isinstance(node, dict):
        for kind, rows in node.items():
            out[ItemKey("node", "", str(kind))] = _rows(rows)
    bones = tracks.get("bones")
    if isinstance(bones, dict):
        for bone, kinds in bones.items():
            if isinstance(kinds, dict):
                for kind, rows in kinds.items():
                    out[ItemKey("bones", str(bone), str(kind))] = _rows(rows)
    morphs = tracks.get("morphs")
    if isinstance(morphs, dict):
        for label, rows in morphs.items():
            out[ItemKey("morphs", str(label), "value")] = _rows(rows)
    return out


def axis_values(rows: dict[int, Row], frames: Iterable[int], axis: int) -> list[float] | None:
    values: list[float] = []
    for f in frames:
        row = rows.get(f)
        if row is None or axis >= len(row):
            return None
        v = row[axis]
        if v is None:
            return None
        values.append(v)
    return values


def width_of(rows: dict[int, Row]) -> int:
    return max((len(r) for r in rows.values()), default=0)


def seam_gaps(node: str, samples: Samples, start: int, end: int, match_velocity: bool) -> list[Gap]:
    gaps: list[Gap] = []
    frames = [start, start + 1, end - 1, end] if match_velocity and end - start >= 2 else [start, end]
    for key, rows in samples.items():
        width = width_of(rows)
        for axis in range(width):
            values = axis_values(rows, frames, axis)
            if values is None:
                continue
            if len(values) == 4:
                a0, a1, b0, b1 = values
                slope = difference(key.kind, difference(key.kind, a1, a0), difference(key.kind, b1, b0))
            else:
                a0, b1 = values
                slope = 0.0
            gap = difference(key.kind, a0, b1)
            if abs(gap) > TOLERANCE.get(key.kind, 0.001) or abs(slope) > TOLERANCE.get(key.kind, 0.001):
                gaps.append(Gap(node, key, channel_name(key, axis, width),
                                key.kind if key.kind in UNITS else "value", gap, slope))
    return gaps


def close_axis(values: list[float], kind: str, blend: int, match_velocity: bool, remove_travel: bool) -> list[float]:
    length = len(values) - 1
    out = list(values)
    if remove_travel and length > 0:
        travel = values[-1] - values[0]
        out = [v - travel * i / length for i, v in enumerate(values)]
    gap = difference(kind, out[0], out[-1])
    slope = 0.0
    if match_velocity and length >= 2:
        slope = difference(kind, difference(kind, out[1], out[0]), difference(kind, out[-1], out[-2]))
    start = length - blend
    closed = list(out)
    for i, offset in enumerate(offsets(gap, slope, blend)):
        closed[start + i] = out[start + i] + offset
    return closed


def default_blend(length: int, fps: float) -> int:
    return max(1, min(length, max(2, min(round(fps), length // 3))))


def is_travel(key: ItemKey, axis: int) -> bool:
    if axis not in TRAVEL_AXES or key.kind != "position":
        return False
    return key.group == "node" or (key.group == "bones" and key.item.lower() in HIP_BONES)


@dataclass
class NodePlan:
    node: str
    checked: int
    gaps: list[Gap]
    tracks: dict[str, object]
    items: int


def plan_node(node: str, samples: Samples, start: int, end: int, blend: int, match_velocity: bool,
              in_place: bool, keep: set[str]) -> NodePlan:
    frames = list(range(start, end + 1))
    gaps = seam_gaps(node, samples, start, end, match_velocity)
    needs = {g.channel for g in gaps}
    tracks: dict[str, object] = {}
    bones: dict[str, dict[str, list[Row]]] = {}
    node_tracks: dict[str, list[Row]] = {}
    morphs: dict[str, list[Row]] = {}
    checked = 0
    items = 0
    for key, rows in samples.items():
        width = width_of(rows)
        checked += width
        if names_of(key) & keep:
            continue
        columns: list[list[float] | None] = []
        changed = False
        for axis in range(width):
            values = axis_values(rows, frames, axis)
            if values is None:
                columns.append(None)
                continue
            travel = in_place and is_travel(key, axis) and abs(values[-1] - values[0]) > TOLERANCE["position"]
            if travel or channel_name(key, axis, width) in needs:
                columns.append(close_axis(values, key.kind, blend, match_velocity, travel))
                changed = True
            else:
                columns.append(values)
        if not changed:
            continue
        items += 1
        baked: list[Row] = []
        for i, f in enumerate(frames):
            row: Row = [float(f)]
            row.extend(None if col is None else round(col[i], 5) for col in columns)
            baked.append(row)
        if key.group == "bones":
            bones.setdefault(key.item, {})[key.kind] = baked
        elif key.group == "node":
            node_tracks[key.kind] = baked
        else:
            morphs[key.item] = baked
    if bones:
        tracks["bones"] = bones
    if node_tracks:
        tracks["node"] = node_tracks
    if morphs:
        tracks["morphs"] = morphs
    shown = [g for g in gaps if not (names_of(g.key) & keep)]
    return NodePlan(node, checked, shown, tracks, items)


def worst(gaps: Iterable[Gap], limit: int = SHOWN_GAPS) -> list[dict[str, object]]:
    return [g.as_dict() for g in sorted(gaps, key=lambda g: g.size, reverse=True)[:limit]]


async def animated_nodes(call: Call) -> list[str]:
    tl = await call("anim_timeline", {"list_animated": True})
    found = tl.get("animated")
    labels: list[str] = []
    if isinstance(found, list):
        for entry in found:
            if isinstance(entry, dict) and isinstance(entry.get("label"), str):
                labels.append(entry["label"])
    return labels


async def sample(call: Call, node: str, frames: list[int]) -> Samples:
    res = await call("anim_keys_get", {"node": node, "at_frames": frames, "max_keys": SAMPLE_MAX_KEYS})
    if res.get("truncated"):
        raise ToolError(f"{node} has too many animated channels to read at once.")
    return parse_tracks(res.get("tracks"))


async def seam_report(call: Call, start: int, end: int, nodes: list[str] | None = None) -> list[Gap]:
    gaps: list[Gap] = []
    for node in nodes if nodes is not None else await animated_nodes(call):
        gaps.extend(seam_gaps(node, await sample(call, node, [start, end]), start, end, False))
    return gaps


def seam_message(gaps: list[Gap], start: int, end: int) -> str | None:
    visible = sorted((g for g in gaps if g.visible), key=lambda g: g.size, reverse=True)
    if not visible:
        return None
    top = visible[0]
    unit = UNITS[top.kind]
    return (f"Frame {end} is not the same pose as frame {start} ({len(visible)} channels differ; the most: "
            f"{top.node} {top.channel} by {abs(top.gap):.2f}{(' ' + unit) if unit else ''}), so the loop would jump. "
            f"Close it first with anim_loop_close(start_frame={start}, end_frame={end}), or render with "
            f"loop=\"none\" and end_frame={end - 1} to keep the jump.")


def register(mcp: FastMCP, call: Call, keeper: checkpoint_tools.Keeper, job_store: jobs.JobStore) -> None:

    async def timeline() -> tuple[float, int, int]:
        tl = await call("anim_timeline", {"list_animated": False})
        fps = _number(tl.get("fps")) or 30.0
        start = _number(tl.get("start_frame")) or 0.0
        end = _number(tl.get("end_frame")) or 0.0
        return fps, round(start), round(end)

    async def write(node: str, tracks: dict[str, object], start: int, end: int) -> int:
        total = 0
        for chunk in chunk_tracks(tracks, BONES_PER_CALL):
            res = await call("anim_keys_set", {"node": node, "tracks": chunk, "replace": [start, end],
                                               "extend_range": False})
            keys = _number(res.get("keys_set"))
            total += int(keys or 0)
            missing = res.get("not_found")
            if isinstance(missing, dict) and any(missing.values()):
                raise ToolError(f"Could not key every channel of {node}: {missing}.")
        return total

    @mcp.tool(annotations=CHANGES_SCENE, description=(
        "Makes an animation loop seamlessly, for a video that plays over and over (a Ren'Py loop): changes the "
        "last frames so the pose at end_frame is exactly the pose at start_frame and keeps moving at the same "
        "speed, so nothing jumps when the video starts again. The correction grows smoothly over the last "
        "blend_frames; frames before them stay as they were. Works on every animated node (figures, props, "
        "cameras, lights) or the ones given: bones, the hip, the node's own transform and dials (expressions). "
        "Channels that already match are left alone; the ones it fixes get a key on every frame of the range. "
        "in_place removes the steady travel of a walk or run (hip and node X/Z), so it walks on the spot. "
        "dry_run only reports the gaps. Then render frames start_frame to end_frame - 1 with "
        "render_animation(loop=\"cycle\"): end_frame repeats start_frame."))
    async def anim_loop_close(
        nodes: Annotated[list[str] | None, Field(description="Nodes to close; default every animated node.")] = None,
        start_frame: Annotated[int | None, Field(ge=0, description="First frame of the loop; default the start "
                                                                   "of the timeline range.")] = None,
        end_frame: Annotated[int | None, Field(ge=1, description="The frame that becomes the start pose again; "
                                                                 "default the end of the range.")] = None,
        blend_frames: Annotated[int | None, Field(ge=1, description="Frames before end_frame that share the "
                                                                    "correction; default one second, at most a "
                                                                    "third of the loop. More frames hide a big "
                                                                    "gap better.")] = None,
        match_velocity: Annotated[bool, Field(description="Also match the speed across the seam, not only the "
                                                          "pose.")] = True,
        in_place: Annotated[bool, Field(description="Remove the forward travel (hip and node X/Z) so a walk "
                                                    "cycle stays on the spot.")] = False,
        keep: Annotated[list[str] | None, Field(description="Leave these alone: a node, a bone, \"bone.position\" "
                                                            "or \"bone.rotation\", \"node.position\", or a dial "
                                                            "label.")] = None,
        dry_run: Annotated[bool, Field(description="Only report how far the end is from the start.")] = False,
    ) -> dict[str, object]:
        if not dry_run:
            job_store.ensure_idle("anim_loop_close")
        skip = {k.lower() for k in keep or []}
        targets = nodes if nodes else await animated_nodes(call)
        targets = [n for n in targets if n.lower() not in skip]
        if not targets:
            raise ToolError("Nothing is animated in the scene: key an animation first (anim_keys_set, "
                            "anim_preset_apply or anim_import).")
        fps, tl_start, tl_end = await timeline()
        start = tl_start if start_frame is None else start_frame
        end = tl_end if end_frame is None else end_frame
        length = end - start
        if length < 1:
            raise ToolError(f"The loop needs end_frame after start_frame (got {start} to {end}); set the range "
                            "with anim_timeline or pass both.")
        if length > MAX_LOOP_FRAMES:
            raise ToolError(f"{length} frames is too long for a loop (at most {MAX_LOOP_FRAMES}).")
        blend = min(blend_frames or default_blend(length, fps), length)
        frames = list(range(start, end + 1))
        kept = None if dry_run else await keeper.before_risky("anim_loop_close")
        report: list[dict[str, object]] = []
        before: list[Gap] = []
        after: list[Gap] = []
        written = 0
        rewritten = 0
        for node in targets:
            samples = await sample(call, node, frames)
            plan = plan_node(node, samples, start, end, blend, match_velocity, in_place, skip)
            before.extend(plan.gaps)
            entry: dict[str, object] = {"node": node, "channels": plan.checked, "gaps": len(plan.gaps),
                                        "items_rewritten": plan.items}
            if plan.tracks and not dry_run:
                keys = await write(node, plan.tracks, start, end)
                entry["keys_set"] = keys
                written += keys
                rewritten += plan.items
                check = await sample(call, node, [start, start + 1, end - 1, end] if length >= 2 else [start, end])
                after.extend(g for g in seam_gaps(node, check, start, end, match_velocity)
                             if not (names_of(g.key) & skip))
            report.append(entry)
        result: dict[str, object] = {
            "range": [start, end],
            "loop_frames": length,
            "loop_seconds": round(length / fps, 3),
            "blend_frames": blend,
            "match_velocity": match_velocity,
            "in_place": in_place,
            "dry_run": dry_run,
            "nodes": report,
            "gaps_before": len(before),
            "worst_before": worst(before),
        }
        if dry_run:
            message = seam_message(before, start, end)
            result["closed"] = message is None
            if message:
                result["note"] = message
        else:
            result["keys_set"] = written
            result["items_rewritten"] = rewritten
            result["worst_after"] = worst(after)
            result["closed"] = not any(g.visible for g in after)
            result["next"] = (f"render_animation(loop=\"cycle\", start_frame={start}, end_frame={end}) renders "
                              f"frames {start} to {end - 1}; frame {end} is the same pose as frame {start}.")
            if kept:
                result["checkpoint"] = kept
        return result
