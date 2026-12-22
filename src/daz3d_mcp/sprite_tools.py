from __future__ import annotations

import json
import math
import re
import struct
import time
import zlib
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, TypeAlias

from mcp.server.fastmcp import Context, FastMCP, Image
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from daz3d_mcp import checkpoint_tools, jobs, render_outputs
from daz3d_mcp.client import DazClient
from daz3d_mcp.face_specs import Expression, FaceSpec
from daz3d_mcp.paths import config_dir

CHANGES_SCENE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

Call = Callable[..., Awaitable[dict[str, object]]]
Vec: TypeAlias = tuple[float, float, float]
Vec3 = Annotated[list[float], Field(min_length=3, max_length=3)]
Name = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_]+$")]
Framing = Literal["full_body", "knees_up", "thighs_up", "waist_up", "chest_up", "camera"]

MAX_SPRITES = 500
MAX_OUTFITS = 20
MAX_POSES = 30
MAX_EXPRESSIONS = 40
DEFAULT_HEIGHT = 1080
MAX_SIZE = 16384
FRAME_HALF_MM = 18.0
NEAR_CM = 1.0
PREVIEW_MAX_BYTES = 8 * 1024 * 1024
MANIFEST = "sprites.json"
SHOWN_EXAMPLES = 6
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}

CUT_BONES: dict[str, tuple[str, ...]] = {
    "knees_up": ("knee",),
    "thighs_up": ("thigh", "knee"),
    "waist_up": ("waist",),
    "chest_up": ("chest",),
}


class SpriteOutfit(BaseModel):
    name: Annotated[Name, Field(description="Ren'Py attribute for this outfit, e.g. casual.")]
    wear: Annotated[list[str], Field(max_length=60, description="Clothing, hair and props already in the scene "
                                                                "that this outfit shows (labels, refs or paths). "
                                                                "Items listed in other outfits are hidden; items "
                                                                "in no outfit stay as they are. [] hides every "
                                                                "outfit item.")]


class SpritePose(BaseModel):
    name: Annotated[Name, Field(description="Ren'Py attribute for this pose, e.g. arms_crossed.")]
    preset: Annotated[str | None, Field(description="Pose preset (.duf) from content_search, absolute or "
                                                    "relative to a library.")] = None
    bones: Annotated[dict[str, Vec3] | None, Field(description="{bone: [x, y, z] degrees} set after the preset, "
                                                               "as in pose_bones.")] = None
    reset: Annotated[bool, Field(description="Start from the zero pose instead of the pose the figure had "
                                             "when the call began.")] = False


class SpriteFace(FaceSpec):
    name: Annotated[Name, Field(description="Ren'Py attribute for this expression, e.g. happy.")]


class SpriteFilter(BaseModel):
    outfit: str | None = None
    pose: str | None = None
    expression: str | None = None


@dataclass(frozen=True)
class Sprite:
    outfit: SpriteOutfit | None
    pose: SpritePose | None
    face: SpriteFace | None
    image: str

    @property
    def file(self) -> str:
        return self.image + ".png"

    def describe(self) -> dict[str, object]:
        return {"file": self.file, "image": self.image,
                "outfit": self.outfit.name if self.outfit else None,
                "pose": self.pose.name if self.pose else None,
                "expression": self.face.name if self.face else None}


@dataclass(frozen=True)
class Measure:
    low: Vec
    high: Vec
    landmarks: dict[str, float]
    forward: Vec


@dataclass(frozen=True)
class View:
    position: Vec
    right: Vec
    up: Vec
    forward: Vec
    tan_x: float
    tan_y: float


@dataclass(frozen=True)
class CameraPlan:
    position: Vec
    rotation: Vec
    width: int
    height: int
    top: float
    bottom: float
    view: View


def renpy_tag(label: str) -> str:
    tag = re.sub(r"[^a-z0-9_]+", "_", label.lower()).strip("_")
    return tag or "sprite"


