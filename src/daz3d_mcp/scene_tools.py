"""Stage 2 tools: content library, nodes, characters, cameras, lights,
materials and rendering."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Awaitable, Callable, Literal

import anyio
from mcp.server.fastmcp import Context, FastMCP, Image
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from daz3d_mcp.client import DazClient
from daz3d_mcp.content import KINDS, ContentIndex, thumbnail_of
from daz3d_mcp import checkpoint_tools, cull_tools, jobs, loop_tools, refit, render_outputs, sprite_tools, video
from daz3d_mcp.face_specs import Expression, FaceSpec
from daz3d_mcp.paths import config_dir

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
CHANGES_SCENE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

Vec3 = Annotated[list[float], Field(min_length=3, max_length=3)]
Color = Annotated[list[float] | str, Field(description="[r, g, b] from 0 to 1, or \"#rrggbb\".")]
Target = Annotated[str | Vec3, Field(description="A node label (aims at its center) or [x, y, z] in cm.")]
ContentKind = Literal[tuple(KINDS)]  # type: ignore[valid-type]

ShotType = Literal["extreme_close_up", "close_up", "medium_close_up", "medium", "over_the_shoulder", "two_shot"]

PREVIEW_MAX_BYTES = 8 * 1024 * 1024
MAX_ANIMATION_PREVIEWS = 12

Call = Callable[..., Awaitable[Any]]


class GazeSpec(BaseModel):
    target: Annotated[str | Vec3, Field(description="\"camera\" (into this shot's lens), a figure, a node or "
                                                    "[x, y, z].")]
    head: Annotated[float, Field(ge=0, le=1, description="Share of the turn the head takes.")] = 0


class Beat(BaseModel):
    """One moment of the conversation: a shot, plus faces and gazes set before it is rendered."""
    name: Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_.-]+$",
                               description="File name part: NN_<name>.png.")]
    subject: Annotated[str, Field(description="Figure the shot is about (usually who speaks or reacts).")]
    shot: ShotType = "close_up"
    partner: Annotated[str | None, Field(description="Who the subject talks to.")] = None
    side: Literal["auto", "screen_left", "screen_right"] = "auto"
    angle: Annotated[float | None, Field(ge=0, le=180)] = None
    height: float | None = None
    focal_length: Annotated[float | None, Field(ge=10, le=400)] = None
    lead_room: Annotated[float | None, Field(ge=0, le=0.3)] = None
    max_distance: Annotated[float | None, Field(gt=0)] = None
    faces: Annotated[dict[str, Expression | FaceSpec] | None,
                     Field(description="{figure: expression or {expression, strength, values}}. Faces not "
                                       "named keep the previous beat's expression.")] = None
    gaze: Annotated[dict[str, str | Vec3 | GazeSpec] | None,
                    Field(description="{figure: target or {target, head}}; \"camera\" looks into the lens. "
                                      "Figures not named keep where they looked.")] = None
    line: Annotated[str | None, Field(description="Dialogue for this beat; only written to shots.json.")] = None


@dataclass
class CameraWork:
    camera: str | None
    folder: Path
    files: dict[int, Path]
    signature: str
    outputs: render_outputs.RenderManifest
    todo: list[int]
    states: dict[int, str]
    camera_used: str | None = None
    rendered: int = 0
    previews: dict[int, Path] = field(default_factory=dict)
    cull: dict[str, object] | None = None

    def __post_init__(self) -> None:
        self.camera_used = self.camera_used or self.camera


def animation_frames(start: int, end: int, step: int, loop: str) -> list[int]:
    if loop != "cycle":
        frames = list(range(start, end + 1, step))
    else:
        if (end - start) % step:
            raise ToolError(f"With loop=\"cycle\", end_frame - start_frame ({end - start}) must be a multiple of "
                            f"step ({step}), so the frame after the last one is start_frame again; use a step "
                            f"that divides {end - start}.")
        frames = list(range(start, end, step))
        if len(frames) < 2:
            raise ToolError("loop=\"cycle\" needs at least two frames before end_frame.")
    if loop == "pingpong" and len(frames) < 3:
        raise ToolError("loop=\"pingpong\" needs at least three frames.")
    return frames


def loop_sequence(frames: list[int], loop: str) -> list[int]:
    return frames + frames[-2:0:-1] if loop == "pingpong" else list(frames)


def camera_folders(cameras: list[str]) -> list[str]:
    out: list[str] = []
    used: set[str] = set()
    for cam in cameras:
        base = re.sub(r"[^A-Za-z0-9_.-]+", "_", cam).strip("._") or "camera"
        candidate = base
        n = 2
        while candidate.lower() in used:
            candidate = f"{base}-{n}"
            n += 1
        used.add(candidate.lower())
        out.append(candidate)
    return out


def _abs(path: str) -> str:
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise ToolError(f"Use an absolute path (got {path!r}).")
    return p.as_posix()


def _maps_to_abs(properties: dict) -> dict:
    out = {}
    for key, value in properties.items():
        if isinstance(value, dict) and isinstance(value.get("map"), str) and value["map"]:
            value = dict(value, map=_abs(value["map"]))
        out[key] = value
    return out


def _clean(**kwargs) -> dict:
    """Drops arguments the agent did not give, so the scripts keep their defaults."""
    return {k: v for k, v in kwargs.items() if v is not None}


def register(mcp: FastMCP, call: Call, get_client: Callable[[], DazClient],
             culler: cull_tools.Culler | None = None,
             job_store: jobs.JobStore | None = None,
             keeper: checkpoint_tools.Keeper | None = None) -> Callable[[], None]:
    """Adds the tools; returns a function that forgets the cached libraries and index."""
    state: dict[str, Any] = {"libraries": None, "index": None, "wearables": []}
    culls = culler or cull_tools.Culler(call)
    job_store = job_store or jobs.JobStore()
    checkpoints = keeper or checkpoint_tools.Keeper(call, culls, lambda: get_client().settings, job_store)

    def forget() -> None:
        state["libraries"] = None
        state["index"] = None
        # The saved index would still be "fresh" (under 24 h) and hide files a
        # package just installed, so drop it and rebuild on the next search.
        try:
            (config_dir() / "content-index.json").unlink()
        except OSError:
            pass

    async def libraries(refresh: bool = False) -> list[str]:
        if state["libraries"] is None or refresh:
            result = await call("content_libraries")
            paths = [lib["path"] for lib in result.get("libraries", []) if lib.get("kind") == "daz"]
            extra = [p for p in (get_client().settings.content_libraries or []) if p not in paths]
            state["libraries"] = [str(Path(p).expanduser()) for p in paths + extra]
            state["index"] = None
        return state["libraries"]

    async def index(refresh: bool = False) -> ContentIndex:
        libs = await libraries(refresh)
        if not libs:
            raise ToolError("Daz Studio reports no content libraries. Add one in Daz (Content Directory "
                            "Manager) or list folders in content_libraries in ~/.daz3d-mcp/settings.json.")
        if state["index"] is None or refresh:
            hours = get_client().settings.content_index_max_age_hours
            idx = ContentIndex(libs, max_age_hours=hours)
            await anyio.to_thread.run_sync(lambda: idx.load(refresh))
            state["index"] = idx
        return state["index"]

    # ------------------------------------------------------- content ----
    @mcp.tool(annotations=READ_ONLY)
    async def content_libraries(
        refresh: Annotated[bool, Field(description="Ask Daz again and rebuild the file index.")] = False,
    ) -> dict:
        """Lists the user's Daz content libraries (My Library, My DAZ 3D Library...) and how many
        content files the search index holds."""
        idx = await index(refresh)
        return {"libraries": idx.libraries, "files": idx.file_count}

    @mcp.tool(annotations=READ_ONLY)
    async def content_search(
        query: Annotated[str, Field(description="Words that must all appear in the file path, e.g. 'jeans' or "
                                                "'genesis 9 walk'. Empty lists everything that matches the filters.")] = "",
        kind: Annotated[ContentKind | None, Field(description="figure, character, clothing, hair, pose, material, "
                                                             "shape, prop, light, scene, scene_subset...")] = None,
        generation: Annotated[str | None, Field(description="Only content made for this figure generation, "
                                                            "e.g. 'Genesis 9' (figure_info reports it).")] = None,
        folder: Annotated[str | None, Field(description="Only inside this library folder, e.g. "
                                                        "'People/Genesis 9/Poses'.")] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 20,
        offset: Annotated[int, Field(ge=0, description="Where the page starts: pass next_offset from the "
                                                       "previous page (it counts files looked at, not "
                                                       "results).")] = 0,
        refresh_index: Annotated[bool, Field(description="Rebuild the index (after installing content).")] = False,
    ) -> dict:
        """Searches the installed content: figures, characters, clothing, hair, poses, materials, props,
        lights. Returns absolute paths to pass to content_load, and thumbnails for content_thumbnail."""
        idx = await index(refresh_index)
        return await anyio.to_thread.run_sync(
            lambda: idx.search(query, kind, generation, folder, limit, offset))

    @mcp.tool(annotations=READ_ONLY, structured_output=False)
    async def content_thumbnail(
        path: Annotated[str, Field(description="Content file path from content_search.")],
    ) -> list:
        """Shows the thumbnail image of a content file, to choose between search results."""
        p = Path(path).expanduser()
        thumb = thumbnail_of(p) if p.suffix.lower() != ".png" else p
        if thumb is None or not thumb.is_file():
            raise ToolError(f"{p.name} has no thumbnail.")
        fmt = "jpeg" if thumb.suffix.lower() in (".jpg", ".jpeg") else "png"
        return [Image(data=thumb.read_bytes(), format=fmt), thumb.as_posix()]

    @mcp.tool(annotations=CHANGES_SCENE)
    async def content_load(
        path: Annotated[str, Field(description="Content file from content_search (absolute, or relative to a "
                                               "library such as 'People/Genesis 9/Genesis 9.duf').")],
        target: Annotated[str | None, Field(description="Label of the node it applies to. Required for clothing, "
                                                        "hair, poses, characters, shapes and materials; "
                                                        "omit for figures, props and lights.")] = None,
    ) -> dict:
        """Loads content into the scene: adds a figure or prop, dresses a figure (clothing, hair),
        applies a pose, character, shape or material preset to the target. Returns the new nodes."""
        idx = await index()
        resolved = idx.resolve(path)
        if resolved is None:
            raise ToolError(f"Content file not found: {path}. Use content_search to find it.")
        kind = await anyio.to_thread.run_sync(lambda: idx.kind_for(resolved))
        return await call("content_load", _clean(path=resolved.as_posix(), kind=kind, target=target))

    # --------------------------------------------------------- nodes ----
    @mcp.tool(annotations=CHANGES_SCENE)
    async def node_set(
        node: Annotated[str, Field(description="Node label.")],
        position: Annotated[Vec3 | None, Field(description="[x, y, z] cm (relative to its parent).")] = None,
        rotation: Annotated[Vec3 | None, Field(description="[x, y, z] degrees.")] = None,
        scale: Annotated[float | None, Field(gt=0, description="1 = 100 %.")] = None,
        relative: Annotated[bool, Field(description="Add position/rotation to the current values.")] = False,
        visible: bool | None = None,
        label: Annotated[str | None, Field(description="New label.")] = None,
        drop_to_floor: Annotated[bool, Field(description="Move it so its lowest point touches Y = 0.")] = False,
        select: Annotated[bool, Field(description="Select it in Daz.")] = False,
        parent: Annotated[str | None, Field(description="Attach it to this node (it keeps its place in the "
                                                        "world); \"\" detaches it.")] = None,
        parent_bone: Annotated[str | None, Field(description="With parent = a figure: the bone to attach to, "
                                                             "e.g. 'r_hand' for a sword, 'head' for a hat.")] = None,
    ) -> dict:
        """Moves, rotates, scales, shows/hides, renames, selects or attaches (parents) a figure, prop,
        camera or light."""
        return await call("node_set", _clean(node=node, position=position, rotation=rotation, scale=scale,
                                             relative=relative, visible=visible, label=label,
                                             drop_to_floor=drop_to_floor, select=select, parent=parent,
                                             parent_bone=parent_bone))

    @mcp.tool(annotations=DESTRUCTIVE)
    async def node_delete(
        nodes: Annotated[list[str], Field(min_length=1, description="Labels of the nodes to delete.")],
        with_fitted: Annotated[bool, Field(description="Also delete clothing and hair fitted to a figure.")] = True,
    ) -> dict:
        """Deletes nodes (figures, clothing, hair, props, cameras, lights) from the scene."""
        return await call("node_delete", {"nodes": nodes, "with_fitted": with_fitted})

    # ----------------------------------------------------- characters ----
    @mcp.tool(annotations=READ_ONLY)
    async def figure_info(
        figure: Annotated[str, Field(description="Figure label.")],
        all_bones: Annotated[bool, Field(description="List every bone name (for pose_bones).")] = False,
        limits: Annotated[list[str] | None, Field(description="Bones whose joint limits to report, e.g. "
                                                              "[\"l_upperarm\", \"l_thigh\"]: [min, max] "
                                                              "degrees per axis.")] = None,
        landmarks: Annotated[bool, Field(description="Lowest world point of each body part (hips, "
                                                     "thighs, feet, hands...).")] = False,
    ) -> dict:
        """Describes a figure: generation, height, what it wears, the shape dials in use, the posed
        bones and its surfaces; optionally joint limits and where its body parts are."""
        return await call("figure_info", _clean(figure=figure, all_bones=all_bones, limits=limits,
                                                landmarks=landmarks or None))

    @mcp.tool(annotations=READ_ONLY)
    async def morph_list(
        node: Annotated[str, Field(description="Figure (or item) label.")],
        query: Annotated[str | None, Field(description="Words in the dial's label, name or group, "
                                                       "e.g. 'height' or 'head'.")] = None,
        only_nonzero: Annotated[bool, Field(description="Only dials that are in use.")] = False,
        include_hidden: bool = False,
        limit: Annotated[int, Field(ge=1, le=1000)] = 100,
    ) -> dict:
        """Lists the dials of a figure with their value and range: shape morphs and the figure's pose
        and face controls (Eye Blink, Jaw Open, Brow Up...; marked control=true)."""
        return await call("morph_list", _clean(node=node, query=query, only_nonzero=only_nonzero,
                                               include_hidden=include_hidden, limit=limit))

    @mcp.tool(annotations=CHANGES_SCENE)
    async def morph_set(
        node: Annotated[str, Field(description="Figure (or item) label.")],
        values: Annotated[dict[str, float], Field(description="{dial label or name: value}, usually 0 to 1.")],
    ) -> dict:
        """Sets dials (shape morphs or pose/face controls), e.g. {"Body Tone": 0.5, "Eye Blink": 1}.
        Unknown dials come back with similar names."""
        return await call("morph_set", {"node": node, "values": values})

    @mcp.tool(annotations=CHANGES_SCENE)
    async def pose_bones(
        figure: Annotated[str, Field(description="Figure label.")],
        bones: Annotated[dict[str, Vec3], Field(description="{bone name: [x, y, z] degrees}, e.g. "
                                                            "{\"l_upperarm\": [0, 0, -40]}.")],
        relative: Annotated[bool, Field(description="Add to the current rotation.")] = False,
        ignore_limits: Annotated[bool, Field(description="Turn off these bones' joint limits first. Daz "
                                                         "clamps dials to the limits; the result lists "
                                                         "clamped values.")] = False,
    ) -> dict:
        """Rotates figure bones, for adjustments after a pose preset or to build a pose. Reports
        dials that Daz held at a joint limit."""
        return await call("pose_bones", {"figure": figure, "bones": bones, "relative": relative,
                                         "ignore_limits": ignore_limits})

    @mcp.tool(annotations=CHANGES_SCENE)
    async def pose_reset(figure: Annotated[str, Field(description="Figure label.")]) -> dict:
        """Returns all the bones of a figure to the default pose."""
        return await call("pose_reset", {"figure": figure})

    # ---------------------------------------------------------- faces ----
    @mcp.tool(annotations=CHANGES_SCENE)
    async def face_expression(
        figure: Annotated[str, Field(description="Figure label (Genesis 9 or Genesis 8 / 8.1).")],
        expression: Annotated[Expression | None,
                              Field(description="Named expression; neutral only clears the face. Left/right "
                                                "(smirk, wink) are the figure's own.")] = None,
        strength: Annotated[float, Field(ge=0, le=1.5, description="Multiplies the expression: 0.5 subtle, "
                                                                   "1 full.")] = 1,
        values: Annotated[dict[str, float] | None,
                          Field(description="Face dials to set after the expression, {label or name: value}, "
                                            "e.g. {\"Brow Inner Up Left\": 0.4}.")] = None,
        reset: Annotated[bool, Field(description="Clear face dials and face bones first.")] = True,
    ) -> dict:
        """Sets a facial expression (smile, sad, angry, surprised, wink...) from the FACS face dials,
        or face dials by name; clears the previous expression first."""
        return await call("face_expression", _clean(figure=figure, expression=expression, strength=strength,
                                                    values=values, reset=reset))

    @mcp.tool(annotations=CHANGES_SCENE)
    async def eyes_look_at(
        figure: Annotated[str, Field(description="Figure label.")],
        target: Annotated[str | Vec3, Field(description="A camera (look into the lens), another figure (its "
                                                        "eyes), a node, or [x, y, z] in cm.")],
        head: Annotated[float, Field(ge=0, le=1, description="Share of the turn the head takes first; 0 = "
                                                             "only the eyes move.")] = 0,
        eyes: Literal["both", "left", "right"] = "both",
    ) -> dict:
        """Aims a figure's eyes at a camera, another figure or a point, within the eye joint limits
        (about 30 degrees); head > 0 turns the head part of the way too."""
        return await call("eyes_look_at", {"figure": figure, "target": target, "head": head, "eyes": eyes})

    @mcp.tool(annotations=CHANGES_SCENE)
    async def eye_color(
        figure: Annotated[str, Field(description="Figure label.")],
        color: Annotated[Color | None, Field(description="Iris color; the whites of the eyes stay white.")] = None,
        iris: Annotated[int | None, Field(ge=1, le=16, description="Genesis 9 only: iris image 1-16 (1 hazel, 2 "
                                                                   "grey-brown, 3 light grey, 4 amber, 5 dark "
                                                                   "brown, 6 gold, 7 pale grey-blue, 8 hazel-gold, "
                                                                   "9 grey-green, 10 blue-grey, 11 violet "
                                                                   "fantasy, 12 blue with gold, 13 blue, 14 grey "
                                                                   "freckled, 15 green, 16 light brown).")] = None,
        keep_iris: Annotated[bool, Field(description="Tint the current iris instead of switching to light "
                                                     "grey (3) first.")] = False,
        strength: Annotated[float, Field(ge=0, le=1, description="Opacity of the tint.")] = 0.85,
        eyes: Annotated[Literal["both", "left", "right"], Field(description="Genesis 9 can color each eye "
                                                                           "(heterochromia).")] = "both",
        remove: Annotated[bool, Field(description="Take the tint off.")] = False,
    ) -> dict:
        """Changes iris color only (not the whites): a color tint, and on Genesis 9 one of its 16
        iris images. For a whole new eye look, eye material presets also work (content_search)."""
        return await call("eye_color", _clean(figure=figure, color=color, iris=iris, keep_iris=keep_iris or None,
                                              strength=strength, eyes=eyes, remove=remove or None))

    # ------------------------------------------------ figures on props ----
    @mcp.tool(annotations=READ_ONLY)
    async def prop_surfaces(
        node: Annotated[str, Field(description="Prop label: chair, sofa, bed, table, stairs...")],
        min_area: Annotated[float, Field(gt=0, description="Smallest surface, cm2.")] = 150,
        max_tilt: Annotated[float, Field(ge=0, le=60, description="Degrees a surface may slope.")] = 20,
    ) -> dict:
        """Measures the flat surfaces of a prop where a figure can sit, lie or stand: height,
        size, center and, for a seat with a backrest, which way it faces (facing_yaw)."""
        return await call("prop_surfaces", {"node": node, "min_area": min_area, "max_tilt": max_tilt})

    @mcp.tool(annotations=CHANGES_SCENE)
    async def place_on(
        figure: Annotated[str, Field(description="Figure label, already posed (sitting, lying...).")],
        prop: Annotated[str, Field(description="Prop to put it on.")],
        contact: Annotated[Literal["seat", "feet", "back", "front", "left_side", "right_side"],
                           Field(description="What rests on the surface: seat = hips (sitting), back = "
                                             "lying face up, front = face down, feet = standing.")] = "seat",
        surface: Annotated[int | None, Field(ge=0, description="Index from prop_surfaces; default picks "
                                                                "one for the contact.")] = None,
        facing: Annotated[float | Literal["auto", "keep"], Field(description="Yaw in degrees; auto faces "
                                                                             "out of a seat.")] = "auto",
        at: Annotated[list[float] | None, Field(min_length=2, max_length=2,
                                                description="[x, z] world point for the contact.")] = None,
        back_gap: Annotated[float | None, Field(ge=0, description="Seat: cm between backrest and back "
                                                                   "(default 1).")] = None,
        sink: Annotated[float, Field(ge=0, le=10, description="cm the contact sinks into a soft "
                                                              "cushion or mattress.")] = 0.5,
    ) -> dict:
        """Puts a posed figure on a prop: hips on a seat (turned to face out, against the backrest,
        knees clear of the seat front), back on a bed, feet on a step. Then reports fit_check."""
        return await call("place_on", _clean(figure=figure, prop=prop, contact=contact, surface=surface,
                                             facing=facing, at=at, back_gap=back_gap, sink=sink),
                          timeout=180)

    @mcp.tool(annotations=READ_ONLY)
    async def fit_check(
        figure: Annotated[str, Field(description="Figure label.")],
        against: Annotated[list[str] | None, Field(description="Props or figures to test; default every "
                                                               "visible prop touching the figure.")] = None,
        floor_y: Annotated[float | None, Field(description="Also report each foot's height above this "
                                                           "floor height.")] = None,
        worn: Annotated[bool, Field(description="Also test clothing and hair.")] = False,
        max_depth: Annotated[float, Field(gt=0, le=100, description="Deepest overlap that counts, cm.")] = 15,
    ) -> dict:
        """Checks a figure against furniture or other figures, per body part: how deep it goes into
        them and which way is out, or how far it floats above the surface under it."""
        return await call("fit_check", _clean(figure=figure, against=against, floor_y=floor_y, worn=worn,
                                              max_depth=max_depth), timeout=180)

    @mcp.tool(annotations=CHANGES_SCENE)
    async def wearable_fit(
        item: Annotated[str, Field(description="Clothing or hair label.")],
        figure: Annotated[str | None, Field(description="Figure to fit it to; omit to unfit it.")] = None,
    ) -> dict:
        """Fits clothing or hair already in the scene to a figure (Daz "Fit To"), or unfits it."""
        return await call("wearable_fit", _clean(item=item, figure=figure))

    def _refit_source(idx: ContentIndex, check: dict, source: str | None) -> dict:
        """What the item's own files say: the pose it needs and its authored weights."""
        label, name, style = check["item"], check.get("item_name"), check.get("bone_style")
        info: dict[str, Any] = {"file": None}
        candidates: list[Path] = []
        if source:
            resolved = idx.resolve(source)
            if resolved is None:
                raise ToolError(f"Content file not found: {source}.")
            candidates = [resolved]
        else:
            candidates = list(state["wearables"])
            words = re.sub(r"\s*\(\d+\)$", "", label)
            candidates += [Path(r["path"]) for r in idx.search(words, "clothing", None, None, 20, 0)["results"]]
        doc = asset = None
        for path in candidates:
            try:
                doc = refit.read_dson(path)
            except (OSError, ValueError):
                continue
            asset = refit.matches_item(doc, label, name)
            if asset or source:
                info["file"] = path.as_posix()
                break
            doc = None
        if doc is None:
            info["note"] = ("The file this item was loaded from was not found; pass source (the .duf path) "
                            "or foot_pose.")
            return info
        pose = refit.file_pose(doc)
        if not pose:
            # outfits often ship the heel pose as its own file beside the shoes
            for sib in sorted(Path(info["file"]).parent.glob("*.duf")):
                low = sib.name.lower()
                if ("pose" in low and "foot" in low) or "heel" in low:
                    try:
                        pose = refit.file_pose(refit.read_dson(sib))
                    except (OSError, ValueError):
                        pose = {}
                    if pose:
                        info["pose_file"] = sib.as_posix()
                        break
        if pose and style:
            info["made_for"] = refit.bone_style(pose) or info.get("made_for")
            info["pose"], skipped = refit.translate_pose(pose, style)
            if skipped:
                info["pose_bones_skipped"] = skipped
        if asset and style:
            dsf = refit.resolve_asset(asset["dsf"], idx.libraries)
            if dsf is not None:
                try:
                    weights, count = refit.authored_weights(refit.read_dson(dsf))
                except (OSError, ValueError):
                    weights, count = {}, 0
                info["made_for"] = refit.bone_style(weights) or info.get("made_for")
                translated, why = refit.translate_weights(weights, style)
                if translated:
                    info["_weights"], info["_vertex_count"] = translated, count
                elif why:
                    info["weights_note"] = why
        if info.get("made_for") and style:
            info["other_generation"] = info["made_for"] != style
        return info

    async def _refit_one(item: str, fix: bool, figure: str | None, source: str | None,
                         foot_pose: dict[str, list[float]] | str, keep_shape: bool, weights: bool,
                         ground: bool, floor_y: float | None, convert: bool) -> dict:
        check = await call("wearable_refit", _clean(item=item, figure=figure, action="check", floor_y=floor_y),
                           timeout=300)
        idx = await index()
        info = await anyio.to_thread.run_sync(lambda: _refit_source(idx, check, source))
        codes = {p["code"] for p in check.get("problems", [])}
        converted: list[dict] = []
        if fix and convert and codes & {"not_converted", "other_shape"}:
            # rebuild the item for this figure, then whatever was fitted to it
            queue = [item]
            seen: set[str] = set()
            while queue and len(seen) < 20:
                label = queue.pop(0)
                if label in seen:
                    continue
                seen.add(label)
                conv = await call("wearable_refit", _clean(
                    item=label, action="convert",
                    clone=refit.clone_for(info.get("file")) if label == item else None), timeout=900)
                if conv.get("converted") or conv.get("why"):
                    converted.append({k: conv.get(k) for k in ("item", "converted", "clone", "why") if conv.get(k)})
                queue += conv.get("fitted_items") or []
            check = await call("wearable_refit", _clean(item=item, figure=figure, action="check", floor_y=floor_y),
                               timeout=300)
            info = await anyio.to_thread.run_sync(lambda: _refit_source(idx, check, source))
        w_args = {"weights": info.pop("_weights", None), "vertex_count": info.pop("_vertex_count", None)}
        pose = None
        if isinstance(foot_pose, dict):
            pose = foot_pose
        elif foot_pose == "auto" and check.get("footwear"):
            pose = info.get("pose") or None
        if not fix:
            now = check.get("foot_rotation", {})
            if pose and any(abs(v - (now.get(b) or [0, 0, 0])[i]) > 2 for b, rot in pose.items()
                            for i, v in enumerate(rot)):
                check["problems"].append({"code": "pose_not_applied", "text": (
                    "The item's file poses the feet (" + ", ".join(f"{b} {r}" for b, r in pose.items()) +
                    ") but the figure is not in that pose: Daz skipped it because the bones are named "
                    "differently on this generation.")})
                check["verdict"] = "misplaced"
            check["source"] = info
            if check["verdict"] != "ok":
                check["hint"] = ("Run wearable_refit(item, fix=true), then look at it from the side." if
                                 not codes & {"not_converted", "other_shape"} else
                                 "Run wearable_refit(item, fix=true): it rebuilds the item for this figure "
                                 "(Daz's Transfer Utility with the clone of the item's generation).")
            return check
        if not check.get("footwear") and not isinstance(foot_pose, dict):
            # clothing other than shoes: conversion was the repair
            result = {"item": check["item"], "figure": check["figure"], "converted": converted,
                      "after": check, "verdict": check["verdict"], "source": info, "notes": []}
            if not converted:
                result["notes"].append("Nothing to rebuild: the item already follows this figure's bones and shape. "
                                       "For skin poking through, wearable_adjust (smoothing, collision).")
            return result
        result = await call("wearable_refit", _clean(
            item=item, figure=figure, action="fix", pose=pose, keep_shape=keep_shape, ground=ground,
            floor_y=floor_y, **(w_args if weights else {})), timeout=600)
        result["source"] = info
        if converted:
            result["converted"] = converted
            result["done"] = ["convert"] + result.get("done", [])
        if not pose and check.get("footwear"):
            result["notes"].append("No foot pose was found for this item, so the feet were left as they are. "
                                   "Pass foot_pose if the shoe has a heel.")
        return result

    @mcp.tool(annotations=CHANGES_SCENE)
    async def wearable_refit(
        item: Annotated[str, Field(description="Label of the worn item (shoes, boots, top, pants...), or of a "
                                               "figure to check everything it wears.")],
        fix: Annotated[bool, Field(description="false only measures and reports; true repairs.")] = False,
        figure: Annotated[str | None, Field(description="Default: the figure the item is fitted to.")] = None,
        source: Annotated[str | None, Field(description="The .duf the item was loaded from, when it is not found "
                                                        "by itself.")] = None,
        foot_pose: Annotated[dict[str, Vec3] | Literal["auto", "none"],
                             Field(description="auto: the pose the item's own file carries, translated to this "
                                               "figure's bones. Or {bone: [x, y, z]} degrees, e.g. {\"l_foot\": "
                                               "[26, 0, 0], \"l_toes\": [-35, 0, 0]} and the same for r_.")] = "auto",
        keep_shape: Annotated[bool, Field(description="Keep the item's designed shape while the feet take the "
                                                      "pose (a morph on the item).")] = True,
        weights: Annotated[bool, Field(description="Put back the weights the author painted instead of the ones "
                                                   "Auto-Fit projected (footwear only).")] = True,
        ground: Annotated[bool, Field(description="Lift the figure so the soles stand where the bare feet stood. "
                                                  "false for a seated or lying figure.")] = True,
        floor_y: Annotated[float | None, Field(description="Floor height for ground, cm.")] = None,
        convert: Annotated[bool, Field(description="With fix: rebuild an item that still has the bones or the "
                                                   "shape of the generation it was made for (Daz's Transfer "
                                                   "Utility, as Auto-Fit does when told the item's "
                                                   "generation).")] = True,
    ) -> dict:
        """Checks and repairs clothing and shoes made for another Genesis generation that Auto-Fit
        left wrong. Any item: one still rigged with the other generation's bones (it keeps that
        body's shape and does not follow the pose) or still in that body's shape is rebuilt for
        this figure. Footwear also: measures the soles against the shoe, poses the feet the way
        the shoe's own file asks, keeps the shoe's shape, and stands the figure on its soles.
        Given a figure, it does this for everything the figure wears. Reports before and after."""
        worn = await call("wearable_refit", {"item": item, "action": "worn"})
        if not worn.get("figure"):
            return await _refit_one(item, fix, figure, source, foot_pose, keep_shape, weights, ground, floor_y,
                                    convert)
        results = []
        footwear_done = False
        for label in worn["items"]:
            try:
                res = await _refit_one(label, False, None, None, "auto", keep_shape, weights, ground, floor_y,
                                       convert)
                if fix and res.get("verdict") != "ok":
                    # the figure is grounded once, on the first pair of shoes
                    res = await _refit_one(label, True, None, None, foot_pose, keep_shape, weights,
                                           ground and not footwear_done, floor_y, convert)
                    footwear_done = footwear_done or bool((res.get("after") or {}).get("footwear"))
            except ToolError as e:
                res = {"item": label, "error": str(e)}
            results.append({"item": label, "verdict": res.get("verdict"), "converted": res.get("converted"),
                            "done": res.get("done"),
                            "problems": [p["code"] for p in (res.get("after") or res).get("problems", [])],
                            **({"error": res["error"]} if "error" in res else {})})
        return {"figure": worn["figure"], "items": results,
                "verdict": "ok" if all(r.get("verdict") == "ok" for r in results) else "misplaced",
                **({} if fix else {"hint": "Run wearable_refit(figure, fix=true) to repair the items that are "
                                           "not ok."})}

    # -------------------------------------------------------- cameras ----
    @mcp.tool(annotations=CHANGES_SCENE)
    async def camera_create(
        label: str = "Camera",
        frame: Annotated[list[str] | None, Field(description="Labels to fit in the picture, e.g. both "
                                                             "figures. Places and aims the camera.")] = None,
        yaw: Annotated[float, Field(description="With frame: degrees around them; 0 = in front, 90 = their "
                                                "left, -90 = their right.")] = 0,
        pitch: Annotated[float, Field(description="With frame: degrees above their center.")] = 5,
        margin: Annotated[float, Field(ge=1, le=5, description="With frame: 1.1 leaves 10 % of room.")] = 1.1,
        position: Annotated[Vec3 | None, Field(description="[x, y, z] cm.")] = None,
        look_at: Target | None = None,
        rotation: Annotated[Vec3 | None, Field(description="[x, y, z] degrees when not aiming.")] = None,
        focal_length: Annotated[float | None, Field(ge=1, le=1000, description="mm; 35 wide, 65 default, "
                                                                               "85-135 portraits.")] = None,
        make_active: Annotated[bool, Field(description="Look through it (captures and renders use it).")] = True,
    ) -> dict:
        """Adds a camera, either framing nodes automatically or at a position aimed at a target."""
        return await call("camera_create", _clean(label=label, frame=frame, yaw=yaw, pitch=pitch, margin=margin,
                                                  position=position, look_at=look_at, rotation=rotation,
                                                  focal_length=focal_length, make_active=make_active))

    @mcp.tool(annotations=CHANGES_SCENE)
    async def camera_set(
        camera: Annotated[str, Field(description="Camera label.")],
        frame: Annotated[list[str] | None, Field(description="Labels to fit in the picture.")] = None,
        yaw: float = 0,
        pitch: float = 5,
        margin: Annotated[float, Field(ge=1, le=5)] = 1.1,
        position: Vec3 | None = None,
        look_at: Target | None = None,
        rotation: Vec3 | None = None,
        focal_length: Annotated[float | None, Field(ge=1, le=1000)] = None,
        make_active: bool = False,
        label: Annotated[str | None, Field(description="New label.")] = None,
    ) -> dict:
        """Moves, aims or reframes an existing camera, or makes it the active one."""
        return await call("camera_set", _clean(camera=camera, frame=frame, yaw=yaw, pitch=pitch, margin=margin,
                                               position=position, look_at=look_at, rotation=rotation,
                                               focal_length=focal_length, make_active=make_active, label=label))

    @mcp.tool(annotations=CHANGES_SCENE)
    async def camera_shot(
        subject: Annotated[str, Field(description="Figure whose face the shot is about.")],
        shot: Annotated[ShotType, Field(description="extreme_close_up (eyes and mouth), close_up (head), "
                                                    "medium_close_up (chest up), medium (waist up), "
                                                    "over_the_shoulder (past the partner's head), two_shot "
                                                    "(both).")] = "close_up",
        partner: Annotated[str | None, Field(description="Figure the subject talks to; sets the eyeline. "
                                                         "Needed for over_the_shoulder and two_shot.")] = None,
        side: Annotated[Literal["auto", "screen_left", "screen_right"],
                        Field(description="Where the subject looks on screen. auto keeps the camera on one "
                                          "side of the line between the two (180 degree rule).")] = "auto",
        angle: Annotated[float | None, Field(ge=0, le=180, description="Degrees between the eyeline and the "
                                                                      "camera; 0 = straight on the eyeline, "
                                                                      "90 = profile. Default per shot.")] = None,
        height: Annotated[float | None, Field(description="cm above (+) or below (-) the eyes; above makes the "
                                                          "subject look smaller, below more powerful.")] = None,
        focal_length: Annotated[float | None, Field(ge=10, le=400, description="mm; default per shot.")] = None,
        lead_room: Annotated[float, Field(ge=0, le=0.3, description="Share of the picture width the face moves "
                                                                    "away from the side it looks to; 0 "
                                                                    "centers it.")] = 0.12,
        max_distance: Annotated[float | None, Field(gt=0, description="cm; keeps the camera this close to the "
                                                                      "face with a wider lens. Walls are "
                                                                      "found by themselves (avoid_walls).")] = None,
        avoid_walls: Annotated[bool, Field(description="Look for walls, furniture and other props between the "
                                                       "face and the camera, and bring the camera in front of "
                                                       "them with a wider lens.")] = True,
        camera: Annotated[str, Field(description="Camera label; created if missing.")] = "Shot",
        make_active: bool = True,
    ) -> dict:
        """Places a camera for a film shot of a character's face (close-up, over the shoulder,
        two shot...), aimed and sized from the face itself, on a consistent side of the line to the
        person they talk to, so shots and reverse shots cut together. In a room it keeps the camera in
        front of the walls (wall_cm, pulled_in_cm). Reports heads in the way."""
        job_store.ensure_idle("camera_shot")
        return await call("camera_shot", _clean(subject=subject, shot=shot, partner=partner, side=side, angle=angle,
                                                height=height, focal_length=focal_length, lead_room=lead_room,
                                                max_distance=max_distance, avoid_walls=avoid_walls, camera=camera,
                                                make_active=make_active))

    # --------------------------------------------------------- lights ----
    @mcp.tool(annotations=CHANGES_SCENE)
    async def light_create(
        type: Annotated[Literal["spot", "point", "distant"], Field(description="spot, point, or distant (sun).")] = "spot",
        label: str | None = None,
        position: Annotated[Vec3 | None, Field(description="[x, y, z] cm.")] = None,
        look_at: Target | None = None,
        rotation: Vec3 | None = None,
        power: Annotated[float | None, Field(ge=0, description="Lumens for spot/point (Iray default 1500); "
                                                               "intensity for distant.")] = None,
        color: Color | None = None,
        spread_angle: Annotated[float | None, Field(ge=0, le=180, description="Spot cone, degrees.")] = None,
        properties: Annotated[dict[str, Any] | None, Field(description="{label: value} other light "
                                                                       "properties.")] = None,
    ) -> dict:
        """Adds a light, placed and aimed at a node or point. Spot and point lights are made in
        Photometric Mode (as from Daz's Create menu), so power in lumens is what Iray renders."""
        return await call("light_create", _clean(type=type, label=label, position=position, look_at=look_at,
                                                 rotation=rotation, power=power, color=color,
                                                 spread_angle=spread_angle, properties=properties))

    @mcp.tool(annotations=CHANGES_SCENE)
    async def light_set(
        light: Annotated[str, Field(description="Light label.")],
        position: Vec3 | None = None,
        look_at: Target | None = None,
        rotation: Vec3 | None = None,
        power: Annotated[float | None, Field(ge=0)] = None,
        color: Color | None = None,
        spread_angle: Annotated[float | None, Field(ge=0, le=180)] = None,
        on: Annotated[bool | None, Field(description="Switch the light on or off.")] = None,
        label: Annotated[str | None, Field(description="New label.")] = None,
        properties: dict[str, Any] | None = None,
    ) -> dict:
        """Changes a light: placement, aim, power, color, on/off. Giving power turns on Photometric
        Mode when it is off (lumens do nothing without it)."""
        return await call("light_set", _clean(light=light, position=position, look_at=look_at, rotation=rotation,
                                              power=power, color=color, spread_angle=spread_angle, on=on,
                                              label=label, properties=properties))

    @mcp.tool(annotations=CHANGES_SCENE)
    async def environment_set(
        mode: Annotated[Literal["dome_and_scene", "dome_only", "sun_sky", "scene_only"] | None,
                        Field(description="scene_only turns the dome off so only scene lights count.")] = None,
        intensity: Annotated[float | None, Field(ge=0, description="Dome strength, 1 = default.")] = None,
        hdri: Annotated[str | None, Field(description="Absolute path of an .hdr/.exr image; \"\" removes it.")] = None,
        rotation: Annotated[float | None, Field(description="Dome rotation, degrees.")] = None,
        draw_dome: Annotated[bool | None, Field(description="Show the HDRI as the background.")] = None,
    ) -> dict:
        """Sets the Iray environment (dome light, HDRI, sun-sky). Without arguments it reports it."""
        return await call("environment_set", _clean(mode=mode, intensity=intensity,
                                                    hdri=_abs(hdri) if hdri else hdri, rotation=rotation,
                                                    draw_dome=draw_dome))

    # ------------------------------------------------------ materials ----
    @mcp.tool(annotations=READ_ONLY)
    async def material_list(
        node: Annotated[str, Field(description="Label of a figure, clothing, hair or prop.")],
        surfaces: Annotated[list[str] | None, Field(description="Only these surfaces.")] = None,
        all_properties: Annotated[bool, Field(description="Every property, not only the main ones (long).")] = False,
        query: Annotated[str | None, Field(description="Only properties whose label contains this.")] = None,
    ) -> dict:
        """Lists the surfaces of a node with their shader and main values (color, roughness, maps...)."""
        return await call("material_list", _clean(node=node, surfaces=surfaces, all_properties=all_properties,
                                                  query=query))

    @mcp.tool(annotations=CHANGES_SCENE)
    async def material_set(
        node: Annotated[str, Field(description="Node label.")],
        properties: Annotated[dict[str, Any], Field(description="{property label: value}: number, bool, color "
                                                                "[r,g,b] 0..1 or \"#rrggbb\", option name, or "
                                                                "{\"map\": \"/abs/image.png\" or null}.")],
        surfaces: Annotated[list[str] | None, Field(description="Surfaces to change; omit for all.")] = None,
    ) -> dict:
        """Changes material properties, e.g. {"Base Color": "#802020", "Glossy Roughness": 0.3}."""
        return await call("material_set", _clean(node=node, surfaces=surfaces, properties=_maps_to_abs(properties)))

    # -------------------------------------------------------- render -----
    @mcp.tool(annotations=CHANGES_SCENE)
    async def render_settings(
        width: Annotated[int | None, Field(ge=16, le=16384)] = None,
        height: Annotated[int | None, Field(ge=16, le=16384)] = None,
        max_samples: Annotated[int | None, Field(ge=1)] = None,
        max_time: Annotated[float | None, Field(ge=1, description="Seconds.")] = None,
        quality: Annotated[float | None, Field(gt=0, description="Iray Rendering Quality, 1 = default.")] = None,
        exposure: Annotated[float | None, Field(ge=-10, le=25, description="Iray Exposure Value (EV). 13 (the "
                                                                          "default) suits daylight; lit "
                                                                          "interiors need about 7 to 9, night "
                                                                          "scenes less. Lower = brighter.")] = None,
        properties: Annotated[dict[str, Any] | None, Field(description="{label: value} other render "
                                                                       "settings.")] = None,
    ) -> dict:
        """Reads the render settings (renderer, size, limits, exposure) and changes the ones given.
        exposure (or "Exposure Value" in properties) is turned into the Shutter Speed Iray really uses,
        keeping F/Stop and Film ISO; changing those three keeps Exposure Value in step."""
        if any(v is not None for v in (width, height, max_samples, max_time, quality, exposure, properties)):
            job_store.ensure_idle("render_settings")
        return await call("render_settings", _clean(width=width, height=height, max_samples=max_samples,
                                                    max_time=max_time, quality=quality, exposure=exposure,
                                                    properties=properties))

    @mcp.tool(annotations=CHANGES_SCENE, structured_output=False)
    async def render(
        camera: Annotated[str | None, Field(description="Camera label; default is the active one.")] = None,
        width: Annotated[int | None, Field(ge=16, le=16384)] = None,
        height: Annotated[int | None, Field(ge=16, le=16384)] = None,
        max_samples: Annotated[int | None, Field(ge=1)] = None,
        max_time: Annotated[float | None, Field(ge=1, description="Stop after this many seconds.")] = None,
        quality: Annotated[float | None, Field(gt=0)] = None,
        out_path: Annotated[str | None, Field(description="Absolute .png or .jpg path; default "
                                                          "~/.daz3d-mcp/renders/.")] = None,
        overwrite: bool = False,
        preview_size: Annotated[int, Field(ge=64, le=4096)] = 1024,
        frame: Annotated[int | None, Field(ge=0, description="Timeline frame to render; default the "
                                                             "current one.")] = None,
        cull: Annotated[bool, Field(description="Leave out what this camera cannot see (render_cull) for "
                                                "this render only; everything is put back after.")] = False,
        cull_keep: Annotated[list[str] | None, Field(description="With cull: labels never to leave out.")] = None,
    ) -> list:
        """Renders the scene with the current renderer (Iray), waits until it is done and returns the
        image. Set max_time or max_samples so a test render does not run for long."""
        job_store.ensure_idle("render")
        settings = get_client().settings
        if out_path:
            out = Path(_abs(out_path))
            if out.suffix.lower() not in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"):
                out = out.with_name(out.name + ".png")
            if out.exists() and not overwrite:
                raise ToolError(f"{out} already exists. Pass overwrite=true or another path.")
        else:
            folder = Path(settings.render_dir).expanduser() if settings.render_dir else config_dir() / "renders"
            folder.mkdir(parents=True, exist_ok=True)
            out = folder / f"render-{time.strftime('%Y%m%d-%H%M%S')}.png"
        captures = config_dir() / "captures"
        captures.mkdir(parents=True, exist_ok=True)
        preview = captures / f"render-preview-{int(time.time() * 1000)}.png"
        kept = await checkpoints.before_risky("render")
        if cull and (width or height):  # the framing the cull tests depends on the aspect ratio
            await call("render_settings", _clean(width=width, height=height))
        frames = [frame] if frame is not None else None
        async with culls.during(cull, cull_tools.cull_args(camera, frames, cull_keep)) as culled:
            result = await call("render", _clean(out_path=out.as_posix(), preview_path=preview.as_posix(),
                                                 preview_size=preview_size, camera=camera, width=width,
                                                 height=height, max_samples=max_samples, max_time=max_time,
                                                 quality=quality, frame=frame, overwrite=overwrite or None),
                                timeout=settings.render_timeout)
        if culled:
            result["cull"] = cull_tools.summary(culled)
        if kept:
            result["checkpoint"] = kept
        content: list = []
        shown = Path(result["preview"]) if result.get("preview") else Path(result["path"])
        if shown.is_file() and shown.stat().st_size <= PREVIEW_MAX_BYTES:
            fmt = "jpeg" if shown.suffix.lower() in (".jpg", ".jpeg") else "png"
            if shown.suffix.lower() in (".png", ".jpg", ".jpeg"):
                content.append(Image(data=shown.read_bytes(), format=fmt))
        content.append(json.dumps(result))
        return content

    async def require_cameras(cameras: list[str]) -> None:
        info = await call("scene_info", {"max_nodes": 100000, "include_hidden": True})
        found: set[str] = set()
        labels: list[str] = []
        for node in info.get("nodes") or []:
            if isinstance(node, dict) and node.get("type") == "camera":
                labels.append(str(node.get("label")))
                found.update(str(node.get(k)).lower() for k in ("label", "ref", "path") if node.get(k))
        missing = [c for c in cameras if c.lower() not in found]
        if missing:
            raise ToolError(f"No camera {', '.join(missing)} in the scene. Cameras: {', '.join(labels) or 'none'}.")

    @mcp.tool(annotations=CHANGES_SCENE, structured_output=False, description=(
        "Renders the whole animation (or a frame range) with Iray, one image per frame, and joins them into a "
        "video: WebM (VP9, what Ren'Py plays), MP4 or GIF. Waits until it is done. cameras renders the same "
        "animation from each camera in turn, each in its own subfolder with its own video. loop=\"cycle\" leaves "
        "out end_frame because it repeats start_frame (close the loop first with anim_loop_close; it refuses a "
        "range whose ends do not match); loop=\"pingpong\" plays the frames forward and then back, a loop "
        "without closing it. side_mask (WebM) puts the transparency of frames rendered without a background in "
        "a right half, for Ren'Py's Movie(side_mask=True). It takes about frames x cameras x max_time: render a "
        "short range or a few frames (step) first, and ask the user before a long render."))
    async def render_animation(
        ctx: Context,
        camera: Annotated[str | None, Field(description="Camera label; default is the active one.")] = None,
        cameras: Annotated[list[str] | None, Field(min_length=1, max_length=12,
                                                   description="Render the same frames from each of these "
                                                               "cameras, one after the other, into "
                                                               "<out_dir>/<camera>/ with a video each. Use "
                                                               "instead of camera.")] = None,
        start_frame: Annotated[int | None, Field(ge=0, description="Default: start of the timeline range.")] = None,
        end_frame: Annotated[int | None, Field(ge=0, description="Default: end of the timeline range.")] = None,
        step: Annotated[int, Field(ge=1, le=100, description="Render every n-th frame (2 = half the frames).")] = 1,
        width: Annotated[int | None, Field(ge=16, le=16384)] = None,
        height: Annotated[int | None, Field(ge=16, le=16384)] = None,
        max_samples: Annotated[int | None, Field(ge=1, description="Per frame.")] = None,
        max_time: Annotated[float | None, Field(ge=1, description="Seconds per frame. Set it: the total "
                                                                  "is about frames x max_time.")] = None,
        quality: Annotated[float | None, Field(gt=0)] = None,
        out_dir: Annotated[str | None, Field(description="Absolute folder for the frames and the video; "
                                                         "default a new folder in ~/.daz3d-mcp/renders/.")] = None,
        name: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$",
                                   description="File name start: <name>_0000.png ...")] = "frame",
        image_format: Literal["png", "jpg"] = "png",
        video_format: Annotated[Literal["webm", "mp4", "gif", "none"],
                                Field(description="Also join the frames into a video (needs ffmpeg; Daz Studio "
                                                  "ships one). webm is VP9, the format for Ren'Py, which cannot "
                                                  "play MP4 (H.264).")] = "mp4",
        fps: Annotated[float | None, Field(gt=0, le=240, description="Video frame rate; default timeline "
                                                                     "fps / step.")] = None,
        loop: Annotated[Literal["none", "cycle", "pingpong"],
                        Field(description="cycle: end_frame is the same pose as start_frame, so it is not "
                                          "rendered and the video loops without a repeated frame. pingpong: "
                                          "forward then backward.")] = "none",
        video_crf: Annotated[int | None, Field(ge=0, le=63, description="Video quality, lower is better and "
                                                                        "bigger; default 30 for WebM, 18 for "
                                                                        "MP4.")] = None,
        side_mask: Annotated[bool, Field(description="WebM from PNG frames with transparency: color on the left "
                                                     "half, transparency on the right, for Ren'Py "
                                                     "Movie(side_mask=True).")] = False,
        resume: Annotated[bool, Field(description="Keep the frames this tool already rendered in out_dir for "
                                                  "the same saved scene, camera and settings, and render the "
                                                  "missing, broken or out-of-date ones (to continue a stopped "
                                                  "render).")] = True,
        previews: Annotated[int, Field(ge=0, le=6, description="Frames to return as images (per camera, at "
                                                               "most 12 in all).")] = 3,
        preview_size: Annotated[int, Field(ge=64, le=2048)] = 512,
        cull: Annotated[bool, Field(description="Leave out what the camera sees at none of the frames "
                                                "(render_cull, tested on up to 12 of them); put back after.")
                        ] = False,
        cull_keep: Annotated[list[str] | None, Field(description="With cull: labels never to leave out.")] = None,
    ) -> list:
        if camera and cameras:
            raise ToolError("Give camera or cameras, not both.")
        if cameras and len({c.lower() for c in cameras}) != len(cameras):
            raise ToolError("cameras lists the same camera twice.")
        if side_mask and video_format != "webm":
            raise ToolError("side_mask needs video_format=\"webm\".")
        if side_mask and image_format != "png":
            raise ToolError("side_mask needs PNG frames: JPEG has no transparency.")
        settings = get_client().settings
        tl = await call("anim_timeline", {"list_animated": False})
        tl_fps = float(tl.get("fps") or 30)
        a = int(tl["start_frame"]) if start_frame is None else start_frame
        b = int(tl["end_frame"]) if end_frame is None else end_frame
        if b < a:
            raise ToolError(f"end_frame ({b}) is before start_frame ({a}).")
        frames = animation_frames(a, b, step, loop)
        if loop == "cycle":
            message = loop_tools.seam_message(await loop_tools.seam_report(call, a, b), a, b)
            if message:
                raise ToolError(message)
        sequence = loop_sequence(frames, loop)
        if out_dir:
            folder = Path(_abs(out_dir))
        else:
            base = Path(settings.render_dir).expanduser() if settings.render_dir else config_dir() / "renders"
            folder = base / f"anim-{time.strftime('%Y%m%d-%H%M%S')}"
        if cameras:
            await require_cameras(cameras)
            targets: list[tuple[str | None, Path]] = [(c, folder / sub)
                                                      for c, sub in zip(cameras, camera_folders(cameras), strict=True)]
        else:
            targets = [(camera, folder)]
        ext = "." + image_format
        plans = [(cam, sub, {f: sub / f"{name}_{f:04d}{ext}" for f in frames}) for cam, sub in targets]
        if not resume:
            taken = [p for _, _, files in plans for p in files.values() if p.exists()]
            if taken:
                raise ToolError(f"{len(taken)} frames already exist in {folder}. Pass resume=true to keep "
                                "them, or another out_dir.")
        for _, sub, _ in plans:
            sub.mkdir(parents=True, exist_ok=True)

        kept = await checkpoints.before_risky("render_animation")
        total = len(frames) * len(plans)
        with job_store.running("render_animation", folder, total,
                               {"out_dir": folder.as_posix(), "cameras": len(plans)}) as job:
            used = await call("render_settings", _clean(width=width, height=height, max_samples=max_samples,
                                                        max_time=max_time, quality=quality, ensure_tonemapper=True))
            scene = (await call("scene_info", {"max_nodes": 1, "include_hidden": False})).get("scene") or {}
            revision = render_outputs.scene_revision(scene.get("filename"))
            work: list[CameraWork] = []
            for cam, sub, files in plans:
                signature = render_outputs.fingerprint({
                    "tool": "render_animation",
                    "scene": revision,
                    "camera": cam or scene.get("viewport_camera"),
                    "settings": render_outputs.settings_key(used),
                })
                outputs = render_outputs.RenderManifest(sub)
                states = {f: outputs.status(files[f], signature=signature) for f in frames}
                work.append(CameraWork(cam, sub, files, signature, outputs,
                                       [f for f in frames if states[f] != render_outputs.DONE], states))
            to_render = sum(len(w.todo) for w in work)
            done_before = total - to_render
            job.update(done=done_before, to_render=to_render)
            rendered = 0
            stopped = False

            n_prev = min(previews, len(frames), MAX_ANIMATION_PREVIEWS // len(plans)) if previews else 0
            n_prev = max(n_prev, 1) if previews else 0
            preview_frames = sorted({frames[round(i * (len(frames) - 1) / max(n_prev - 1, 1))]
                                     for i in range(n_prev)})
            captures = config_dir() / "captures"
            captures.mkdir(parents=True, exist_ok=True)

            started = time.time()
            seconds: list[float] = []
            cull_frames = cull_tools.sample_frames(frames[0], frames[-1], cull_tools.MAX_SAMPLED_FRAMES) \
                if len(frames) > 1 else frames
            for w in work:
                if stopped:
                    break
                async with culls.during(cull and bool(w.todo),
                                        cull_tools.cull_args(w.camera, cull_frames, cull_keep)) as culled:
                    for f in w.todo:
                        if job.stop_requested():
                            stopped = True
                            break
                        job.update(current={"frame": f, "camera": w.camera} if cameras else {"frame": f})
                        target = w.files[f]
                        args = _clean(out_path=target.as_posix(), camera=w.camera, frame=f,
                                      overwrite=True if target.exists() else None)
                        if f in preview_frames:
                            pv = captures / f"anim-preview-{int(time.time() * 1000)}-{f}.png"
                            args.update(preview_path=pv.as_posix(), preview_size=preview_size)
                        where = f" ({w.camera})" if cameras else ""
                        try:
                            res = await call("render", args, timeout=settings.render_timeout)
                        except ToolError as exc:
                            w.outputs.forget(target)
                            done = done_before + rendered
                            raise ToolError(f"Frame {f}{where} failed: {exc} {done} of {total} frames are in "
                                            f"{folder}; call render_animation again with this out_dir to "
                                            "continue.") from exc
                        problem = render_outputs.image_problem(target)
                        if problem is not None:
                            w.outputs.forget(target)
                            done = done_before + rendered
                            raise ToolError(f"Frame {f}{where} failed: Daz Studio reported it done but {target.name} "
                                            f"is {problem}. {done} of {total} frames are in {folder}; call "
                                            "render_animation again with this out_dir to continue.")
                        w.camera_used = res.get("camera") or w.camera_used
                        w.outputs.record(target, signature=w.signature, frame=f, camera=w.camera_used)
                        rendered += 1
                        w.rendered += 1
                        job.update(done=done_before + rendered, rendered=rendered, current=None)
                        seconds.append(float(res.get("seconds") or 0))
                        if res.get("preview"):
                            w.previews[f] = Path(res["preview"])
                        try:
                            await ctx.report_progress(rendered, to_render,
                                                      f"job {job.id}: frame {f}{where} ({rendered}/{to_render})")
                        except Exception:
                            pass
                if culled:
                    w.cull = cull_tools.summary(culled)

            result: dict[str, object] = {
                "job_id": job.id,
                "folder": folder.as_posix(),
                "frames": len(frames),
                "first_frame": frames[0],
                "last_frame": frames[-1],
                "step": step,
                "loop": loop,
                "rendered": rendered,
                "kept": done_before,
                "seconds": round(time.time() - started, 1),
                "seconds_per_frame": round(sum(seconds) / len(seconds), 1) if seconds else None,
                "settings": used,
            }
            if loop == "cycle":
                result["repeats_start_frame"] = b
            if kept:
                result["checkpoint"] = kept
            ffmpeg = video.find_ffmpeg(settings.extra.get("ffmpeg")) if video_format != "none" and not stopped \
                else None
            vfps = fps or tl_fps / step
            per_camera: list[dict[str, object]] = []
            for w in work:
                entry: dict[str, object] = {
                    "camera": w.camera_used,
                    "folder": w.folder.as_posix(),
                    "rendered": w.rendered,
                    "kept": len(frames) - len(w.todo),
                    "redone_broken": sum(1 for f in w.todo if w.states[f] == render_outputs.BROKEN),
                    "redone_out_of_date": sum(1 for f in w.todo if w.states[f] == render_outputs.STALE),
                    "manifest": w.outputs.path.as_posix(),
                    "files": f"{name}_####{ext}",
                    "video": None,
                }
                if w.cull:
                    entry["cull"] = w.cull
                if video_format != "none" and not stopped:
                    if not ffmpeg:
                        entry["video_error"] = ("No ffmpeg found (looked on PATH and in the Daz Studio folder). "
                                                "Install ffmpeg or set \"ffmpeg\" in ~/.daz3d-mcp/settings.json.")
                    else:
                        out = w.folder / f"{name}.{video_format}"
                        clip = [w.files[f] for f in sequence]
                        try:
                            await anyio.to_thread.run_sync(
                                partial(video.encode, ffmpeg, clip, out, vfps, video_format, crf=video_crf,
                                        side_mask=side_mask))
                            entry["video"] = out.as_posix()
                            entry["video_codec"] = video.codec_of(ffmpeg, video_format)
                            entry["video_fps"] = round(vfps, 3)
                            entry["video_frames"] = len(clip)
                            entry["video_seconds"] = round(len(clip) / vfps, 2)
                            if side_mask:
                                entry["renpy"] = f"Movie(play=\"{out.name}\", side_mask=True)"
                        except video.VideoError as exc:
                            entry["video_error"] = str(exc)
                per_camera.append(entry)
            if cameras:
                result["cameras"] = per_camera
            else:
                result.update(per_camera[0])
                result["folder"] = folder.as_posix()
            if stopped:
                result["stopped"] = True
                result["remaining"] = to_render - rendered
                result["note"] = (f"Stopped by render_job_stop after {rendered} new frames; no video was made. Call "
                                  "render_animation again with this out_dir to render the rest.")
                job.finish(jobs.STOPPED, rendered=rendered, remaining=to_render - rendered)

            content: list = []
            for w in work:
                for f in preview_frames:
                    shown = w.previews.get(f) or w.files[f]
                    suffix = shown.suffix.lower()
                    if shown.is_file() and shown.stat().st_size <= PREVIEW_MAX_BYTES and \
                            suffix in (".png", ".jpg", ".jpeg"):
                        content.append(f"frame {f} ({w.camera_used})" if cameras else f"frame {f}")
                        content.append(Image(data=shown.read_bytes(), format="png" if suffix == ".png" else "jpeg"))
            content.append(json.dumps(result))
            return content

    @mcp.tool(annotations=CHANGES_SCENE, structured_output=False)
    async def render_shots(
        ctx: Context,
        beats: Annotated[list[Beat], Field(min_length=1, max_length=200,
                                           description="The conversation in order, one beat per image.")],
        camera: Annotated[str, Field(description="Camera every beat uses (created if missing).")] = "Shot",
        width: Annotated[int | None, Field(ge=16, le=16384)] = None,
        height: Annotated[int | None, Field(ge=16, le=16384)] = None,
        max_samples: Annotated[int | None, Field(ge=1, description="Per image.")] = None,
        max_time: Annotated[float | None, Field(ge=1, description="Seconds per image. Set it: the total is "
                                                                  "about beats x max_time.")] = None,
        quality: Annotated[float | None, Field(gt=0)] = None,
        out_dir: Annotated[str | None, Field(description="Absolute folder; default a new folder in "
                                                         "~/.daz3d-mcp/renders/.")] = None,
        image_format: Literal["png", "jpg"] = "png",
        resume: Annotated[bool, Field(description="Keep the images this tool already rendered in out_dir "
                                                  "for the same saved scene, settings, beat and framing, and "
                                                  "render the missing, broken or out-of-date ones (faces, gazes "
                                                  "and cameras are still set).")] = True,
        only: Annotated[list[int] | None, Field(description="Render just these beat numbers (1-based), e.g. "
                                                            "to redo one; the others still set their faces "
                                                            "so the state carries over.")] = None,
        previews: Annotated[int, Field(ge=0, le=12, description="Images to return.")] = 6,
        preview_size: Annotated[int, Field(ge=64, le=2048)] = 384,
        cull: Annotated[bool, Field(description="For each beat, leave out what its camera cannot see "
                                                "(render_cull); put back after each image.")] = False,
        cull_keep: Annotated[list[str] | None, Field(description="With cull: labels never to leave out.")] = None,
    ) -> list:
        """Renders a dialogue scene as a series of shots for a visual novel: for each beat it sets the
        faces and gazes, frames the camera (camera_shot) and renders, into NN_<name> images plus a
        shots.json listing every beat, its line and its camera. Waits until all are done; it takes
        about beats x max_time, so render a few beats first and ask the user before a long run."""
        settings = get_client().settings
        if out_dir:
            folder = Path(_abs(out_dir))
        else:
            base = Path(settings.render_dir).expanduser() if settings.render_dir else config_dir() / "renders"
            folder = base / f"shots-{time.strftime('%Y%m%d-%H%M%S')}"
        n_beats = len(beats)
        wanted = set(only) if only else set(range(1, n_beats + 1))
        bad = sorted(n for n in wanted if n < 1 or n > n_beats)
        if bad:
            raise ToolError(f"only has beat numbers outside 1..{n_beats}: {bad}.")
        names = [b.name for b in beats]
        if len(set(names)) != len(names):
            raise ToolError("Every beat needs its own name.")
        folder.mkdir(parents=True, exist_ok=True)
        ext = "." + image_format
        files = [folder / f"{i + 1:02d}_{b.name}{ext}" for i, b in enumerate(beats)]
        if not resume:
            taken = [p.name for i, p in enumerate(files) if i + 1 in wanted and p.exists()]
            if taken:
                raise ToolError(f"{len(taken)} images already exist in {folder} ({taken[0]}...). Pass "
                                "resume=true to keep them, or another out_dir.")

        kept = await checkpoints.before_risky("render_shots")
        with job_store.running("render_shots", folder, len(wanted), {"out_dir": folder.as_posix()}) as job:
            used = await call("render_settings", _clean(width=width, height=height, max_samples=max_samples,
                                                        max_time=max_time, quality=quality, ensure_tonemapper=True))
            captures = config_dir() / "captures"
            captures.mkdir(parents=True, exist_ok=True)
            scene = (await call("scene_info", {"max_nodes": 1, "include_hidden": False})).get("scene") or {}
            shared = {"tool": "render_shots", "camera": camera,
                      "scene": render_outputs.scene_revision(scene.get("filename")),
                      "settings": render_outputs.settings_key(used)}
            outputs = render_outputs.RenderManifest(folder)
            specs: list[str] = []
            face_state: dict[str, object] = {}
            gaze_state: dict[str, object] = {}
            for b in beats:
                face_state.update({fig: spec.model_dump() if isinstance(spec, BaseModel) else spec
                                   for fig, spec in (b.faces or {}).items()})
                gaze_state.update({fig: spec.model_dump() if isinstance(spec, BaseModel) else spec
                                   for fig, spec in (b.gaze or {}).items()})
                shot = b.model_dump(exclude={"name", "line", "faces", "gaze"})
                specs.append(render_outputs.fingerprint({**shared, "shot": shot, "faces": dict(face_state),
                                                         "gaze": dict(gaze_state)}))
            states = {i: outputs.status(files[i], spec=specs[i]) for i in range(n_beats) if i + 1 in wanted}
            todo = [i for i, state in states.items() if state != render_outputs.DONE]
            redone = {render_outputs.BROKEN: 0, render_outputs.STALE: 0}
            show = set(todo[:previews])
            shown: dict[int, Path] = {}
            manifest: list[dict[str, Any]] = []
            warnings: list[str] = []
            started = time.time()
            rendered = 0
            stopped = False
            job.update(done=len(wanted) - len(todo), to_render=len(todo))

            def target_of(spec: Any) -> Any:
                return spec.target if isinstance(spec, GazeSpec) else spec

            async def look(n: int, fig: str, spec: Any) -> None:
                g = spec if isinstance(spec, GazeSpec) else GazeSpec(target=spec)
                target = camera if g.target == "camera" else g.target
                res = await call("eyes_look_at", {"figure": fig, "target": target, "head": g.head, "eyes": "both"})
                if res.get("limited"):
                    warnings.append(f"beat {n}: {fig}'s eyes could not reach {g.target}; give it head 0.3-0.6.")

            for i, b in enumerate(beats):
                n = i + 1
                if job.stop_requested():
                    stopped = True
                    break
                for fig, spec in (b.faces or {}).items():
                    f = spec if isinstance(spec, FaceSpec) else FaceSpec(expression=spec)
                    await call("face_expression", _clean(figure=fig, expression=f.expression, strength=f.strength,
                                                         values=f.values))
                gaze = b.gaze or {}
                for fig, spec in gaze.items():  # people first: a head turn moves the eyes the camera frames
                    if target_of(spec) != "camera":
                        await look(n, fig, spec)
                cam = await call("camera_shot", _clean(subject=b.subject, shot=b.shot, partner=b.partner, side=b.side,
                                                       angle=b.angle, height=b.height, focal_length=b.focal_length,
                                                       lead_room=b.lead_room, max_distance=b.max_distance,
                                                       camera=camera, make_active=True))
                for fig, spec in gaze.items():
                    if target_of(spec) == "camera":
                        await look(n, fig, spec)
                if cam.get("blocked_by"):
                    warnings.append(f"beat {n} ({b.name}): {', '.join(cam['blocked_by'])} in front of "
                                    f"{b.subject}'s face.")
                entry: dict[str, Any] = {
                    "beat": n, "name": b.name, "file": files[i].name, "subject": b.subject, "partner": b.partner,
                    "shot": b.shot, "looks": cam.get("looks"), "line": b.line,
                    "camera": {k: cam.get(k) for k in ("position", "rotation", "focal_length", "looking_at")},
                }
                framing = render_outputs.fingerprint(entry["camera"])
                state = states.get(i)
                if state == render_outputs.DONE:
                    state = outputs.status(files[i], spec=specs[i], framing=framing)
                if state is not None and state != render_outputs.DONE:
                    if state in redone:
                        redone[state] += 1
                    args = _clean(out_path=files[i].as_posix(), camera=camera,
                                  overwrite=True if files[i].exists() else None)
                    if i in show:
                        pv = captures / f"shot-preview-{int(time.time() * 1000)}-{n}.png"
                        args.update(preview_path=pv.as_posix(), preview_size=preview_size)
                    job.update(current={"beat": n, "name": b.name})
                    try:
                        async with culls.during(cull, cull_tools.cull_args(camera, None, cull_keep)) as culled:
                            res = await call("render", args, timeout=settings.render_timeout)
                    except ToolError as exc:
                        outputs.forget(files[i])
                        raise ToolError(f"Beat {n} ({b.name}) failed: {exc} {rendered} new images are in "
                                        f"{folder}; call render_shots again with this out_dir to continue.") from exc
                    problem = render_outputs.image_problem(files[i])
                    if problem is not None:
                        outputs.forget(files[i])
                        raise ToolError(f"Beat {n} ({b.name}) failed: Daz Studio reported it done but "
                                        f"{files[i].name} is {problem}. {rendered} new images are in {folder}; "
                                        "call render_shots again with this out_dir to continue.")
                    outputs.record(files[i], spec=specs[i], framing=framing, beat=n, name=b.name)
                    if culled:
                        entry["cull"] = {"hidden": len(culled.get("hidden", [])),
                                         "facets_saved_percent": (culled.get("savings") or {}).get("percent")}
                        warnings.extend(f"beat {n}: {w}" for w in culled.get("warnings", []) if w not in warnings)
                    rendered += 1
                    if res.get("preview"):
                        shown[i] = Path(res["preview"])
                    entry["seconds"] = res.get("seconds")
                    job.update(done=min(len(wanted), len(wanted) - len(todo) + rendered), rendered=rendered,
                               current=None)
                    try:
                        total = max(len(todo), rendered)
                        await ctx.report_progress(rendered, total,
                                                  f"job {job.id}: beat {n} {b.name} ({rendered}/{total})")
                    except Exception:
                        pass
                entry["exists"] = files[i].exists()
                manifest.append(entry)

            manifest_path = folder / "shots.json"
            remaining = sum(1 for e in manifest if e["beat"] in wanted and not e["exists"])
            remaining += sum(1 for k in range(len(manifest), n_beats) if k + 1 in wanted)
            if not stopped:
                manifest_path.write_text(json.dumps({"camera": camera, "settings": used, "beats": manifest},
                                                    indent=2, ensure_ascii=False), encoding="utf-8")
            result: dict[str, Any] = {
                "job_id": job.id,
                "folder": folder.as_posix(),
                "beats": n_beats,
                "rendered": rendered,
                "kept": len(wanted) - rendered - remaining,
                "redone_broken": redone[render_outputs.BROKEN],
                "redone_out_of_date": redone[render_outputs.STALE],
                "manifest": manifest_path.as_posix(),
                "render_manifest": outputs.path.as_posix(),
                "looks": [f"{e['beat']} {e['subject']}: {e['looks']}" for e in manifest],
                "seconds": round(time.time() - started, 1),
                "settings": used,
            }
            if warnings:
                result["warnings"] = warnings
            if kept:
                result["checkpoint"] = kept
            if stopped:
                result["stopped"] = True
                result["remaining"] = remaining
                result["manifest"] = manifest_path.as_posix() if manifest_path.exists() else None
                result["note"] = (f"Stopped by render_job_stop after {rendered} new images; shots.json was not "
                                  "rewritten. Call render_shots again with this out_dir to render the rest.")
                job.finish(jobs.STOPPED, rendered=rendered, remaining=remaining)
            content: list = []
            for i in sorted(shown):
                p = shown[i]
                suffix = p.suffix.lower()
                if p.is_file() and p.stat().st_size <= PREVIEW_MAX_BYTES and suffix in (".png", ".jpg", ".jpeg"):
                    content.append(f"beat {i + 1} {beats[i].name}")
                    content.append(Image(data=p.read_bytes(), format="png" if suffix == ".png" else "jpeg"))
            content.append(json.dumps(result, ensure_ascii=False))
            return content

    async def resolve_pose(path: str) -> str:
        idx = await index()
        resolved = idx.resolve(path)
        if resolved is None:
            raise ToolError(f"Pose preset not found: {path}. content_search(kind=\"pose\") finds them.")
        kind = await anyio.to_thread.run_sync(lambda: idx.kind_for(resolved))
        if kind != "pose":
            raise ToolError(f"{path} is a {kind} file, not a pose preset.")
        return resolved.as_posix()

    sprite_tools.register(mcp, call, get_client, resolve_pose, checkpoints, job_store)

    return forget
