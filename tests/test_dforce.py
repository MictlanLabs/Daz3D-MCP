from __future__ import annotations

import json

import anyio
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolRequest, CallToolRequestParams

from daz3d_mcp import dforce_tools
from daz3d_mcp.client import DazClient
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings

G9 = "People/Genesis 9/Genesis 9.duf"


def request(server, tool, **args):
    async def go():
        return await server._mcp_server.request_handlers[CallToolRequest](
            CallToolRequest(method="tools/call", params=CallToolRequestParams(name=tool, arguments=args)))
    return anyio.run(go).root


def call(server, tool, **args):
    result = request(server, tool, **args)
    texts = [c.text for c in result.content if c.type == "text"]
    assert not result.isError, texts
    return json.loads(texts[-1])


def failure(server, tool, **args) -> tuple[str | None, str]:
    result = request(server, tool, **args)
    assert result.isError, result.content
    error = (result.structuredContent or {}).get("error", {})
    return error.get("code"), result.content[0].text


def read_state(bridge) -> dict:
    return json.loads(bridge.state.read_text())


def write_state(bridge, state: dict) -> None:
    bridge.state.write_text(json.dumps(state))


def node(state: dict, label: str) -> dict:
    return next(n for n in state["nodes"] if n["label"] == label)


def add_node(bridge, label: str, fitted_to: str | None = "Genesis 9", surfaces: tuple[str, ...] = (),
             cls: str = "DzFigure", **extra) -> None:
    state = read_state(bridge)
    target = node(state, fitted_to)["id"] if fitted_to else None
    node_id = state["nextId"]
    state["nextId"] = node_id + 1
    materials = [{"name": s, "label": s, "shader": "Iray Uber", "props": {}} for s in surfaces]
    data = {"id": node_id, "class": cls, "label": label, "name": label.replace(" ", ""), "parent": target,
            "fitted_to": target, "position": [0, 0, 0], "rotation": [0, 0, 0], "geometry": True,
            "bbox_local": [[-20, 60, -15], [20, 150, 15]]}
    if materials:
        data["materials"] = materials
    data.update(extra)
    state["nodes"].append(data)
    write_state(bridge, state)


def set_state(bridge, **values) -> None:
    state = read_state(bridge)
    state.update(values)
    write_state(bridge, state)


def memorize(bridge, bone: str, rotation: list[float]) -> None:
    state = read_state(bridge)
    fig = node(state, "Genesis 9")["id"]
    target = next(n for n in state["nodes"] if n.get("skel") == fig and n.get("name") == bone)
    target["memorized"] = {"rotation": rotation}
    write_state(bridge, state)


def last_run(bridge) -> dict:
    return read_state(bridge)["dforceRuns"][-1]


@pytest.fixture
def server(bridge, content_library):
    s = create_server(DazClient(Settings(transport="http")))
    call(s, "content_load", path=G9)
    add_node(bridge, "Long Dress", surfaces=("Dress", "Belt"))
    add_node(bridge, "Leggings", surfaces=("Fabric",))
    add_node(bridge, "Kin Hair", surfaces=("Hair",), sim_visible=False)
    add_node(bridge, "Bed", fitted_to=None, cls="DzNode", surfaces=("Wood",))
    return s


def test_surface_values_put_the_fabric_under_the_explicit_values():
    assert dforce_tools.surface_values(None, None) is None
    values = dforce_tools.surface_values("denim", {"*": {"density": 500}, "Belt": {"bend_stiffness": 2}})
    assert values == {"*": {"density": 500, "buckling_ratio": 0.6, "buckling_stiffness": 0.1},
                      "Belt": {"bend_stiffness": 2}}


def test_simulation_settings_from_the_arguments():
    still = dforce_tools.simulation_settings("current", "memorized", None, 1.5, None, None, None, None, None)
    assert still == {"frames": "current", "from_memorized_pose": True, "pose_transition_time": 1.5}
    anim = dforce_tools.simulation_settings([10, 70], "current", "draft", None, None, None, 0.5, None,
                                            {"Collision Mode": "good"})
    assert anim["frames"] == "custom" and anim["start_frame"] == 10 and anim["end_frame"] == 70
    assert anim["from_memorized_pose"] is False and anim["subframes"] == 4 and anim["gravity"] == 0.5
    assert anim["Collision Mode"] == "good"
    with pytest.raises(ToolError, match="start < end"):
        dforce_tools.simulation_settings([30, 30], "memorized", None, None, None, None, None, None, None)


