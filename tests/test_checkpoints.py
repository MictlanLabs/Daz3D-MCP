from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

import anyio
import pytest
from mcp.types import CallToolRequest, CallToolRequestParams

from daz3d_mcp import checkpoints, cli
from daz3d_mcp.checkpoint_tools import Keeper
from daz3d_mcp.checkpoints import LIVE, MANUAL, SAVED, CheckpointStore
from daz3d_mcp.client import DazClient
from daz3d_mcp.jobs import STOPPED, JobStore
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from daz3d_mcp.transport import DazError
from test_render_cull import figure_scene, off_in_render


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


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


def labels(path: Path) -> list[str]:
    return [n["label"] for n in json.loads(path.read_text())["nodes"]]


def open_labels(server) -> list[str]:
    return [n["label"] for n in call(server, "scene_info")["nodes"]]


def rename(server, old: str, new: str) -> None:
    call(server, "node_set", node=old, label=new)


def scene_state(server) -> dict:
    return call(server, "scene_info")["scene"]


def holds(folder: Path) -> list[str]:
    return [p.name for p in folder.iterdir() if p.name.endswith(checkpoints.HOLD_SUFFIX)]


def restart_daz(bridge) -> None:
    bridge.state.unlink(missing_ok=True)


@pytest.fixture
def client(bridge):
    return DazClient(Settings(transport="http"))


@pytest.fixture
def server(client):
    return create_server(client)


@pytest.fixture
def store(daz_home):
    return CheckpointStore()


@pytest.fixture
def opened(server, scene_file):
    call(server, "scene_open", path=str(scene_file))
    return scene_file


@pytest.fixture
def set_scene(server, tmp_path):
    path = tmp_path / "set.duf"
    call(server, "camera_create", label="Camera 1", position=[0, 150, 300], look_at=[0, 100, 0])
    call(server, "camera_create", label="Sofa")
    call(server, "scene_save", path=str(path))
    return path


def test_saving_over_a_file_keeps_the_version_it_replaces(server, opened, store):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    saved = call(server, "scene_save")
    kept = store.read(saved["checkpoint"]["id"])
    assert (kept.kind, kept.reason) == (SAVED, "scene_save")
    assert store.file(kept.id).read_bytes() == before
    assert "Couch" in labels(opened)

    back = call(server, "scene_restore", checkpoint=kept.id)
    assert back["opened"] == opened.as_posix()
    assert opened.read_bytes() == before
    assert "Sofa" in open_labels(server)
    assert "Couch" in labels(store.file(back["undo"]["file_before"]))


def test_saving_the_same_version_twice_keeps_it_once(server, opened, store, tmp_path):
    other = tmp_path / "other.duf"
    assert "checkpoint" not in call(server, "scene_save", path=str(other))
    one = call(server, "scene_save", path=str(other), overwrite=True)["checkpoint"]["id"]
    two = call(server, "scene_save")["checkpoint"]["id"]
    assert one == two and len(store.all()) == 1


def test_versions_that_only_differ_in_the_save_time_are_the_same(tmp_path):
    store = CheckpointStore(tmp_path / "points", clock=Clock())
    scene = tmp_path / "a.duf"

    def write(modified: str, nodes: int) -> str:
        data = {"asset_info": {"modified": modified, "revision": "1.0"}, "nodes": list(range(nodes))}
        scene.write_bytes(gzip.compress(json.dumps(data).encode()))
        return store.keep_file(scene, "scene_save").id

    first = write("2026-12-22T01:00:00Z", 3000)
    assert write("2026-12-22T02:00:00Z", 3000) == first
    assert write("2026-12-22T02:00:00Z", 3001) != first


def test_save_without_checkpoint_and_refused_saves_keep_nothing(server, opened, store, tmp_path):
    call(server, "scene_save", checkpoint=False)
    other = tmp_path / "other.duf"
    other.write_text("{}")
    assert failure(server, "scene_save", path=str(other))[0] == "exists"
    assert store.all() == []


def test_a_broken_file_does_not_stop_the_save(server, opened, store):
    opened.write_bytes(gzip.compress(b"{" + b" " * 5000 + b"}")[:20])
    saved = call(server, "scene_save")
    assert "not a complete scene" in saved["checkpoint"]["skipped"]
    assert store.all() == [] and "Sofa" in labels(opened)


