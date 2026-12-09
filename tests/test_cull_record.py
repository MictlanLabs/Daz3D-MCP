from __future__ import annotations

import json
import os

import anyio
import pytest

from daz3d_mcp import state_files
from daz3d_mcp.client import DazClient
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from test_render_cull import figure_scene, off_in_render


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    result = anyio.run(go)
    content = result[0] if isinstance(result, tuple) else result
    texts = [c.text for c in content if getattr(c, "type", "") == "text"]
    return json.loads(texts[-1])


@pytest.fixture
def client(bridge):
    return DazClient(Settings(transport="http"))


@pytest.fixture
def server(client):
    return create_server(client)


def record(daz_home):
    return json.loads((daz_home / "cull-active.json").read_text())


def other_scene(tmp_path):
    path = tmp_path / "other.duf"
    path.write_text(json.dumps({"nodes": [
        {"id": 1, "class": "DzFigure", "label": "Mia", "name": "Mia", "parent": None, "position": [0, 0, 0],
         "rotation": [0, 0, 0]},
        {"id": 2, "class": "DzFigure", "label": "Shoes", "name": "Shoes", "parent": 1, "fitted_to": 1,
         "position": [0, 0, 0], "rotation": [0, 0, 0], "render_visible": False},
        {"id": 3, "class": "DzFigure", "label": "Panties", "name": "Panties", "parent": 1, "fitted_to": 1,
         "position": [0, 0, 0], "rotation": [0, 0, 0], "render_visible": False},
    ]}))
    return path


def open_from_the_interface(client, path):
    client.run_code("Scene.loadScene(args.path, DzScene.OpenNew); return Scene.getFilename();",
                    {"path": path.as_posix()})


def test_record_is_bound_to_the_daz_session_and_to_each_node(bridge, server, daz_home):
    figure_scene(bridge.state).write()
    call(server, "render_cull", camera="Cam", action="hide")
    rec = record(daz_home)
    assert rec["version"] == 2
    assert rec["daz_session"] == f"{os.getpid()}:{bridge.port}"
    assert rec["owner_pid"] == os.getpid()
    assert sorted((n["label"], n["name"], n["class"]) for n in rec["nodes"]) == [
        ("Panties", "Panties", "DzFigure"), ("Shoes", "Shoes", "DzFigure")]
    assert [p.name for p in daz_home.iterdir() if p.name.endswith(".tmp")] == []


def test_scene_changed_in_the_interface_is_left_alone(bridge, server, client, daz_home, tmp_path):
    figure_scene(bridge.state).write()
    call(server, "render_cull", camera="Cam", action="hide")
    open_from_the_interface(client, other_scene(tmp_path))
    assert off_in_render(bridge) == ["Panties", "Shoes"]

    back = call(server, "render_cull", action="restore")
    assert back["skipped"] == "scene_changed"
    assert sorted(back["orphaned"]) == ["Panties", "Shoes"]
    assert back["restored"] == []
    assert off_in_render(bridge) == ["Panties", "Shoes"]
    assert not (daz_home / "cull-active.json").exists()
    orphan = json.loads((daz_home / "cull-orphaned.json").read_text())["records"]
    assert len(orphan) == 1
    assert orphan[0]["set_aside"] == "scene_changed" and len(orphan[0]["nodes"]) == 2


def test_save_after_an_interface_scene_change_neither_restores_nor_hides(bridge, server, client, daz_home,
                                                                         tmp_path):
    figure_scene(bridge.state).write()
    call(server, "render_cull", camera="Cam", action="hide")
    open_from_the_interface(client, other_scene(tmp_path))
    out = tmp_path / "saved.duf"
    saved = call(server, "scene_save", path=str(out))
    assert saved["render_cull"]["skipped"] == "scene_changed"
    on_disk = {n["label"]: n for n in json.loads(out.read_text())["nodes"]}
    assert on_disk["Shoes"]["render_visible"] is False
    assert off_in_render(bridge) == ["Panties", "Shoes"]
    assert not (daz_home / "cull-active.json").exists()


def test_daz_restart_is_detected_before_touching_nodes(bridge, server, daz_home):
    figure_scene(bridge.state).write()
    call(server, "render_cull", camera="Cam", action="hide")
    info = json.loads((daz_home / "bridge.json").read_text())
    info["pid"] = info["pid"] + 1
    (daz_home / "bridge.json").write_text(json.dumps(info))
    back = call(server, "render_cull", action="restore")
    assert back["skipped"] == "daz_restarted"
    assert off_in_render(bridge) == ["Panties", "Shoes"]
    st = json.loads(bridge.state.read_text())
    for n in st["nodes"]:
        n.pop("render_visible", None)
    bridge.state.write_text(json.dumps(st))
    call(server, "render_cull", camera="Cam", action="hide")
    info["pid"] = info["pid"] + 1
    (daz_home / "bridge.json").write_text(json.dumps(info))
    call(server, "render_cull", action="restore")
    records = json.loads((daz_home / "cull-orphaned.json").read_text())["records"]
    assert [r["set_aside"] for r in records] == ["daz_restarted", "daz_restarted"]


def test_a_reused_id_with_another_identity_is_not_touched(bridge, server, daz_home):
    figure_scene(bridge.state).write()
    call(server, "render_cull", camera="Cam", action="hide")
    st = json.loads(bridge.state.read_text())
    for n in st["nodes"]:
        if n["label"] == "Shoes":
            n["name"] = "Boots"
            n["label"] = "Boots"
    bridge.state.write_text(json.dumps(st))
    back = call(server, "render_cull", action="restore")
    assert back["restored"] == ["Panties"]
    assert back["mismatched"] == ["Shoes"]
    assert off_in_render(bridge) == ["Boots"]


def test_save_reapplies_only_what_it_could_verify(bridge, server, daz_home, tmp_path):
    figure_scene(bridge.state).write()
    call(server, "render_cull", camera="Cam", action="hide")
    st = json.loads(bridge.state.read_text())
    st["nodes"] = [n for n in st["nodes"] if n["label"] != "Shoes"]
    bridge.state.write_text(json.dumps(st))
    call(server, "scene_save", path=str(tmp_path / "s.duf"))
    assert off_in_render(bridge) == ["Panties"]
    assert [n["label"] for n in record(daz_home)["nodes"]] == ["Panties"]


def test_record_written_before_this_version_still_restores(bridge, server, daz_home):
    figure_scene(bridge.state).write()
    call(server, "render_cull", camera="Cam", action="hide")
    rec = record(daz_home)
    old = {"camera": rec["camera"], "frames": rec["frames"], "time": rec["time"],
           "nodes": [{"id": n["id"], "label": n["label"]} for n in rec["nodes"]]}
    (daz_home / "cull-active.json").write_text(json.dumps(old))
    back = call(server, "render_cull", action="restore")
    assert sorted(back["restored"]) == ["Panties", "Shoes"]
    assert off_in_render(bridge) == []


def test_atomic_write_keeps_the_old_file_when_replacing_fails(tmp_path, monkeypatch):
    target = tmp_path / "record.json"
    state_files.write_json_atomic(target, {"n": 1})
    assert json.loads(target.read_text()) == {"n": 1}

    def refuse(src, dst):
        raise PermissionError("in use")

    monkeypatch.setattr(state_files.os, "replace", refuse)
    monkeypatch.setattr(state_files, "REPLACE_PAUSE", 0)
    with pytest.raises(PermissionError):
        state_files.write_json_atomic(target, {"n": 2})
    assert json.loads(target.read_text()) == {"n": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["record.json"]