def test_info_reports_the_engine_and_its_settings(server):
    info = call(server, "dforce_info")
    assert info["available"] is True and info["engine"] == "DzDForceEngine"
    assert info["items"] == []
    settings = info["settings"]
    assert settings["frames"] == "Current Frame" and settings["from_memorized_pose"] is True
    assert settings["pose_transition_time"] == 1 and settings["stabilization_time"] == 1
    assert settings["collision_mode"].startswith("Better") and settings["fps_multiplier"] == 2
    every = call(server, "dforce_info", all_settings=True)["all_settings"]
    frames = next(s for s in every if s["label"] == "Frames To Simulate")
    assert frames["options"][2] == "Animated (Custom)" and frames["element"] == "dForce Simulation Options"
    assert "Velocity Limit" not in {s["label"] for s in every}
    # Daz Studio 6.26 keeps the custom range in "Simulation Range" (a DzInt2Property).
    assert settings["start_frame"] == 1 and settings["end_frame"] == 30


def test_info_without_dforce(bridge, server):
    set_state(bridge, noDForce=True)
    info = call(server, "dforce_info")
    assert info["available"] is False and "simulation manager" in info["reason"]
    code, text = failure(server, "dforce_simulate")
    assert code == "dforce_unavailable"


def test_setup_adds_a_dynamic_modifier_with_fabric_values(bridge, server):
    call(server, "node_set", node="Bed", select=True)
    res = call(server, "dforce_setup", items=["Long Dress"], modifier="dynamic", fabric="silk",
               surfaces={"Belt": {"bend_stiffness": 2, "density": 300}})
    item = res["items"][0]
    assert item["done"] == ["modifier_added", "surfaces"]
    assert item["surfaces"]["changed"]["Dress"] == {"density": 150, "buckling_ratio": 0.97, "buckling_stiffness": 0.03}
    assert item["surfaces"]["changed"]["Belt"]["density"] == 300
    assert item["surfaces"]["changed"]["Belt"]["bend_stiffness"] == 2
    assert item["now"]["type"] == "dynamic" and item["now"]["fitted_to"] == "Genesis 9"
    state = read_state(bridge)
    dress = node(state, "Long Dress")
    assert dress["dforce"]["props"]["Simulation Object Type"]["value"] == 1
    assert dress["dforce"]["surfaces"]["Dress"]["Density (GSM)"]["value"] == 150
    assert node(state, "Bed")["selected"] is True and not dress.get("selected")

    info = call(server, "dforce_info", item="Long Dress")
    assert [i["item"] for i in info["items"]] == ["Long Dress"]
    belt = next(s for s in info["item"]["surfaces"] if s["surface"] == "Belt")
    assert belt["settings"]["bend_stiffness"] == 2 and belt["settings"]["self_collide"] is True
    assert info["item"]["base_shape"] == "Use Simulation Start Frame"
    assert info["item"]["memorized_pose"] == {"posed_bones": 0, "sample": []}


def test_setup_changes_the_type_freezes_and_removes(bridge, server):
    added = call(server, "dforce_setup", items=["Leggings"], modifier="dynamic_add_on")
    assert added["items"][0]["now"]["type"] == "dynamic_add_on"
    changed = call(server, "dforce_setup", items=["Leggings"], modifier="static", freeze=True)
    assert changed["items"][0]["done"] == ["modifier_changed", "frozen"]
    assert changed["items"][0]["now"]["type"] == "static" and changed["items"][0]["now"]["frozen"] is True
    same = call(server, "dforce_setup", items=["Leggings"], modifier="static")
    assert same["items"][0]["done"] == []
    hidden = call(server, "dforce_setup", items=["Leggings"], visible_in_simulation=False)
    assert hidden["items"][0]["now"]["visible_in_simulation"] is False
    removed = call(server, "dforce_setup", items=["Leggings"], modifier="none")
    assert removed["items"][0]["done"] == ["modifier_removed"] and removed["items"][0]["now"]["type"] is None
    assert "dforce" not in node(read_state(bridge), "Leggings")


