from __future__ import annotations

import json

import anyio
import pytest

from asset_fixture import write_blender_room_fbx, write_objects_fbx
from daz3d_mcp import meshes
from daz3d_mcp.client import DazClient
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings

METERS = 100.0
ROOM = {"Room": ([-2.0, 0.0, -1.5], [2.0, 2.5, 1.5], [0.0, 0.0, 0.0])}
FURNISHED = {
    "Floor": ([-2.0, 0.0, -1.5], [2.0, 0.1, 1.5], [0.0, 0.0, 0.0]),
    "Lamp": ([-0.2, 0.0, -0.2], [0.2, 1.6, 0.2], [1.5, 0.1, -1.0]),
}


@pytest.fixture
def server(bridge, content_library):
    return create_server(DazClient(Settings(transport="http")))


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)

    result = anyio.run(go)
    content = result[0] if isinstance(result, tuple) else result
    return json.loads(next(c.text for c in content if c.type == "text"))


def positions(bridge) -> dict[str, list[float]]:
    return {n["label"]: n["position"] for n in json.loads(bridge.state.read_text())["nodes"] if n.get("geometry")}


@pytest.mark.parametrize("importer, factor, was", [("ignored", 100, 4), ("twice", 0.01, 40000)])
def test_a_room_in_meters_keeps_its_size(server, tmp_path, monkeypatch, importer, factor, was):
    monkeypatch.setenv("DAZMCP_FAKE_FBX_UNIT", importer)
    room = write_objects_fbx(tmp_path / "Room.fbx", ROOM, METERS)
    res = call(server, "import_mesh", path=str(room))
    assert res["bbox"]["size"] == pytest.approx([400, 250, 300], abs=0.1)
    assert res["size_corrected"]["factor"] == factor and res["size_corrected"]["was_cm"] == was
    assert res["size_corrected"]["now_cm"] == 400
    assert res["warnings"] == [] and "suggested_scale" not in res


def test_a_converted_room_is_left_alone(server, tmp_path):
    room = write_objects_fbx(tmp_path / "Room.fbx", ROOM, METERS)
    res = call(server, "import_mesh", path=str(room))
    assert res["bbox"]["size"] == [400, 250, 300] and res["scale"] == 1
    assert "size_corrected" not in res and res["warnings"] == []


@pytest.mark.parametrize("unit_cm, side", [(0.1, 4000.0), (2.54, 157.48), (30.48, 13.1234)])
def test_other_units_are_corrected_too(server, tmp_path, monkeypatch, unit_cm, side):
    monkeypatch.setenv("DAZMCP_FAKE_FBX_UNIT", "ignored")
    path = write_objects_fbx(tmp_path / "Box.fbx", {"Box": ([0, 0, 0], [side, side / 2, side / 4], [0, 0, 0])}, unit_cm)
    res = call(server, "import_mesh", path=str(path))
    assert res["bbox"]["size"][0] == pytest.approx(400, abs=0.1)
    assert res["size_corrected"]["factor"] == pytest.approx(unit_cm)


def test_separate_objects_keep_their_layout(server, bridge, tmp_path, monkeypatch):
    monkeypatch.setenv("DAZMCP_FAKE_FBX_UNIT", "ignored")
    path = write_objects_fbx(tmp_path / "Set.fbx", FURNISHED, METERS)
    res = call(server, "import_mesh", path=str(path))
    assert res["bbox"]["size"] == pytest.approx([400, 170, 300], abs=0.1)
    assert positions(bridge)["Lamp"] == pytest.approx([150, 10, -100])


@pytest.mark.parametrize("sizing", [{"scale": 0.5}, {"height": 85}])
def test_resizing_separate_objects_moves_them_together(server, bridge, tmp_path, sizing):
    path = write_objects_fbx(tmp_path / "Set.fbx", FURNISHED, METERS)
    res = call(server, "import_mesh", path=str(path), **sizing)
    assert res["bbox"]["size"] == pytest.approx([200, 85, 150], abs=0.1)
    assert positions(bridge)["Lamp"] == pytest.approx([75, 5, -50])


