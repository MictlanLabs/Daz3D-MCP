from __future__ import annotations

from typing import Annotated, Awaitable, Callable, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from daz3d_mcp import checkpoint_tools, jobs

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
CHANGES_SCENE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

SettingValue = float | bool | str
Call = Callable[..., Awaitable[dict[str, object]]]

Fabric = Literal["silk", "cotton", "wool", "denim", "leather"]
Quality = Literal["draft", "normal", "high"]
Modifier = Literal["dynamic", "static", "dynamic_add_on", "none"]
StartPose = Literal["memorized", "zero", "current"]

FABRICS: dict[str, dict[str, float]] = {
    "silk": {"density": 150, "buckling_ratio": 0.97, "buckling_stiffness": 0.03},
    "cotton": {"density": 180, "buckling_ratio": 0.7, "buckling_stiffness": 0.05},
    "wool": {"density": 270, "buckling_ratio": 0.55, "buckling_stiffness": 0.15},
    "denim": {"density": 400, "buckling_ratio": 0.6, "buckling_stiffness": 0.1},
    "leather": {"density": 650, "buckling_ratio": 0.55, "buckling_stiffness": 0.2},
}

QUALITY: dict[str, dict[str, SettingValue]] = {
    "draft": {"fps_multiplier": 1, "subframes": 4, "iterations": 16, "collision_iterations": 2},
    "normal": {"fps_multiplier": 2, "subframes": 8, "iterations": 32, "collision_iterations": 4,
               "collision_mode": "better"},
    "high": {"fps_multiplier": 2, "subframes": 16, "iterations": 32, "collision_iterations": 6,
             "collision_mode": "best"},
}

SURFACE_KEYS = ("dynamics_strength", "friction", "stretch_stiffness", "shear_stiffness", "bend_stiffness",
                "buckling_stiffness", "buckling_ratio", "density", "contraction_expansion_ratio", "damping",
                "collision_offset", "collision_layer", "self_collide")

FramesArg = Literal["current", "play_range"] | Annotated[list[int], Field(min_length=2, max_length=2)]

SIMULATE_MARGIN_SECONDS = 60


def surface_values(fabric: str | None,
                   surfaces: dict[str, dict[str, SettingValue]] | None) -> dict[str, dict[str, SettingValue]] | None:
    if fabric is None and not surfaces:
        return None
    out: dict[str, dict[str, SettingValue]] = {}
    if fabric is not None:
        out["*"] = dict(FABRICS[fabric])
    for name, values in (surfaces or {}).items():
        out[name] = {**out.get(name, {}), **values}
    return out


def simulation_settings(frames: str | list[int], start_pose: str, quality: str | None,
                        pose_transition_time: float | None, stabilization_time: float | None,
                        initialization_time: float | None, gravity: float | None, air_resistance: float | None,
                        extra: dict[str, SettingValue] | None) -> dict[str, SettingValue]:
    out: dict[str, SettingValue] = {}
    if isinstance(frames, list):
        start, end = frames
        if start < 0 or end <= start:
            raise ToolError(f"frames [start, end] needs 0 <= start < end (got {frames}).")
        out.update({"frames": "custom", "start_frame": start, "end_frame": end})
    else:
        out["frames"] = frames
    out["from_memorized_pose"] = start_pose != "current"
    if quality is not None:
        out.update(QUALITY[quality])
    named: dict[str, float | None] = {
        "pose_transition_time": pose_transition_time,
        "stabilization_time": stabilization_time,
        "initialization_time": initialization_time,
        "gravity": gravity,
        "air_resistance": air_resistance,
    }
    out.update({k: v for k, v in named.items() if v is not None})
    out.update(extra or {})
    return out


