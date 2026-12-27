"""Changes made through the tools count as unsaved work, as in a real Daz Studio.

Daz Studio marks the scene as changed only when an undo block is accepted, so a tool that sets
properties outside one leaves the scene looking saved. DAZMCP_FAKE_UNDO_ONLY makes the fake Daz
Studio behave like that.
"""

from __future__ import annotations

import json

import pytest

from daz3d_mcp.checkpoints import LIVE, CheckpointStore
from daz3d_mcp.client import DazClient
from daz3d_mcp.scriptlib import UNTRACKED_SCRIPTS, available_tools, build_tool_code, build_user_code
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from test_checkpoints import call, failure, labels, scene_state


@pytest.fixture
def server(bridge, monkeypatch):
    monkeypatch.setenv("DAZMCP_FAKE_UNDO_ONLY", "1")
    return create_server(DazClient(Settings(transport="http", allow_run_script=True)))


@pytest.fixture
def saved(server, scene_file):
    call(server, "scene_open", path=str(scene_file))
    assert scene_state(server)["modified"] is False
    return scene_file


def undo_captions(bridge) -> list[str]:
    return json.loads(bridge.state.read_text()).get("undoCaptions", [])


def test_a_tool_change_makes_the_scene_unsaved_and_can_be_undone(bridge, server, saved):
    call(server, "node_set", node="Sofa", position=[100, 0, 0])
    assert scene_state(server)["modified"] is True
    assert undo_captions(bridge) == ["Daz3D-MCP node_set"]


def test_reading_the_scene_leaves_it_saved(bridge, server, saved):
    call(server, "scene_info")
    call(server, "figure_info", figure="Genesis 9")
    call(server, "daz_status")
    assert scene_state(server)["modified"] is False
    assert undo_captions(bridge) == []


def test_a_tool_that_changes_nothing_adds_no_undo_step(bridge, server, saved):
    call(server, "anim_timeline")
    assert scene_state(server)["modified"] is False and undo_captions(bridge) == []


def test_scene_new_refuses_to_drop_changes_made_by_tools(server, saved):
    call(server, "node_set", node="Sofa", label="Couch")
    code, _ = failure(server, "scene_new")
    assert code == "unsaved_changes"
    assert "Couch" in [n["label"] for n in call(server, "scene_info")["nodes"]]


def test_a_restore_point_holds_changes_made_by_tools(server, saved):
    store = CheckpointStore()
    call(server, "node_set", node="Sofa", label="Couch")
    made = call(server, "scene_checkpoint", label="after the rename")
    cp = store.read(made["checkpoint"]["id"])
    assert cp.kind == LIVE
    assert "Couch" in labels(store.file(cp.id))
    assert "Couch" not in labels(saved)


def test_run_script_changes_count_too(server, saved):
    call(server, "run_script", code="Scene.findNodeByLabel('Sofa').setLabel('Couch'); return 1;")
    assert scene_state(server)["modified"] is True


def test_a_failed_call_keeps_what_it_changed_as_unsaved(server, saved):
    failure(server, "run_script", code="Scene.findNodeByLabel('Sofa').setLabel('Couch'); throw new Error('x');")
    assert scene_state(server)["modified"] is True


def test_every_script_says_whether_it_is_tracked():
    assert UNTRACKED_SCRIPTS <= set(available_tools())
    for tool in available_tools():
        code = build_tool_code(tool)
        assert f'DazMcp.TOOL = "{tool}";' in code
        expected = "false" if tool in UNTRACKED_SCRIPTS else "true"
        assert f"DazMcp.TRACK_CHANGES = {expected};" in code
    assert "DazMcp.TRACK_CHANGES = true;" in build_user_code("return 1;")


def test_moving_the_timeline_to_read_leaves_the_scene_saved(bridge, server, saved):
    call(server, "anim_sample", figure="Genesis 9", frames=[0, 5], bones=["hip"])
    assert scene_state(server)["modified"] is False and undo_captions(bridge) == []


def test_moving_the_timeline_on_purpose_is_a_change(bridge, server, saved):
    call(server, "anim_timeline", end_frame=30, frame=5)
    assert scene_state(server)["modified"] is True


@pytest.mark.parametrize("tool, args", [
    ("light_create", {"label": "Rim", "kind": "point", "position": [0, 200, 100]}),
    ("camera_create", {"label": "Close", "position": [0, 150, 200], "look_at": [0, 150, 0]}),
    ("pose_bones", {"figure": "Genesis 9", "bones": {"hip": [0, 20, 0]}}),
    ("node_delete", {"nodes": ["Sofa"]}),
])
def test_tools_that_change_the_scene_make_it_unsaved(bridge, server, saved, tool, args):
    call(server, tool, **args)
    assert scene_state(server)["modified"] is True
    assert undo_captions(bridge) == [f"Daz3D-MCP {tool}"]


def test_render_settings_a_render_keeps_are_a_change(bridge, server, tmp_path, monkeypatch):
    monkeypatch.delenv("DAZMCP_FAKE_UNDO_ONLY")
    call(server, "camera_create", label="Camera 1", position=[0, 150, 300], look_at=[0, 100, 0])
    call(server, "scene_save", path=str(tmp_path / "set.duf"))
    monkeypatch.setenv("DAZMCP_FAKE_UNDO_ONLY", "1")
    call(server, "render", out_path=str(tmp_path / "a.png"))
    assert scene_state(server)["modified"] is False
    call(server, "render", out_path=str(tmp_path / "b.png"), width=640, height=360, max_time=5)
    assert scene_state(server)["modified"] is True
    assert undo_captions(bridge)[-1] == "Daz3D-MCP render settings"