def test_position_moves_separate_objects_together(server, bridge, tmp_path, monkeypatch):
    monkeypatch.setenv("DAZMCP_FAKE_FBX_UNIT", "ignored")
    path = write_objects_fbx(tmp_path / "Set.fbx", FURNISHED, METERS)
    res = call(server, "import_mesh", path=str(path), position=[100, 0, 50], drop_to_floor=True)
    assert positions(bridge) == {"Set": pytest.approx([100, 0, 50]), "Lamp": pytest.approx([250, 10, -50])}
    assert res["bbox"]["size"] == pytest.approx([400, 170, 300], abs=0.1)


def test_position_places_a_single_object_exactly(server, bridge, tmp_path):
    lamp = {"Lamp": FURNISHED["Lamp"]}
    call(server, "import_mesh", path=str(write_objects_fbx(tmp_path / "Lamp.fbx", lamp, METERS)), position=[100, 0, 50])
    assert positions(bridge)["Lamp"] == [100, 0, 50]


def test_scale_and_height_apply_after_the_correction(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DAZMCP_FAKE_FBX_UNIT", "ignored")
    room = write_objects_fbx(tmp_path / "Room.fbx", ROOM, METERS)
    assert call(server, "import_mesh", path=str(room), scale=2)["bbox"]["size"][0] == pytest.approx(800, abs=0.1)
    assert call(server, "import_mesh", path=str(room), height=300)["bbox"]["size"][1] == pytest.approx(300, abs=0.1)


def test_a_difference_the_unit_does_not_explain_is_only_reported(client_script, tmp_path):
    room = write_objects_fbx(tmp_path / "Room.fbx", ROOM, METERS)
    res = client_script("import_mesh", {"path": room.as_posix(), "expected_size": [4000, 2500, 3000],
                                        "file_unit_cm": 100})
    assert res["bbox"]["size"][0] == 400 and "size_corrected" not in res
    assert any("4000 cm across" in w and "scale=10" in w for w in res["warnings"])


@pytest.fixture
def client_script(bridge, content_library):
    return DazClient(Settings(transport="http")).run_tool


def test_a_file_in_centimeters_is_not_touched(server, tmp_path, monkeypatch):
    monkeypatch.setenv("DAZMCP_FAKE_FBX_UNIT", "ignored")
    res = call(server, "import_mesh", path=str(write_blender_room_fbx(tmp_path / "Bedroom.fbx")), scale=0.1)
    assert res["bbox"]["size"] == pytest.approx([1143, 475.3, 1143], abs=0.1)
    assert "size_corrected" not in res


def test_inspection_says_whether_the_size_includes_the_objects(tmp_path):
    assert meshes.inspect_mesh(write_objects_fbx(tmp_path / "Room.fbx", ROOM, METERS))["size_includes_transforms"]


@pytest.mark.parametrize("sizing", [{}, {"scale": 1.1}])
def test_a_corrected_garment_keeps_its_size_as_clothing(server, content_library, tmp_path, monkeypatch, sizing):
    # The Transfer Utility works on the mesh's own points: the size import_mesh put on the node has to go
    # into the points first, or the clothing comes out 100 times too small.
    monkeypatch.setenv("DAZMCP_FAKE_FBX_UNIT", "ignored")
    call(server, "content_load", path=(content_library / "People/Genesis 9/Genesis 9.duf").as_posix(), kind="figure")
    garment = write_objects_fbx(tmp_path / "Cape.fbx", {"Cape": ([-0.32, 0.55, -0.24], [0.32, 1.52, -0.08], [0, 0, 0])},
                                METERS)
    cape = call(server, "import_mesh", path=str(garment), label="Hero Cape", **sizing)
    assert cape["size_corrected"]["factor"] == 100
    res = call(server, "wearable_from_mesh", item="Hero Cape", figure="Genesis 9")
    assert res["label"] == "Hero Cape" and res["fitted_to"] == "Genesis 9"
    assert res["transform_applied"]["scale"] == pytest.approx(100 * sizing.get("scale", 1))
    worn = call(server, "node_set", node="Hero Cape")["bbox_ws"]
    assert worn == {"min": pytest.approx(cape["bbox"]["min"], abs=0.01), "max": pytest.approx(cape["bbox"]["max"], abs=0.01)}


def edit_node(bridge, label, **values):
    state = json.loads(bridge.state.read_text())
    for node in state["nodes"]:
        if node.get("label") == label:
            node.update(values)
    bridge.state.write_text(json.dumps(state))


GARMENT = {"Cape": ([-32, 55, -24], [32, 152, -8], [0, 0, 0])}


@pytest.fixture
def figure(server, content_library):
    call(server, "content_load", path=(content_library / "People/Genesis 9/Genesis 9.duf").as_posix(), kind="figure")


def test_an_origin_alone_is_not_a_move(server, bridge, figure, tmp_path):
    # Daz Studio turns a mesh around its origin (center point); a garment whose origin is not at 0 but that was
    # never moved must be converted as it is.
    call(server, "import_mesh", path=str(write_objects_fbx(tmp_path / "Cape.fbx", GARMENT, 1.0)), label="Cape")
    edit_node(bridge, "Cape", origin=[0, 120, -16])
    before = call(server, "node_set", node="Cape")["bbox_ws"]
    res = call(server, "wearable_from_mesh", item="Cape", figure="Genesis 9")
    assert "transform_applied" not in res
    assert call(server, "node_set", node="Cape")["bbox_ws"] == before


def test_a_scaled_garment_with_an_origin_keeps_its_place(server, bridge, figure, tmp_path):
    call(server, "import_mesh", path=str(write_objects_fbx(tmp_path / "Cape.fbx", GARMENT, 1.0)), label="Cape")
    edit_node(bridge, "Cape", origin=[0, 120, -16], scale=1.05)
    before = call(server, "node_set", node="Cape")["bbox_ws"]
    res = call(server, "wearable_from_mesh", item="Cape", figure="Genesis 9")
    assert res["transform_applied"]["scale"] == pytest.approx(1.05)
    after = call(server, "node_set", node="Cape")["bbox_ws"]
    assert after == {"min": pytest.approx(before["min"], abs=0.01), "max": pytest.approx(before["max"], abs=0.01)}


def test_a_mirrored_garment_is_refused_and_left_alone(server, bridge, figure, tmp_path):
    around_origin = {"Cape": ([-30, -30, -30], [30, 30, 30], [0, 0, 0])}  # a mirror leaves it on the legs
    call(server, "import_mesh", path=str(write_objects_fbx(tmp_path / "Cape.fbx", around_origin, 1.0)), label="Cape")
    edit_node(bridge, "Cape", scale=-1)
    before = json.loads(bridge.state.read_text())
    async def go():
        return await server.call_tool("wearable_from_mesh", {"item": "Cape", "figure": "Genesis 9"})
    with pytest.raises(Exception) as err:
        anyio.run(go)
    assert "mirrored" in str(err.value)
    cape = next(n for n in json.loads(bridge.state.read_text())["nodes"] if n.get("label") == "Cape")
    old = next(n for n in before["nodes"] if n.get("label") == "Cape")
    assert cape.get("bbox_local") == old.get("bbox_local") and cape.get("scale") == -1


def test_a_converted_garment_is_unsaved_work_without_an_undo_step(server, bridge, figure, tmp_path, monkeypatch):
    # Redo of a Transfer Utility step makes an empty figure in Daz Studio 6.26, so the call marks the scene
    # instead of leaving an undo step.
    call(server, "import_mesh", path=str(write_objects_fbx(tmp_path / "Cape.fbx", GARMENT, 1.0)), label="Cape")
    call(server, "scene_save", path=str(tmp_path / "cape.duf"))
    monkeypatch.setenv("DAZMCP_FAKE_UNDO_ONLY", "1")
    call(server, "wearable_from_mesh", item="Cape", figure="Genesis 9")
    state = json.loads(bridge.state.read_text())
    assert state["modified"] is True
    assert "Daz3D-MCP wearable_from_mesh" not in state.get("undoCaptions", [])
