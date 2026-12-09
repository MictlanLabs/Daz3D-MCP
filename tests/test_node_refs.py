from __future__ import annotations

import json

import anyio
import pytest
from mcp.types import CallToolRequest, CallToolRequestParams

from daz3d_mcp.client import DazClient
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from daz3d_mcp.transport import DazError


def two_dressed_figures(state_path) -> dict[str, int]:
    nodes = [
        {"id": 1, "class": "DzFigure", "label": "Alex", "name": "Genesis9", "parent": None,
         "position": [-60, 0, 0], "rotation": [0, 0, 0]},
        {"id": 2, "class": "DzFigure", "label": "Andrea", "name": "Genesis9", "parent": None,
         "position": [60, 0, 0], "rotation": [0, 0, 0]},
        {"id": 3, "class": "DzFigure", "label": "Shirt", "name": "BasicShirt", "parent": 1, "fitted_to": 1,
         "position": [0, 0, 0], "rotation": [0, 0, 0]},
        {"id": 4, "class": "DzFigure", "label": "Shirt", "name": "BasicShirt", "parent": 2, "fitted_to": 2,
         "position": [0, 0, 0], "rotation": [0, 0, 0]},
        {"id": 5, "class": "DzBone", "label": "Shirt", "name": "shirt_bone", "parent": 1, "skel": 1,
         "position": [0, 0, 0], "rotation": [0, 0, 0], "origin": [0, 120, 0], "end": [0, 140, 0], "order": "XYZ"},
        {"id": 6, "class": "DzBasicCamera", "label": "Cam", "name": "Cam", "parent": None,
         "position": [0, 150, 300], "rotation": [0, 0, 0]},
    ]
    state_path.write_text(json.dumps({"filename": "", "modified": False, "frame": 0, "endFrame": 0,
                                      "nodes": nodes, "nextId": 7, "viewportCamera": "Cam"}))
    return {"alex_shirt": 3, "andrea_shirt": 4}


def nodes_by_id(bridge) -> dict[int, dict]:
    return {n["id"]: n for n in json.loads(bridge.state.read_text())["nodes"]}


def call_raw(server, tool, **args):
    async def go():
        return await server._mcp_server.request_handlers[CallToolRequest](
            CallToolRequest(method="tools/call", params=CallToolRequestParams(name=tool, arguments=args)))
    return anyio.run(go).root


@pytest.fixture
def client(bridge):
    return DazClient(Settings(transport="http"))


@pytest.fixture
def server(client):
    return create_server(client)


def test_scene_info_gives_refs_paths_and_shared_labels(bridge, client):
    two_dressed_figures(bridge.state)
    info = client.run_tool("scene_info", {})
    shirts = [n for n in info["nodes"] if n["label"] == "Shirt"]
    assert [(n["ref"], n["path"], n["fitted_to"], n["fitted_to_ref"]) for n in shirts] == [
        ("#3", "Alex/Shirt", "Alex", "#1"), ("#4", "Andrea/Shirt", "Andrea", "#2")]
    assert all(n["label_shared"] for n in shirts)
    assert info["shared_labels"] == {"Shirt": ["#3", "#4"]}
    alex = next(n for n in info["nodes"] if n["label"] == "Alex")
    assert alex["ref"] == "#1" and alex["path"] == "Alex" and "label_shared" not in alex


def test_shared_label_is_ambiguous_and_lists_both_with_their_hierarchy(bridge, client):
    two_dressed_figures(bridge.state)
    with pytest.raises(DazError) as err:
        client.run_tool("node_set", {"node": "Shirt", "visible": False})
    assert err.value.code == "ambiguous"
    matches = err.value.details["matches"]
    assert [(m["ref"], m["path"], m["parent"], m["fitted_to"]) for m in matches] == [
        ("#3", "Alex/Shirt", "Alex", "Alex"), ("#4", "Andrea/Shirt", "Andrea", "Andrea")]
    assert err.value.details["candidates"] == ["#3 (Alex/Shirt)", "#4 (Andrea/Shirt)"]
    assert all(n.get("visible", True) for n in nodes_by_id(bridge).values())


def test_ref_and_path_change_only_the_named_garment(bridge, client):
    ids = two_dressed_figures(bridge.state)
    out = client.run_tool("node_set", {"node": "#4", "visible": False})
    assert (out["ref"], out["path"]) == ("#4", "Andrea/Shirt")
    after = nodes_by_id(bridge)
    assert after[ids["andrea_shirt"]]["visible"] is False
    assert after[ids["alex_shirt"]].get("visible", True) is True

    client.run_tool("node_set", {"node": "Alex/Shirt", "position": [0, 5, 0]})
    after = nodes_by_id(bridge)
    assert after[ids["alex_shirt"]]["position"] == [0, 5, 0]
    assert after[ids["andrea_shirt"]]["position"] == [0, 0, 0]


def test_ref_survives_a_rename(bridge, client):
    ids = two_dressed_figures(bridge.state)
    client.run_tool("node_set", {"node": "#3", "label": "Alex Shirt"})
    out = client.run_tool("node_set", {"node": "#3", "scale": 1.1})
    assert out["label"] == "Alex Shirt" and out["path"] == "Alex/Alex Shirt"
    assert nodes_by_id(bridge)[ids["alex_shirt"]]["label"] == "Alex Shirt"
    assert client.run_tool("node_set", {"node": "Shirt", "visible": False})["ref"] == "#4"


def test_unknown_ref_explains_that_refs_last_one_session(bridge, client):
    two_dressed_figures(bridge.state)
    with pytest.raises(DazError) as err:
        client.run_tool("node_set", {"node": "#99", "visible": False})
    assert err.value.code == "not_found" and "one Daz Studio session" in err.value.message


def test_ambiguity_reaches_the_agent_as_structured_error(bridge, server):
    two_dressed_figures(bridge.state)
    result = call_raw(server, "node_set", node="Shirt", visible=False)
    assert result.isError
    error = result.structuredContent["error"]
    assert error["code"] == "ambiguous"
    assert error["candidates"] == ["#3 (Alex/Shirt)", "#4 (Andrea/Shirt)"]
    assert "Alex/Shirt" in result.content[0].text and "#4" in result.content[0].text


def test_bones_do_not_make_a_label_ambiguous_and_names_still_work(bridge, client):
    two_dressed_figures(bridge.state)
    assert client.run_tool("node_set", {"node": "Cam", "position": [0, 160, 300]})["ref"] == "#6"
    with pytest.raises(DazError) as err:
        client.run_tool("node_set", {"node": "Genesis9", "visible": False})
    assert err.value.code == "ambiguous"
    assert [m["label"] for m in err.value.details["matches"]] == ["Alex", "Andrea"]