def test_checkpoint_of_unsaved_changes_leaves_scene_and_file_alone(server, opened, store):
    os.utime(opened, (1_700_000_000, 1_700_000_000))
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    made = call(server, "scene_checkpoint", label="before the new outfit")
    cp = store.read(made["checkpoint"]["id"])
    assert (cp.kind, cp.reason, cp.label, cp.node_count) == (LIVE, MANUAL, "before the new outfit", 6)
    assert "Couch" in labels(store.file(cp.id))
    assert opened.read_bytes() == before and opened.stat().st_mtime == 1_700_000_000
    scene = scene_state(server)
    assert scene["filename"] == opened.as_posix() and scene["modified"] is True
    assert holds(opened.parent) == [] and store.pending() == []
    assert "warning" not in made


def test_checkpoint_of_a_saved_scene_copies_its_file(bridge, server, opened, store):
    bridge.requests.clear()
    made = call(server, "scene_checkpoint")
    assert made["checkpoint"]["kind"] == SAVED
    assert Path(made["file"]).read_bytes() == opened.read_bytes()
    assert len(bridge.requests) == 1
    again = call(server, "scene_checkpoint")
    assert again["checkpoint"]["id"] == made["checkpoint"]["id"]
    named = call(server, "scene_checkpoint", label="base")
    assert named["checkpoint"]["id"] != made["checkpoint"]["id"]


def test_a_scene_that_was_never_saved_has_no_checkpoints(server, store):
    call(server, "camera_create", label="Cam")
    code, text = failure(server, "scene_checkpoint")
    assert code == "never_saved" and "scene_save(path=...)" in text
    ran = call(server, "run_script", code="return 1;")
    assert ran["checkpoint"]["skipped"] == "never_saved" and ran["result"] == 1
    assert "checkpoint" not in call(server, "run_script", code="return 1;")
    assert store.all() == [] and store.pending() == []


def test_discarding_a_scene_that_was_never_saved_keeps_it(server, store, tmp_path):
    call(server, "camera_create", label="Cam")
    assert failure(server, "scene_new")[0] == "unsaved_changes"
    assert store.all() == []
    cleared = call(server, "scene_new", discard_changes=True)
    cp = store.read(cleared["checkpoint"]["id"])
    assert (cp.kind, cp.reason, cp.scene) == (LIVE, "scene_new", None)
    assert "pass path" in failure(server, "scene_restore", checkpoint=cp.id)[1]
    out = tmp_path / "recovered.duf"
    back = call(server, "scene_restore", checkpoint=cp.id, path=str(out))
    assert back["opened"] == out.as_posix() and "undo" not in back
    assert open_labels(server) == ["Cam"] and scene_state(server)["filename"] == out.as_posix()


def test_discarding_keeps_the_changes_and_a_restore_can_be_undone(server, opened, store, tmp_path):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    other = tmp_path / "other.duf"
    other.write_text(json.dumps({"nodes": []}))
    replaced = call(server, "scene_open", path=str(other), discard_changes=True)
    kept = store.read(replaced["checkpoint"]["id"])
    assert (kept.reason, kept.scene) == ("scene_open", opened.as_posix())
    assert opened.read_bytes() == before

    call(server, "camera_create", label="Cam")
    back = call(server, "scene_restore", checkpoint=kept.id)
    assert "Couch" in open_labels(server) and "Couch" in labels(opened)
    assert store.file(back["undo"]["file_before"]).read_bytes() == before
    unsaved = store.read(back["undo"]["unsaved_changes"])
    assert unsaved.scene == other.as_posix() and labels(store.file(unsaved.id)) == ["Cam"]

    call(server, "scene_restore", checkpoint=back["undo"]["file_before"])
    assert opened.read_bytes() == before and "Sofa" in open_labels(server)


def test_discard_can_skip_the_checkpoint(server, opened, store):
    rename(server, "Sofa", "Couch")
    assert call(server, "scene_new", discard_changes=True, checkpoint=False) == {"cleared": True}
    assert store.all() == []


def test_restore_to_another_path_leaves_the_original(server, opened, store, tmp_path):
    made = call(server, "scene_checkpoint")["checkpoint"]["id"]
    rename(server, "Sofa", "Couch")
    call(server, "scene_save")
    taken = tmp_path / "taken.duf"
    taken.write_text("{}")
    assert "already exists" in failure(server, "scene_restore", checkpoint=made, path=str(taken))[1]
    back = call(server, "scene_restore", checkpoint=made, path=str(tmp_path / "copy"))
    assert back["opened"].endswith("copy.duf")
    assert "Couch" in labels(opened) and "Sofa" in labels(tmp_path / "copy.duf")