def register(mcp: FastMCP, call: Call, keeper: checkpoint_tools.Keeper, job_store: jobs.JobStore) -> None:

    @mcp.tool(annotations=READ_ONLY, description=(
        "Reports dForce, Daz Studio's cloth and hair simulation: whether it is available, the main simulation "
        "settings (frames to simulate, start from the memorized pose, transition, stabilization, gravity, "
        "quality, collision mode), and every item with a dForce modifier (dynamic, static or add-on, frozen, "
        "visible in the simulation, the figure it is fitted to). With item: also that item's per-surface "
        "settings and whether its figure's memorized pose is the zero pose. all_settings lists every setting "
        "with its real label and options."))
    async def dforce_info(
        item: Annotated[str | None, Field(description="An item to describe in detail.")] = None,
        all_settings: Annotated[bool, Field(description="List every simulation setting with its options.")] = False,
    ) -> dict[str, object]:
        args: dict[str, object] = {"action": "info", "all_settings": all_settings}
        if item:
            args["item"] = item
        return await call("dforce", args)

    @mcp.tool(annotations=CHANGES_SCENE, description=(
        "Prepares items for the dForce cloth simulation. modifier adds a Dynamic Surface (cloth that falls and "
        "drapes), a Static Surface (only collides) or an add-on, changes it, or removes it (none). fabric sets "
        "density and buckling on every surface as a starting point (silk, cotton, wool, denim, leather); "
        "surfaces sets any surface setting, on every surface (\"*\") or by surface label, and wins over fabric. "
        "freeze keeps a simulated result from changing in later simulations. Clothing made for dForce already "
        "has its modifier and tuned surfaces: leave those alone. Items without one may not drape well (open "
        "seams, layered parts, too few polygons)."))
    async def dforce_setup(
        items: Annotated[list[str], Field(min_length=1, description="Clothing, hair or props (labels or refs).")],
        modifier: Annotated[Modifier | None, Field(description="dynamic, static, dynamic_add_on, or none to "
                                                               "remove it.")] = None,
        fabric: Annotated[Fabric | None, Field(description="Starting values for density and buckling.")] = None,
        surfaces: Annotated[dict[str, dict[str, SettingValue]] | None,
                            Field(description="{\"*\" or surface label: {setting: value}}. Settings: " +
                                              ", ".join(SURFACE_KEYS) + ", or a label from the Surfaces "
                                              "pane.")] = None,
        freeze: Annotated[bool | None, Field(description="Freeze Simulation on the item.")] = None,
        visible_in_simulation: Annotated[bool | None, Field(description="false: dForce ignores it, also as a "
                                                                        "collider.")] = None,
    ) -> dict[str, object]:
        args: dict[str, object] = {"action": "setup", "items": items}
        values = surface_values(fabric, surfaces)
        if values is not None:
            args["surfaces"] = values
        if modifier is not None:
            args["modifier"] = modifier
        if freeze is not None:
            args["freeze"] = freeze
        if visible_in_simulation is not None:
            args["visible_in_simulation"] = visible_in_simulation
        return await call("dforce", args, timeout=180)

    @mcp.tool(annotations=CHANGES_SCENE, description=(
        "Runs the dForce simulation and waits for it, so clothing falls onto the posed body (lying down, "
        "sitting, kneeling). Default: the current frame, starting from the figure's memorized pose and moving to "
        "the current pose during pose_transition_time, then settling during stabilization_time, so the cloth "
        "never starts inside the body. start_pose=zero starts from the zero pose even when the memorized pose "
        "is another one; current starts from the pose as it is. items simulates only those items, with the "
        "figures they are fitted to and the rest of their clothing as colliders (add a bed or sofa in "
        "colliders); without items, everything in the scene with a dynamic modifier is simulated. frames "
        "play_range or [start, end] simulates an animation. freeze_after freezes the result. The open scene "
        "keeps a restore point first."))
    async def dforce_simulate(
        items: Annotated[list[str] | None, Field(description="Only these dynamic items.")] = None,
        colliders: Annotated[list[str] | None, Field(description="With items: more nodes the cloth rests on or "
                                                                 "hits (bed, sofa, floor).")] = None,
        frames: Annotated[FramesArg, Field(description="current (a still image), play_range (the timeline's "
                                                       "play range), or [start, end] frames.")] = "current",
        start_pose: Annotated[StartPose, Field(description="memorized, zero or current; see the tool "
                                                           "description.")] = "memorized",
        pose_transition_time: Annotated[float | None, Field(ge=0, le=10, description="Seconds of simulated "
                                                                                     "time to reach the pose.")] = None,
        stabilization_time: Annotated[float | None, Field(ge=0, le=10, description="Seconds of simulated time "
                                                                                   "to settle, current frame "
                                                                                   "only.")] = None,
        initialization_time: Annotated[float | None, Field(ge=0, le=10)] = None,
        quality: Annotated[Quality | None, Field(description="draft is fast for trying; high uses more "
                                                             "subframes and the best collision mode.")] = None,
        gravity: Annotated[float | None, Field(ge=-2, le=2, description="1 is normal.")] = None,
        air_resistance: Annotated[float | None, Field(ge=0, le=1)] = None,
        settings: Annotated[dict[str, SettingValue] | None,
                            Field(description="Other simulation settings by label, as dforce_info(all_settings="
                                              "true) lists them.")] = None,
        freeze_after: Annotated[bool, Field(description="Freeze the simulated items afterwards.")] = False,
        max_minutes: Annotated[float, Field(gt=0, le=240, description="Give up waiting after this long; the "
                                                                      "simulation goes on in Daz.")] = 30,
    ) -> dict[str, object]:
        if colliders and not items:
            raise ToolError("colliders needs items: without items the whole scene collides anyway.")
        job_store.ensure_idle("dforce_simulate")
        values = simulation_settings(frames, start_pose, quality, pose_transition_time, stabilization_time,
                                     initialization_time, gravity, air_resistance, settings)
        args: dict[str, object] = {"action": "simulate", "settings": values, "start_pose": start_pose,
                                   "freeze_after": freeze_after, "max_seconds": max_minutes * 60}
        if items:
            args["items"] = items
        if colliders:
            args["colliders"] = colliders
        kept = await keeper.before_risky("dforce_simulate")
        result = await call("dforce", args, timeout=max_minutes * 60 + SIMULATE_MARGIN_SECONDS)
        if kept:
            result["checkpoint"] = kept
        return result

    @mcp.tool(annotations=CHANGES_SCENE, description=(
        "Clears dForce simulation results, so the clothing goes back to its fitted shape: of the given items, "
        "or of the whole scene."))
    async def dforce_clear(
        items: Annotated[list[str] | None, Field(description="Omit to clear the whole scene.")] = None,
    ) -> dict[str, object]:
        args: dict[str, object] = {"action": "clear"}
        if items:
            args["items"] = items
        return await call("dforce", args)