def faces_of(expressions: Iterable[Expression | SpriteFace] | None) -> list[SpriteFace] | None:
    if expressions is None:
        return None
    return [e if isinstance(e, SpriteFace) else SpriteFace(name=e, expression=e) for e in expressions]


def check_names(tag: str, outfits: list[SpriteOutfit] | None, poses: list[SpritePose] | None,
                faces: list[SpriteFace] | None) -> None:
    seen: dict[str, str] = {tag.lower(): "the image tag"}
    for kind, names in (("outfit", [o.name for o in outfits or []]), ("pose", [p.name for p in poses or []]),
                        ("expression", [f.name for f in faces or []])):
        for name in names:
            key = name.lower()
            if key in seen:
                raise ToolError(f"The {kind} name {name!r} is already used by {seen[key]}. Ren'Py tells sprites "
                                "apart by these names, so each outfit, pose and expression needs its own.")
            seen[key] = f"the {kind} {name!r}"
    for pose in poses or []:
        if not pose.preset and not pose.bones and not pose.reset and len(poses or []) > 1:
            raise ToolError(f"Pose {pose.name!r} has no preset, bones or reset, so it is the same as the "
                            "starting pose: give it one of them, or leave it out.")


def _matches(sprite: Sprite, rule: SpriteFilter) -> bool:
    return ((rule.outfit is None or (sprite.outfit is not None and sprite.outfit.name.lower() == rule.outfit.lower()))
            and (rule.pose is None or (sprite.pose is not None and sprite.pose.name.lower() == rule.pose.lower()))
            and (rule.expression is None
                 or (sprite.face is not None and sprite.face.name.lower() == rule.expression.lower())))


def sprite_plan(tag: str, outfits: list[SpriteOutfit] | None, poses: list[SpritePose] | None,
                faces: list[SpriteFace] | None, only: list[SpriteFilter] | None = None) -> list[Sprite]:
    check_names(tag, outfits, poses, faces)
    known = {"outfit": {o.name.lower() for o in outfits or []}, "pose": {p.name.lower() for p in poses or []},
             "expression": {f.name.lower() for f in faces or []}}
    for rule in only or []:
        for kind, value in (("outfit", rule.outfit), ("pose", rule.pose), ("expression", rule.expression)):
            if value is not None and value.lower() not in known[kind]:
                names = ", ".join(sorted(known[kind])) or "none given"
                raise ToolError(f"only names the {kind} {value!r}, which is not one of them ({names}).")
    sprites: list[Sprite] = []
    for outfit in outfits or [None]:
        for pose in poses or [None]:
            for face in faces or [None]:
                parts = [tag] + [x.name for x in (outfit, pose, face) if x is not None]
                sprite = Sprite(outfit, pose, face, " ".join(parts).lower())
                if only and not any(_matches(sprite, rule) for rule in only):
                    continue
                sprites.append(sprite)
    if not sprites:
        raise ToolError("only leaves no sprite to render.")
    if len(sprites) > MAX_SPRITES:
        raise ToolError(f"{len(sprites)} sprites is too many for one call (at most {MAX_SPRITES}); render the "
                        "outfits or poses in several calls, or narrow it with only.")
    return sprites