def test_scripts_and_renders_keep_unsaved_work_once_per_window(client, server, set_scene, store):
    assert "checkpoint" not in call(server, "run_script", code="return 1;")
    rename(server, "Sofa", "Couch")
    first = call(server, "run_script", code="Scene.findNodeByLabel('Couch').setLabel('Bench'); return 1;")
    assert first["result"] == 1
    cp = store.read(first["checkpoint"]["id"])
    assert cp.reason == "run_script" and "Couch" in labels(store.file(cp.id))
    assert "checkpoint" not in call(server, "run_script", code="return 1;")
    assert "checkpoint" not in call(server, "render", max_time=1, overwrite=True)
    another_server = create_server(client)
    assert "checkpoint" not in call(another_server, "run_script", code="return 1;")
    client.settings.checkpoint_minutes = 0
    drawn = call(server, "render", max_time=1, overwrite=True)
    assert store.read(drawn["checkpoint"]["id"]).reason == "render"
    client.settings.auto_checkpoints = False
    assert "checkpoint" not in call(server, "render", max_time=1, overwrite=True)


@pytest.mark.parametrize("tool", ["render_animation", "render_shots"])
def test_render_jobs_keep_unsaved_work_first(server, set_scene, store, tmp_path, tool):
    rename(server, "Sofa", "Couch")
    args = {"video_format": "none", "end_frame": 0, "previews": 0, "max_time": 1, "camera": "Camera 1"}
    if tool == "render_shots":
        args = {"beats": [{"name": "one", "subject": "Nobody"}]}
        failure(server, tool, out_dir=str(tmp_path / "out"), **args)
    else:
        assert call(server, tool, out_dir=str(tmp_path / "out"), **args)["checkpoint"]["id"]
    assert [cp.reason for cp in store.all()] == [tool]


def test_a_render_job_in_progress_is_not_interrupted(server, opened, store, tmp_path):
    rename(server, "Sofa", "Couch")
    job = JobStore().start("render_shots", tmp_path / "shots", 4)
    try:
        assert failure(server, "scene_checkpoint")[0] == "render_job_running"
        assert failure(server, "scene_restore", checkpoint="cp-1")[0] == "render_job_running"
        assert "checkpoint" not in call(server, "run_script", code="return 1;")
        assert call(server, "scene_checkpoint", action="list")["total"] == 0
    finally:
        job.finish(STOPPED)


def test_a_failed_save_changes_nothing(server, opened, store, monkeypatch):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    monkeypatch.setenv("DAZMCP_FAKE_SAVE_ERROR", "1")
    assert failure(server, "scene_checkpoint")[0] == "checkpoint_failed"
    assert failure(server, "scene_new", discard_changes=True)[0] == "checkpoint_failed"
    ran = call(server, "run_script", code="return 1;")
    assert ran["result"] == 1 and ran["checkpoint"]["skipped"] == "checkpoint_failed"
    assert opened.read_bytes() == before and holds(opened.parent) == []
    assert store.all() == [] and store.pending() == []
    assert "Couch" in open_labels(server) and scene_state(server)["modified"] is True


def test_a_restore_that_cannot_keep_the_unsaved_changes_does_nothing(server, opened, store, monkeypatch):
    made = call(server, "scene_checkpoint")["checkpoint"]["id"]
    rename(server, "Sofa", "Couch")
    call(server, "scene_save")
    rename(server, "Couch", "Bench")
    monkeypatch.setenv("DAZMCP_FAKE_SAVE_ERROR", "1")
    assert failure(server, "scene_restore", checkpoint=made)[0] == "checkpoint_failed"
    assert "Couch" in labels(opened) and "Bench" in open_labels(server)
    assert store.pending() == []


def test_a_scene_in_another_format_is_saved_as_duf_first(bridge, server, opened, store):
    state = json.loads(bridge.state.read_text())
    bridge.state.write_text(json.dumps({**state, "filename": str(opened.with_suffix(".daz")), "modified": True}))
    assert "is not a .duf file" in failure(server, "scene_checkpoint")[1]
    assert store.pending() == []