def test_setup_reports_what_it_could_not_set(server):
    code, text = failure(server, "dforce_setup", items=["Leggings"], surfaces={"*": {"density": 200}})
    assert code == "no_dforce" and "modifier=" in text
    res = call(server, "dforce_setup", items=["Long Dress"], modifier="dynamic",
               surfaces={"Sleeves": {"density": 200}, "Dress": {"wrinkle_magic": 3}})
    surfaces = res["items"][0]["surfaces"]
    assert surfaces["unknown_surfaces"] == ["Sleeves"] and surfaces["not_found"] == ["wrinkle_magic"]
    assert "dforce_info" in surfaces["hint"]
    nothing = call(server, "dforce_setup", items=["Genesis 9"], freeze=True)
    assert nothing["items"][0]["not_found"] == ["freeze"]
    code, _ = failure(server, "dforce_setup", items=["Nobody"], modifier="dynamic")
    assert code == "not_found"


def test_simulate_the_whole_scene_from_the_memorized_pose(bridge, server):
    call(server, "dforce_setup", items=["Long Dress"], modifier="dynamic")
    res = call(server, "dforce_simulate")
    assert res["mode"] == "scene" and res["simulated"] == ["Long Dress"]
    assert res["colliders"] == "everything visible in the simulation"
    assert res["settings"]["frames"] == "Current Frame" and res["settings"]["from_memorized_pose"] is True
    assert res["memorized_pose"] == {"Genesis 9": {"posed_bones": 0, "sample": []}}
    assert res["warnings"] == [] and res["finished_signal"] is True
    run = last_run(bridge)
    assert run["mode"] == "scene" and run["simulated"] == ["Long Dress"]
    assert node(read_state(bridge), "Long Dress")["dforce"]["simulated"]["from_memorized"] is True


def test_simulate_only_some_items_against_their_figure_and_a_bed(bridge, server):
    call(server, "dforce_setup", items=["Long Dress", "Leggings"], modifier="dynamic")
    res = call(server, "dforce_simulate", items=["Long Dress"], colliders=["Bed"], quality="high",
               stabilization_time=2, gravity=0.8, pose_transition_time=1.5)
    assert res["mode"] == "items" and res["simulated"] == ["Long Dress"]
    assert res["colliders"] == ["Genesis 9", "Bed"]
    run = last_run(bridge)
    assert run["mode"] == "custom" and run["nodes"] == ["Long Dress", "Genesis 9", "Bed"]
    assert run["simulated"] == ["Long Dress"]
    assert run["settings"]["Subframes"] == 16 and run["settings"]["Collision Mode"].startswith("Best")
    assert run["settings"]["Stabilization Time"] == 2 and run["settings"]["Gravity"] == 0.8
    assert run["settings"]["Pose Transition Time"] == 1.5
    changed = {c["key"]: c for c in res["settings_changed"]}
    assert changed["subframes"]["before"] == 8 and changed["subframes"]["value"] == 16
    # DzDForceEngine.customSimulate runs to the end and emits no signal.
    assert res["finished"] is True and res["finished_signal"] is None

    call(server, "dforce_setup", items=["Leggings"], modifier="none")
    again = call(server, "dforce_simulate", items=["Long Dress"])
    assert again["colliders"] == ["Genesis 9", "Leggings"]


def test_simulate_an_animation(bridge, server):
    call(server, "dforce_setup", items=["Long Dress"], modifier="dynamic")
    res = call(server, "dforce_simulate", frames=[0, 60], start_pose="current")
    assert res["settings"]["frames"] == "Animated (Custom)"
    assert res["settings"]["start_frame"] == 0 and res["settings"]["end_frame"] == 60
    assert last_run(bridge)["settings"]["Simulation Range"] == [0, 60]
    assert {"key": "frame_range", "label": "Simulation Range", "before": [1, 30], "value": [0, 60]} in \
        res["settings_changed"]
    assert not [w for w in res["warnings"] if "Not found" in w]
    assert res["settings"]["from_memorized_pose"] is False
    timeline = call(server, "dforce_simulate", frames="play_range")
    assert timeline["settings"]["frames"] == "Animated (Use Timeline Play Range)"
    assert timeline["settings"]["from_memorized_pose"] is True