def _number(value: object, default: float | None = None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _vec(value: object) -> Vec:
    if isinstance(value, list) and len(value) == 3:
        x, y, z = (_number(v) for v in value)
        if x is not None and y is not None and z is not None:
            return (x, y, z)
    raise ToolError(f"Daz Studio returned {value!r} where a point was expected.")


def _dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def measure_of(result: dict[str, object]) -> Measure:
    box = _dict(result.get("box"))
    marks = {k: v for k, v in ((k, _number(v)) for k, v in _dict(result.get("landmarks")).items()) if v is not None}
    return Measure(_vec(box.get("min")), _vec(box.get("max")), marks, _vec(result.get("forward")))


def _corners(low: Vec, high: Vec) -> list[Vec]:
    return [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cut_height(measure: Measure, framing: Framing) -> float:
    names = CUT_BONES[framing]
    values = [measure.landmarks.get(n) for n in names]
    found = [v for v in values if v is not None]
    if len(found) != len(names):
        missing = [n for n, v in zip(names, values) if v is None]
        raise ToolError(f"framing={framing!r} needs the {', '.join(missing)} bones, which this figure does not "
                        "have; use full_body, or frame a camera yourself and pass framing=\"camera\".")
    return sum(found) / len(found)


def even_width(height: int, aspect: float) -> int:
    return max(16, min(MAX_SIZE, 2 * math.ceil(height * aspect / 2)))


def plan_camera(measures: list[Measure], framing: Framing, focal_length: float, margin: float, height: int,
                width: int | None, angle: float) -> CameraPlan:
    if not measures:
        raise ToolError("Nothing was measured to frame.")
    forward = measures[0].forward
    yaw = math.atan2(forward[0], forward[2]) + math.radians(angle)
    toward: Vec = (math.sin(yaw), 0.0, math.cos(yaw))
    right: Vec = (math.cos(yaw), 0.0, -math.sin(yaw))
    up: Vec = (0.0, 1.0, 0.0)
    points = [p for m in measures for p in _corners(m.low, m.high)]
    across = [_dot(p, right) for p in points]
    depth = max(_dot(p, toward) for p in points)
    top = max(p[1] for p in points)
    if framing == "full_body":
        bottom = min(p[1] for p in points)
    else:
        bottom = min(cut_height(m, framing) for m in measures)
    if top - bottom < 1:
        raise ToolError(f"The {framing} framing leaves less than 1 cm of the figure to show.")
    pad = margin * (top - bottom)
    frame_top = top + pad
    frame_bottom = bottom - pad if framing == "full_body" else bottom
    frame_height = frame_top - frame_bottom
    frame_width = max(across) - min(across) + 2 * pad
    out_width = width or even_width(height, frame_width / frame_height)
    aspect = out_width / height
    tan_y = FRAME_HALF_MM / focal_length
    distance = max(frame_height / 2 / tan_y, frame_width / 2 / (tan_y * aspect))
    center_y = (frame_top + frame_bottom) / 2
    center_x = (max(across) + min(across)) / 2
    along = depth + distance
    position: Vec = (right[0] * center_x + toward[0] * along, center_y, right[2] * center_x + toward[2] * along)
    view = View(position, right, up, (-toward[0], 0.0, -toward[2]), tan_y * aspect, tan_y)
    return CameraPlan(position, (0.0, math.degrees(yaw), 0.0), out_width, height, round(top, 2),
                      round(frame_bottom, 2), view)


def view_of_camera(info: dict[str, object], width: int | None, height: int | None) -> View:
    focal = _number(info.get("focal_length"), 65.0) or 65.0
    w = width or _number(info.get("width"))
    h = height or _number(info.get("height"))
    aspect = w / h if w and h else 16 / 9
    tan_y = FRAME_HALF_MM / focal
    return View(_vec(info.get("position")), _vec(info.get("right")), _vec(info.get("up")), _vec(info.get("forward")),
                tan_y * aspect, tan_y)


def in_picture(view: View, low: Vec, high: Vec) -> bool:
    xs: list[float] = []
    ys: list[float] = []
    behind = False
    for corner in _corners(low, high):
        rel: Vec = (corner[0] - view.position[0], corner[1] - view.position[1], corner[2] - view.position[2])
        z = _dot(rel, view.forward)
        if z <= NEAR_CM:
            behind = True
            continue
        xs.append(_dot(rel, view.right) / z)
        ys.append(_dot(rel, view.up) / z)
    if not xs:
        return False
    if behind:
        return True
    return min(xs) <= view.tan_x and max(xs) >= -view.tan_x and min(ys) <= view.tan_y and max(ys) >= -view.tan_y


def _unfilter_first_row(kind: int, row: bytes, step: int) -> bytes:
    if kind in (0, 2):
        return row
    out = bytearray(row)
    for i in range(step, len(out)):
        if kind in (1, 4):
            out[i] = (out[i] + out[i - step]) & 0xFF
        elif kind == 3:
            out[i] = (out[i] + out[i - step] // 2) & 0xFF
    return bytes(out)


def opaque_top_row(path: Path) -> bool | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not data.startswith(PNG_SIGNATURE):
        return None
    pos = len(PNG_SIGNATURE)
    header: tuple[int, int, int, int, int] | None = None
    inflate = zlib.decompressobj()
    raw = b""
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR" and len(body) >= 13:
            width, _, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", body[:13])
            header = (width, depth, color, interlace, PNG_CHANNELS.get(color, 0))
        elif kind == b"tRNS":
            return None
        elif kind == b"IDAT" and header is not None:
            width, depth, color, interlace, channels = header
            if interlace or not channels or depth not in (8, 16):
                return None
            if color in (0, 2):
                return True
            step = channels * depth // 8
            try:
                raw += inflate.decompress(body)
            except zlib.error:
                return None
            if len(raw) < 1 + width * step:
                continue
            row = _unfilter_first_row(raw[0], raw[1:1 + width * step], step)
            alpha_at = step - (2 if depth == 16 else 1)
            return all(row[i + alpha_at] == 0xFF for i in range(0, len(row), step))
        elif kind == b"IEND":
            break
    return None


def _round_vec(v: Vec) -> list[float]:
    return [round(v[0], 3), round(v[1], 3), round(v[2], 3)]


def register(mcp: FastMCP, call: Call, get_client: Callable[[], DazClient],
             resolve_pose: Callable[[str], Awaitable[str]], keeper: checkpoint_tools.Keeper,
             job_store: jobs.JobStore) -> None:

    @mcp.tool(annotations=CHANGES_SCENE, structured_output=False, description=(
        "Renders a character's sprites for a visual novel in one batch: every outfit x pose x expression as a PNG "
        "with a transparent background, all from one camera framed on every pose, so the sprites share size and "
        "place and never jump when swapped. Files are named \"<tag> <outfit> <pose> <expression>.png\" (only the "
        "parts given), which Ren'Py reads as an image tag and attributes. Outfits switch items already in the "
        "scene on and off; poses come from presets or bone rotations; expressions from face_expression. Other "
        "things in the picture are left out of the render. The figure's pose, face and outfit and the background "
        "are put back afterwards. Runs as a job and resumes with the same call. It takes about sprites x "
        "max_time: render one first with only, and ask the user before a long batch."))
    async def render_sprites(
        ctx: Context,
        figure: Annotated[str, Field(description="The character: figure label, ref or path.")],
        expressions: Annotated[list[Expression | SpriteFace] | None,
                               Field(max_length=MAX_EXPRESSIONS,
                                     description="Named expressions or {name, expression, strength, values}. "
                                                 "Omit to keep the face.")] = None,
        poses: Annotated[list[SpritePose] | None,
                         Field(max_length=MAX_POSES, description="Omit to keep the current pose.")] = None,
        outfits: Annotated[list[SpriteOutfit] | None,
                           Field(max_length=MAX_OUTFITS, description="Load every outfit's clothing first "
                                                                     "(content_load). Omit to keep what is "
                                                                     "shown.")] = None,
        only: Annotated[list[SpriteFilter] | None,
                        Field(max_length=200, description="Render only combinations matching one of these (a "
                                                          "missing key matches all); framing still covers every "
                                                          "pose.")] = None,
        tag: Annotated[str | None, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$", max_length=32,
                                         description="Ren'Py image tag, the first word of every file name; "
                                                     "default the figure label in lower case.")] = None,
        framing: Annotated[Framing, Field(description="Where the picture cuts the body; camera keeps the camera "
                                                      "as it is (reuse an earlier Sprite Camera so new sprites "
                                                      "match old ones).")] = "full_body",
        camera: Annotated[str, Field(description="Camera to use; created if missing.")] = "Sprite Camera",
        camera_angle: Annotated[float, Field(ge=-180, le=180, description="Degrees around the figure from the "
                                                                          "front; positive is its left.")] = 0,
        focal_length: Annotated[float, Field(ge=20, le=400, description="mm.")] = 85,
        margin: Annotated[float, Field(ge=0, le=0.5, description="Room around the figure, as a share of the "
                                                                 "framed height.")] = 0.04,
        height: Annotated[int | None, Field(ge=16, le=MAX_SIZE, description=f"Pixels; default {DEFAULT_HEIGHT} "
                                                                            "(framing=\"camera\": the render "
                                                                            "size).")] = None,
        width: Annotated[int | None, Field(ge=16, le=MAX_SIZE, description="Default: as wide as the framing "
                                                                           "needs.")] = None,
        background: Annotated[Literal["transparent", "scene"],
                              Field(description="transparent turns off Draw Dome, Draw Ground and the backdrop "
                                                "for the batch; the dome still lights.")] = "transparent",
        isolate: Annotated[bool, Field(description="Leave other figures and props the camera sees out of the "
                                                   "render.")] = True,
        eyes_to_camera: Annotated[bool, Field(description="Aim the eyes into the lens.")] = False,
        keep_position: Annotated[bool, Field(description="Keep the figure on its spot when a pose preset would "
                                                         "move or turn it.")] = True,
        max_samples: Annotated[int | None, Field(ge=1, description="Per sprite.")] = None,
        max_time: Annotated[float | None, Field(ge=1, description="Seconds per sprite. Set it: the total is "
                                                                  "about sprites x max_time.")] = None,
        quality: Annotated[float | None, Field(gt=0)] = None,
        out_dir: Annotated[str | None, Field(description="Absolute folder, e.g. game/images/<tag>; default a new "
                                                         "folder in ~/.daz3d-mcp/renders/.")] = None,
        resume: Annotated[bool, Field(description="Keep sprites already rendered in out_dir with the same saved "
                                                  "scene, framing and settings.")] = True,
        previews: Annotated[int, Field(ge=0, le=12, description="Sprites to return as images.")] = 4,
        preview_size: Annotated[int, Field(ge=64, le=2048)] = 384,
    ) -> list[object]:
        settings = get_client().settings
        faces = faces_of(expressions)
        check_names(tag or "", outfits, poses, faces)
        job_store.ensure_idle("render_sprites")
        if framing == "camera" and width and not height:
            raise ToolError("With framing=\"camera\", give height together with width, or neither.")
        presets = {p.name: await resolve_pose(p.preset) for p in poses or [] if p.preset}
        wardrobe: list[str] = []
        for outfit in outfits or []:
            for item in outfit.wear:
                if item not in wardrobe:
                    wardrobe.append(item)
        begun = await call("sprite_state", {"action": "begin", "figure": figure, "wardrobe": wardrobe})
        fig = _str(begun.get("ref")) or figure
        label = _str(begun.get("figure")) or figure
        image_tag = tag or renpy_tag(label)
        plan = sprite_plan(image_tag, outfits, poses, faces, only)
        snapshot = begun.get("snapshot")
        items = [_dict(w) for w in _list(begun.get("wardrobe"))]
        item_id = {_str(w.get("given")): _str(w.get("id")) for w in items}
        warnings: list[str] = []
        animated = [str(b) for b in _list(begun.get("animated_bones"))]
        if animated:
            warnings.append(f"{label} is animated ({', '.join(animated)}...): each sprite poses it at the current "
                            "frame, which adds or changes keys there. Use a still scene for sprites.")

        if out_dir:
            p = Path(out_dir).expanduser()
            if not p.is_absolute():
                raise ToolError(f"Use an absolute path (got {out_dir!r}).")
            folder = p
        else:
            base = Path(settings.render_dir).expanduser() if settings.render_dir else config_dir() / "renders"
            folder = base / f"sprites-{image_tag}-{time.strftime('%Y%m%d-%H%M%S')}"
        files = [folder / s.file for s in plan]
        if not resume:
            taken = [f.name for f in files if f.exists()]
            if taken:
                raise ToolError(f"{len(taken)} sprites already exist in {folder} ({taken[0]}...). Pass resume=true "
                                "to keep them, or another out_dir.")
        folder.mkdir(parents=True, exist_ok=True)
        kept = await keeper.before_risky("render_sprites")

        async def apply_pose(pose: SpritePose | None) -> None:
            if pose is None:
                return
            await call("sprite_state", {"action": "pose", "figure": fig, "snapshot": snapshot, "zero": pose.reset})
            if pose.preset:
                await call("content_load", {"path": presets[pose.name], "kind": "pose", "target": fig})
                if keep_position:
                    await call("sprite_state", {"action": "place", "figure": fig, "snapshot": snapshot})
            if pose.bones:
                res = await call("pose_bones", {"figure": fig, "bones": pose.bones, "relative": False,
                                                "ignore_limits": False})
                missing = [str(b) for b in _list(res.get("not_found"))]
                if missing:
                    raise ToolError(f"Pose {pose.name}: {label} has no bones {', '.join(missing)}. figure_info with "
                                    "all_bones=true lists them.")
                held = [_dict(c) for c in _list(res.get("clamped"))]
                if held:
                    note = (f"pose {pose.name}: Daz held {', '.join(sorted({_str(c.get('bone')) for c in held}))} "
                            "at joint limits.")
                    if note not in warnings:
                        warnings.append(note)

        restore: dict[str, object] = {"action": "end", "figure": fig, "snapshot": snapshot,
                                      "wardrobe": [{"id": w.get("id"), "visible": w.get("visible")} for w in items]}
        result: dict[str, object] = {}
        content: list[object] = []
        failed = True
        with job_store.running("render_sprites", folder, len(plan),
                               {"out_dir": folder.as_posix(), "figure": label}) as job:
            try:
                include = [i for i in item_id.values() if i]
                measures: list[Measure] = []
                found: dict[str, object] = {}
                for pose in (poses or [None]) if framing != "camera" else [None]:
                    await apply_pose(pose)
                    args: dict[str, object] = {"action": "measure", "figure": fig, "include": include}
                    if framing == "camera":
                        args["camera"] = camera
                    found = await call("sprite_state", args)
                    measures.append(measure_of(found))
                size: dict[str, int] = {}
                if framing == "camera":
                    info = _dict(found.get("camera"))
                    if height:
                        current_w = _number(info.get("width"))
                        current_h = _number(info.get("height"))
                        aspect = current_w / current_h if current_w and current_h else 16 / 9
                        size = {"width": width or even_width(height, aspect), "height": height}
                    view = view_of_camera(info, size.get("width"), size.get("height"))
                    cam_info = info
                    framed: dict[str, object] = {"mode": "camera"}
                else:
                    cam_plan = plan_camera(measures, framing, focal_length, margin, height or DEFAULT_HEIGHT, width,
                                           camera_angle)
                    size = {"width": cam_plan.width, "height": cam_plan.height}
                    cam_info = await call("sprite_state", {"action": "camera", "label": camera,
                                                           "position": list(cam_plan.position),
                                                           "rotation": list(cam_plan.rotation),
                                                           "focal_length": focal_length})
                    view = cam_plan.view
                    framed = {"mode": framing, "top_cm": cam_plan.top, "bottom_cm": cam_plan.bottom,
                              "poses_measured": len(measures)}
                cam_ref = _str(cam_info.get("ref")) or camera
                isolated: list[dict[str, str]] = []
                if isolate:
                    for other in (_dict(o) for o in _list(found.get("others"))):
                        if in_picture(view, _vec(other.get("min")), _vec(other.get("max"))):
                            isolated.append({"id": _str(other.get("id")), "label": _str(other.get("label"))})
                    if isolated:
                        restore["isolated"] = [o["id"] for o in isolated]
                        await call("sprite_state", {"action": "isolate", "ids": restore["isolated"]})
                if background == "transparent":
                    bg = await call("sprite_state", {"action": "transparent"})
                    restore["background"] = bg.get("before")
                    if bg.get("created_environment"):
                        restore["created_environment"] = bg["created_environment"]
                    if bg.get("warning"):
                        warnings.append(_str(bg.get("warning")))
                used = await call("render_settings", {k: v for k, v in {
                    "width": size.get("width"), "height": size.get("height"), "max_samples": max_samples,
                    "max_time": max_time, "quality": quality, "ensure_tonemapper": True}.items() if v is not None})
                scene = _dict((await call("scene_info", {"max_nodes": 1, "include_hidden": False})).get("scene"))
                shared = {
                    "tool": "render_sprites",
                    "scene": render_outputs.scene_revision(_str(scene.get("filename")) or None),
                    "camera": {"position": _round_vec(_vec(cam_info.get("position"))),
                               "forward": _round_vec(view.forward),
                               "focal_length": round(_number(cam_info.get("focal_length"), 0.0) or 0.0, 3)},
                    "settings": render_outputs.settings_key(used),
                    "background": background,
                    "isolated": sorted(o["id"] for o in isolated),
                    "eyes_to_camera": eyes_to_camera,
                    "keep_position": keep_position,
                }
                specs = [render_outputs.fingerprint({
                    **shared,
                    "outfit": s.outfit.model_dump() if s.outfit else None,
                    "pose": dict(s.pose.model_dump(), preset=presets.get(s.pose.name)) if s.pose else None,
                    "face": s.face.model_dump(exclude={"name"}) if s.face else None,
                }) for s in plan]
                outputs = render_outputs.RenderManifest(folder)
                states = [outputs.status(f, spec=spec) for f, spec in zip(files, specs, strict=True)]
                todo = [i for i, state in enumerate(states) if state != render_outputs.DONE]
                job.update(done=len(plan) - len(todo), to_render=len(todo))
                captures = config_dir() / "captures"
                captures.mkdir(parents=True, exist_ok=True)
                show = set(todo[:previews])
                shown: dict[int, Path] = {}
                started = time.time()
                rendered = 0
                stopped = False
                opaque: list[str] = []
                outfit_now: SpriteOutfit | None = None
                pose_now: SpritePose | None = None
                posed = False
                for i in todo:
                    sprite = plan[i]
                    if job.stop_requested():
                        stopped = True
                        break
                    if sprite.outfit is not None and sprite.outfit is not outfit_now:
                        wear = {item_id[w] for w in sprite.outfit.wear}
                        await call("sprite_state", {"action": "outfit", "show": sorted(wear),
                                                    "hide": sorted(set(include) - wear)})
                        outfit_now = sprite.outfit
                    if not posed or sprite.pose is not pose_now:
                        await apply_pose(sprite.pose)
                        if eyes_to_camera:
                            await call("eyes_look_at", {"figure": fig, "target": cam_ref, "head": 0, "eyes": "both"})
                        pose_now = sprite.pose
                        posed = True
                    if sprite.face is not None:
                        await call("face_expression", {k: v for k, v in {
                            "figure": fig, "expression": sprite.face.expression, "strength": sprite.face.strength,
                            "values": sprite.face.values}.items() if v is not None})
                    target = files[i]
                    args = {"out_path": target.as_posix(), "camera": cam_ref}
                    if target.exists():
                        args["overwrite"] = True
                    if i in show:
                        pv = captures / f"sprite-preview-{int(time.time() * 1000)}-{i}.png"
                        args.update(preview_path=pv.as_posix(), preview_size=preview_size)
                    job.update(current={"sprite": sprite.image})
                    try:
                        res = await call("render", args, timeout=settings.render_timeout)
                    except ToolError as exc:
                        outputs.forget(target)
                        raise ToolError(f"Sprite {sprite.file} failed: {exc} {rendered} new sprites are in "
                                        f"{folder}; call render_sprites again with this out_dir to continue.") from exc
                    problem = render_outputs.image_problem(target)
                    if problem is not None:
                        outputs.forget(target)
                        raise ToolError(f"Sprite {sprite.file} failed: Daz Studio reported it done but it is "
                                        f"{problem}. {rendered} new sprites are in {folder}; call render_sprites "
                                        "again with this out_dir to continue.")
                    if background == "transparent" and opaque_top_row(target):
                        opaque.append(sprite.file)
                    outputs.record(target, spec=specs[i], sprite=sprite.image)
                    rendered += 1
                    if res.get("preview"):
                        shown[i] = Path(_str(res.get("preview")))
                    job.update(done=len(plan) - len(todo) + rendered, rendered=rendered, current=None)
                    try:
                        await ctx.report_progress(rendered, len(todo),
                                                  f"job {job.id}: {sprite.image} ({rendered}/{len(todo)})")
                    except Exception:
                        pass
                if opaque:
                    warnings.append(f"{len(opaque)} sprites came out with an opaque background ({opaque[0]}...). "
                                    "Check the Draw Dome and backdrop settings, and that nothing fills the "
                                    "picture behind the figure.")
                entries = [dict(s.describe(), exists=f.exists()) for s, f in zip(plan, files, strict=True)]
                manifest = folder / MANIFEST
                if not stopped:
                    manifest.write_text(json.dumps({
                        "figure": label, "tag": image_tag, "size": [used.get("width"), used.get("height")],
                        "camera": cam_info.get("label"), "framing": framed, "background": background,
                        "sprites": entries}, indent=2, ensure_ascii=False), encoding="utf-8")
                done = sum(1 for e in entries if e["exists"])
                result = {
                    "job_id": job.id,
                    "folder": folder.as_posix(),
                    "figure": label,
                    "tag": image_tag,
                    "sprites": len(plan),
                    "rendered": rendered,
                    "kept": len(plan) - len(todo),
                    "redone_broken": sum(1 for i in todo if states[i] == render_outputs.BROKEN),
                    "redone_out_of_date": sum(1 for i in todo if states[i] == render_outputs.STALE),
                    "size": [used.get("width"), used.get("height")],
                    "framing": framed,
                    "camera": {k: cam_info.get(k) for k in ("label", "ref", "position", "focal_length", "created")
                               if k in cam_info},
                    "background": background,
                    "manifest": manifest.as_posix() if manifest.exists() else None,
                    "render_manifest": outputs.path.as_posix(),
                    "examples": [e["file"] for e in entries[:SHOWN_EXAMPLES]],
                    "renpy": {"show": f"show {plan[0].image}",
                              "note": "Copy the files anywhere under game/images: Ren'Py names each image after its "
                                      "file, the first word is the tag and the rest are attributes, so a later "
                                      "show with one attribute keeps the others."},
                    "seconds": round(time.time() - started, 1),
                    "settings": used,
                }
                if isolated:
                    result["isolated"] = [o["label"] for o in isolated]
                if kept:
                    result["checkpoint"] = kept
                if stopped:
                    result["stopped"] = True
                    result["remaining"] = len(plan) - done
                    result["note"] = (f"Stopped by render_job_stop after {rendered} new sprites; sprites.json was not "
                                      "rewritten. Call render_sprites again with this out_dir to render the rest.")
                    job.finish(jobs.STOPPED, rendered=rendered, remaining=len(plan) - done)
                for i in sorted(shown):
                    pic = shown[i]
                    if pic.is_file() and pic.stat().st_size <= PREVIEW_MAX_BYTES and pic.suffix.lower() == ".png":
                        content.append(plan[i].image)
                        content.append(Image(data=pic.read_bytes(), format="png"))
                failed = False
            finally:
                try:
                    back = await call("sprite_state", restore)
                except ToolError as exc:
                    if not failed:
                        warnings.append(f"Could not put {label} back as it was: {exc}")
                else:
                    problems = [str(p) for p in _list(back.get("problems"))]
                    if problems and not failed:
                        warnings.append("Putting the scene back: " + "; ".join(problems))
        if warnings:
            result["warnings"] = warnings
        content.append(json.dumps(result, ensure_ascii=False))
        return content