def test_a_locked_file_changes_nothing(server, opened, store, monkeypatch):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    monkeypatch.setenv("DAZMCP_FAKE_LOCKED", opened.name)
    code, text = failure(server, "scene_checkpoint")
    assert code == "checkpoint_failed" and "Nothing was changed" in text
    assert opened.read_bytes() == before and holds(opened.parent) == [] and store.pending() == []


def test_checkpoints_on_another_drive_are_copied(server, opened, store, monkeypatch):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    monkeypatch.setenv("DAZMCP_FAKE_TWO_DRIVES", "1")
    made = call(server, "scene_checkpoint")
    assert "Couch" in labels(Path(made["file"]))
    assert opened.read_bytes() == before and holds(opened.parent) == []


def test_unsaved_state_survives_without_mark_changed(server, opened, monkeypatch):
    rename(server, "Sofa", "Couch")
    monkeypatch.setenv("DAZMCP_FAKE_NO_MARK_CHANGED", "1")
    made = call(server, "scene_checkpoint")
    assert "warning" not in made and scene_state(server)["modified"] is True
    assert made["checkpoint"]["node_count"] == len(call(server, "scene_info", include_bones=True)["nodes"])


def test_daz_closing_before_the_save_puts_the_file_back(bridge, server, opened, store, monkeypatch):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    monkeypatch.setenv("DAZMCP_FAKE_CRASH", "before_save")
    failure(server, "scene_checkpoint")
    assert not opened.exists() and len(holds(opened.parent)) == 1
    monkeypatch.delenv("DAZMCP_FAKE_CRASH")
    restart_daz(bridge)
    call(server, "scene_open", path=str(opened))
    assert opened.read_bytes() == before and holds(opened.parent) == [] and store.pending() == []


@pytest.mark.parametrize("moment", ["during_save", "after_save"])
def test_daz_closing_during_the_save_keeps_the_saved_version(bridge, server, opened, store, monkeypatch, moment):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")
    monkeypatch.setenv("DAZMCP_FAKE_CRASH", moment)
    failure(server, "scene_checkpoint")
    monkeypatch.delenv("DAZMCP_FAKE_CRASH")
    restart_daz(bridge)
    if moment == "after_save":
        assert "Couch" in labels(opened)
    listed = call(server, "scene_checkpoint", action="list")["checkpoints"]
    assert [cp["reason"] for cp in listed] == ["interrupted"]
    assert holds(opened.parent) == [] and store.pending() == []
    call(server, "scene_restore", checkpoint=listed[0]["id"])
    assert opened.read_bytes() == before and "Sofa" in open_labels(server)


def test_work_lost_in_a_crash_is_announced_when_the_scene_is_opened(bridge, server, opened, store):
    os.utime(opened, (1_700_000_000, 1_700_000_000))
    rename(server, "Sofa", "Couch")
    kept = call(server, "run_script", code="return 1;")["checkpoint"]["id"]
    restart_daz(bridge)
    again = call(server, "scene_open", path=str(opened))
    assert again["newer_checkpoint"]["id"] == kept
    call(server, "scene_restore", checkpoint=kept)
    assert "Couch" in open_labels(server)
    assert "newer_checkpoint" not in call(server, "scene_open", path=str(opened))


def test_a_point_whose_server_died_is_finished_later(server, opened, store):
    cp = store.begin(LIVE, MANUAL, opened.as_posix(), hold=str(opened) + checkpoints.HOLD_SUFFIX)
    store.file(cp.id).write_bytes(opened.read_bytes())
    assert store.settle() == [] and len(store.pending()) == 1
    late = CheckpointStore(clock=Clock(cp.created_at + checkpoints.QUIET_SECONDS + 1))
    assert [c.id for c in late.settle()] == [cp.id]
    empty = store.begin(LIVE, MANUAL, opened.as_posix())
    late.clock.now = empty.created_at + checkpoints.ABANDON_AFTER_SECONDS + 1
    late.settle()
    assert late.pending() == [] and [c.id for c in late.all()] == [cp.id]