def test_start_from_the_zero_pose_when_the_memorized_one_is_posed(bridge, server):
    call(server, "dforce_setup", items=["Long Dress"], modifier="dynamic")
    memorize(bridge, "l_upperarm", [0, 0, 40])
    res = call(server, "dforce_simulate")
    assert res["memorized_pose"]["Genesis 9"] == {"posed_bones": 1, "sample": ["l_upperarm"]}
    assert "start_pose=\"zero\"" in res["warnings"][0]
    assert last_run(bridge)["simulated"] == ["Long Dress"]
    assert node(read_state(bridge), "Long Dress")["dforce"]["simulated"]["memorized_turned"] == 1

    zero = call(server, "dforce_simulate", start_pose="zero")
    assert zero["warnings"] == [] and zero["zero_pose"] == {"values_zeroed": 1, "restored": True}
    assert node(read_state(bridge), "Long Dress")["dforce"]["simulated"]["memorized_turned"] == 0
    bone = next(n for n in read_state(bridge)["nodes"] if n.get("name") == "l_upperarm")
    assert bone["memorized"]["rotation"] == [0, 0, 40]


def test_simulate_errors(bridge, server):
    code, text = failure(server, "dforce_simulate")
    assert code == "no_dforce_items" and "dforce_setup" in text
    code, _ = failure(server, "dforce_simulate", items=["Leggings"])
    assert code == "no_dforce"
    call(server, "dforce_setup", items=["Leggings"], modifier="static")
    code, text = failure(server, "dforce_simulate", items=["Leggings"])
    assert code == "no_dforce" and "only collides" in text
    call(server, "dforce_setup", items=["Long Dress"], modifier="dynamic", freeze=True)
    code, text = failure(server, "dforce_simulate", items=["Long Dress"])
    assert code == "not_simulated" and "frozen" in text
    code, text = failure(server, "dforce_simulate")
    assert code == "no_dforce_items" and "Long Dress" in text
    call(server, "dforce_setup", items=["Long Dress"], freeze=False)

    set_state(bridge, dforceError="OpenCL: out of resources")
    code, text = failure(server, "dforce_simulate")
    assert code == "simulation_failed" and "out of resources" in text
    set_state(bridge, dforceError=None, dforceCancel=True)
    code, text = failure(server, "dforce_simulate")
    assert code == "simulation_failed" and "stopped before the end" in text
    code, text = failure(server, "dforce_simulate", items=["Long Dress"])
    assert code == "simulation_failed"  # Cancel on the progress window, items mode
    set_state(bridge, dforceCancel=False)

    assert request(server, "dforce_simulate", frames=[10, 5]).isError
    assert request(server, "dforce_simulate", colliders=["Bed"]).isError
    code, text = failure(server, "dforce_simulate", settings={"Collision Mode": "perfect"})
    assert code == "bad_args" and "no option perfect" in text


def test_unknown_settings_are_reported(server):
    call(server, "dforce_setup", items=["Long Dress"], modifier="dynamic")
    res = call(server, "dforce_simulate", settings={"Wind Magic": 3, "Collision Iterations (Per Subframe)": 6})
    assert "Wind Magic" in res["warnings"][0]
    assert {c["label"] for c in res["settings_changed"]} >= {"Collision Iterations (Per Subframe)"}
    assert res["settings"]["collision_iterations"] == 6


def test_freeze_after_and_clear(bridge, server):
    call(server, "dforce_setup", items=["Long Dress", "Leggings"], modifier="dynamic")
    call(server, "dforce_simulate", items=["Leggings"])
    res = call(server, "dforce_simulate", items=["Long Dress"], freeze_after=True)
    assert res["frozen"] == ["Long Dress"]
    dress = node(read_state(bridge), "Long Dress")
    assert dress["dforce"]["props"]["Freeze Simulation"]["value"] is True
    assert dress["dforce"]["simulated"] is not None

    cleared = call(server, "dforce_clear", items=["Long Dress"])
    assert cleared == {"cleared": ["Long Dress"]}
    assert node(read_state(bridge), "Long Dress")["dforce"]["simulated"] is None
    # Only that item: the engine's clearSimulation would clear every item.
    assert node(read_state(bridge), "Leggings")["dforce"]["simulated"] is not None

    call(server, "dforce_setup", items=["Long Dress"], freeze=False)
    call(server, "dforce_simulate")
    assert call(server, "dforce_clear") == {"cleared": "all"}
    assert node(read_state(bridge), "Long Dress")["dforce"]["simulated"] is None