def test_a_call_that_stops_on_a_dialog_is_not_undone(client, server, opened, store, monkeypatch):
    rename(server, "Sofa", "Couch")
    run_tool = DazClient.run_tool

    def stops_on_a_dialog(self, tool, args=None, timeout=None):
        out = run_tool(self, tool, args, timeout)
        if tool == "scene_checkpoint":
            raise DazError("dialog_open", "Daz Studio stopped on a dialog.")
        return out

    monkeypatch.setattr(DazClient, "run_tool", stops_on_a_dialog)
    assert failure(server, "scene_checkpoint")[0] == "dialog_open"
    pending = store.pending()
    assert len(pending) == 1
    late = CheckpointStore(clock=Clock(pending[0].created_at + checkpoints.QUIET_SECONDS + 1))
    assert "Couch" in labels(late.file(late.settle()[0].id))


def test_nodes_out_of_the_render_are_kept_visible(bridge, server, client, store, tmp_path):
    figure_scene(bridge.state).write()
    out = tmp_path / "figure.duf"
    call(server, "scene_save", path=str(out))
    call(server, "render_cull", camera="Cam", action="hide")
    made = call(server, "scene_checkpoint")
    on_disk = {n["label"]: n for n in json.loads(Path(made["file"]).read_text())["nodes"]}
    assert on_disk["Shoes"].get("render_visible", True) is True
    assert off_in_render(bridge) == ["Panties", "Shoes"]
    cleared = call(server, "scene_new", discard_changes=True)
    discarded = {n["label"]: n for n in json.loads(store.file(cleared["checkpoint"]["id"]).read_text())["nodes"]}
    assert discarded["Shoes"].get("render_visible", True) is True


def test_a_restore_that_does_not_open_puts_the_file_back(server, opened, store, monkeypatch):
    made = call(server, "scene_checkpoint")["checkpoint"]["id"]
    rename(server, "Sofa", "Couch")
    call(server, "scene_save")
    rename(server, "Couch", "Bench")
    run_tool = DazClient.run_tool

    def cannot_open(self, tool, args=None, timeout=None):
        if tool == "scene_open":
            Path(args["path"]).write_text("not a scene }")
        return run_tool(self, tool, args, timeout)

    monkeypatch.setattr(DazClient, "run_tool", cannot_open)
    result = request(server, "scene_restore", checkpoint=made)
    error = result.structuredContent["error"]
    assert error["code"] == "load_failed" and "Couch" in labels(opened)
    assert "Bench" in labels(store.file(error["details"]["checkpoint"]))


def test_the_file_of_a_restore_point_is_never_saved_over(server, opened, store):
    made = call(server, "scene_checkpoint")
    call(server, "scene_open", path=made["file"])
    rename(server, "Sofa", "Couch")
    assert opened.as_posix() in failure(server, "scene_save")[1]
    assert "restore point" in failure(server, "scene_save", path=made["file"], overwrite=True)[1]
    assert "restore point" in failure(server, "scene_checkpoint")[1]
    assert "checkpoint" not in call(server, "run_script", code="return 1;")
    cleared = call(server, "scene_new", discard_changes=True)
    assert store.read(cleared["checkpoint"]["id"]).scene == opened.as_posix()
    assert "Sofa" in labels(Path(made["file"]))


def test_unknown_and_damaged_points_are_refused(server, opened, store):
    made = call(server, "scene_checkpoint")["checkpoint"]["id"]
    assert made in failure(server, "scene_restore", checkpoint="cp-nope")[1]
    assert "No restore point" in failure(server, "scene_restore", checkpoint="../jobs")[1]
    store.file(made).write_text(json.dumps({"nodes": []}))
    assert "changed after it was made" in failure(server, "scene_restore", checkpoint=made)[1]
    store.file(made).write_text("")
    assert "it is empty" in failure(server, "scene_restore", checkpoint=made)[1]


def test_list_shows_this_scene_and_works_with_daz_closed(bridge, server, opened, store, tmp_path):
    call(server, "scene_checkpoint", label="one")
    other = tmp_path / "other.duf"
    other.write_text(json.dumps({"nodes": []}))
    store.keep_file(other, "scene_save")
    mine = call(server, "scene_checkpoint", action="list")
    assert [cp.get("label") for cp in mine["checkpoints"]] == ["one"] and mine["other_scenes"] == 1
    assert call(server, "scene_checkpoint", action="list", every_scene=True)["total"] == 2
    bridge.stop()
    closed = call(server, "scene_checkpoint", action="list")
    assert closed["total"] == 2 and "closed or busy" in closed["note"]


def kept_file(store: CheckpointStore, source: Path, text: str, reason: str, label: str | None = None):
    source.write_text(json.dumps({"nodes": [], "text": text}))
    store.clock.now += 1
    return store.keep_file(source, reason, label)


def test_prune_limits_each_scene_and_spares_manual_ones(tmp_path):
    store = CheckpointStore(tmp_path / "points", clock=Clock())
    a, b = tmp_path / "a.duf", tmp_path / "b.duf"
    manual = kept_file(store, a, "mine", MANUAL, "mine")
    old = [kept_file(store, a, f"a{i}", "scene_save") for i in range(4)]
    other = kept_file(store, b, "b", "scene_save")
    assert sorted(store.prune(2, 10**9)) == sorted(cp.id for cp in old[:2])
    assert {cp.id for cp in store.all()} == {manual.id, old[2].id, old[3].id, other.id}
    assert store.prune(2, 1, protect=[old[2].id]) == []
    assert store.prune(2, 1) == [old[2].id]
    assert {cp.id for cp in store.all()} == {manual.id, old[3].id, other.id}


def test_the_point_being_restored_is_not_pruned(client, server, opened, store):
    client.settings.keep_checkpoints = 1
    rename(server, "Sofa", "Couch")
    first = call(server, "scene_save")["checkpoint"]["id"]
    rename(server, "Couch", "Bench")
    call(server, "scene_restore", checkpoint=first)
    assert "Sofa" in open_labels(server) and store.read(first) is not None


def test_packed_scenes_are_checked_to_the_end(tmp_path):
    whole = tmp_path / "whole.duf"
    whole.write_bytes(gzip.compress(json.dumps({"nodes": list(range(5000))}).encode()))
    cut = tmp_path / "cut.duf"
    cut.write_bytes(whole.read_bytes()[:-20])
    assert checkpoints.inspect_scene(whole)[1] is None
    assert "cut short" in checkpoints.inspect_scene(cut)[1]
    assert checkpoints.inspect_scene(tmp_path / "none.duf")[1] == "it is missing"


def test_a_full_disk_stops_the_save(server, opened, monkeypatch):
    before = opened.read_bytes()
    rename(server, "Sofa", "Couch")

    def full(source, target):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(checkpoints.shutil, "copyfile", full)
    assert "nothing was saved" in failure(server, "scene_save")[1]
    assert opened.read_bytes() == before
    call(server, "scene_save", checkpoint=False)
    assert "Couch" in labels(opened)


def test_keeper_stops_when_daz_cannot_be_marked_unsaved(client, opened, store, server):
    rename(server, "Sofa", "Couch")
    calls: list[str] = []

    async def daz(tool, args=None, timeout=None):
        calls.append(tool)
        out = client.run_tool(tool, args or {}, timeout)
        return {**out, "modified": False} if tool == "scene_checkpoint" else out

    from daz3d_mcp.cull_tools import Culler
    settings = Settings(checkpoint_minutes=0)
    keeper = Keeper(daz, Culler(daz), lambda: settings)
    first = anyio.run(keeper.before_risky, "run_script")
    assert "save it with scene_save" in first["warning"]
    calls.clear()
    assert anyio.run(keeper.before_risky, "run_script") is None and calls == []


def test_command_line_lists_and_deletes(opened, server, store, capsys):
    made = call(server, "scene_checkpoint", label="base")["checkpoint"]["id"]

    def run(*args: str) -> tuple[int, str]:
        with pytest.raises(SystemExit) as done:
            cli.main(["checkpoints", *args])
        return int(done.value.code or 0), capsys.readouterr().out

    code, text = run("--scene", str(opened))
    assert code == 0 and made in text and "base" in text
    assert json.loads(run("--json")[1])["checkpoints"][0]["id"] == made
    assert run("--delete", made)[0] == 0 and store.all() == []
    code, text = run("--delete", made, "--delete", "../..")
    assert code == 1 and "No restore point ../.." in text


def test_unsaved_state_survives_without_mark_changed_when_only_undo_marks(server, opened, monkeypatch):
    monkeypatch.setenv("DAZMCP_FAKE_UNDO_ONLY", "1")
    rename(server, "Sofa", "Couch")
    assert scene_state(server)["modified"] is True
    monkeypatch.setenv("DAZMCP_FAKE_NO_MARK_CHANGED", "1")
    made = call(server, "scene_checkpoint")
    assert "warning" not in made and scene_state(server)["modified"] is True
