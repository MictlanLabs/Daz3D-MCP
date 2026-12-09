from __future__ import annotations

import json
import time

import anyio
import pytest
from mcp.types import CallToolRequest, CallToolRequestParams

from daz3d_mcp import jobs
from daz3d_mcp.client import DazClient
from daz3d_mcp.jobs import JobStore
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from test_dialogue_scenes import BEATS, G9, add_eyes


class StoppingClient(DazClient):
    def __init__(self, stop_after: int) -> None:
        super().__init__(Settings(transport="http"))
        self.stop_after = stop_after
        self.renders = 0

    def run_tool(self, tool, args=None, timeout=None):
        out = super().run_tool(tool, args, timeout)
        if tool == "render":
            self.renders += 1
            if self.renders == self.stop_after:
                JobStore().request_stop(None)
        return out


def call(server, tool, **args):
    async def go():
        return await server.call_tool(tool, args)
    result = anyio.run(go)
    content = result[0] if isinstance(result, tuple) else result
    texts = [c.text for c in content if getattr(c, "type", "") == "text"]
    return json.loads(texts[-1])


def call_raw(server, tool, **args):
    async def go():
        return await server._mcp_server.request_handlers[CallToolRequest](
            CallToolRequest(method="tools/call", params=CallToolRequestParams(name=tool, arguments=args)))
    return anyio.run(go).root


def animated_scene(server):
    call(server, "camera_create", label="Cam", position=[0, 150, 300], look_at=[0, 100, 0])
    call(server, "anim_timeline", end_frame=5)


def test_render_animation_is_a_job_another_client_can_read(bridge, daz_home, tmp_path):
    server = create_server(DazClient(Settings(transport="http")))
    animated_scene(server)
    res = call(server, "render_animation", camera="Cam", max_time=5, out_dir=str(tmp_path / "a"),
               video_format="none", previews=0)
    job_id = res["job_id"]
    assert job_id.startswith("anim-")

    other = create_server(DazClient(Settings(transport="http")))
    status = call(other, "render_job_status", job_id=job_id)
    assert (status["status"], status["done"], status["total"], status["rendered"]) == ("done", 6, 6, 6)
    assert status["folder"] == (tmp_path / "a").as_posix() and status["tool"] == "render_animation"
    listing = call(other, "render_job_status")
    assert listing["running"] is None and listing["jobs"][0]["id"] == job_id
    assert not (daz_home / "jobs" / "active.lock").exists()


def test_stop_ends_the_animation_after_the_frame_in_progress(bridge, daz_home, tmp_path):
    server = create_server(StoppingClient(stop_after=2))
    animated_scene(server)
    out = tmp_path / "walk"
    res = call(server, "render_animation", camera="Cam", max_time=5, out_dir=str(out), previews=0)
    assert (res["stopped"], res["rendered"], res["remaining"], res["video"]) == (True, 2, 4, None)
    assert sorted(p.name for p in out.glob("*.png")) == ["frame_0000.png", "frame_0001.png"]
    status = JobStore().read(res["job_id"])
    assert (status["status"], status["done"], status["remaining"]) == ("stopped", 2, 4)
    assert not list((daz_home / "jobs").glob("*.stop"))

    again = call(server, "render_animation", camera="Cam", max_time=5, out_dir=str(out), previews=0,
                 video_format="none")
    assert (again["rendered"], again["kept"]) == (4, 2) and "stopped" not in again


def test_a_running_job_owns_camera_and_scene(bridge, daz_home, tmp_path):
    server = create_server(DazClient(Settings(transport="http")))
    animated_scene(server)
    job = JobStore().start("render_shots", tmp_path / "shots", 4)
    try:
        for tool, args in (("scene_new", {}), ("scene_open", {"path": str(tmp_path / "x.duf")}),
                           ("render", {"max_time": 5}), ("render_settings", {"width": 320}),
                           ("render_animation", {"video_format": "none"}),
                           ("render_cull", {"action": "hide", "camera": "Cam"})):
            result = call_raw(server, tool, **args)
            assert result.isError, tool
            error = result.structuredContent["error"]
            assert error["code"] == "render_job_running", tool
            assert error["details"]["id"] == job.id
        assert "width" in call(server, "render_settings")
        stopping = call(server, "render_job_stop")
        assert stopping["stopping"] == job.id and stopping["job"]["status"] == "stopping"
        assert call(server, "render_job_status", job_id=job.id)["stop_requested"] is True
        assert job.stop_requested()
    finally:
        job.finish(jobs.STOPPED)
    assert call(server, "render_job_status", job_id=job.id)["status"] == "stopped"
    assert call(server, "render_settings", width=320)["width"] == 320


def test_a_job_whose_server_died_is_abandoned_and_blocks_nothing(tmp_path):
    clock = [1000.0]
    store = JobStore(tmp_path / "jobs", clock=lambda: clock[0], heartbeat_seconds=3600)
    job = store.start("render_animation", tmp_path / "out", 10)
    job.halt.set()
    clock[0] += jobs.STALE_AFTER_SECONDS + 1
    status = store.read(job.id)
    assert status["status"] == jobs.ABANDONED and "out_dir" in status["note"]
    assert store.live() is None
    store.ensure_idle("render")
    second = store.start("render_animation", tmp_path / "out", 10)
    assert (store.folder / "active.lock").read_text() == second.id
    second.finish(jobs.DONE)


def test_job_records_failures_and_cancellations(tmp_path):
    store = JobStore(tmp_path / "jobs")
    with pytest.raises(RuntimeError):
        with store.running("render_animation", tmp_path, 3) as job:
            raise RuntimeError("Frame 2 failed")
    assert store.read(job.id)["status"] == jobs.FAILED
    assert store.read(job.id)["error"] == "Frame 2 failed"

    class Cancelled(BaseException):
        pass

    with pytest.raises(Cancelled):
        with store.running("render_shots", tmp_path, 3) as cancelled:
            raise Cancelled()
    assert store.read(cancelled.id)["status"] == jobs.CANCELLED
    assert store.live() is None


def test_unknown_ids_and_stop_without_a_job(tmp_path):
    store = JobStore(tmp_path / "jobs")
    assert store.read("../../etc/passwd") is None
    assert store.request_stop(None)["stopping"] is None
    with pytest.raises(Exception, match="No render job"):
        store.request_stop("anim-missing")


def test_heartbeat_keeps_a_long_frame_alive(tmp_path):
    store = JobStore(tmp_path / "jobs", heartbeat_seconds=0.05)
    job = store.start("render_animation", tmp_path, 1)
    first = json.loads(store.path(job.id).read_text())["heartbeat"]
    time.sleep(0.3)
    assert json.loads(store.path(job.id).read_text())["heartbeat"] > first
    job.finish(jobs.DONE)


@pytest.fixture
def dialogue(bridge, content_library):
    c = StoppingClient(stop_after=1)
    for label, x, yaw in (("Ana", -50, 70), ("Beto", 50, -70)):
        c.run_tool("content_load", {"path": (content_library / G9).as_posix(), "kind": "figure"})
        c.run_tool("node_set", {"node": "Genesis 9", "label": label, "position": [x, 0, 0],
                                "rotation": [0, yaw, 0]})
        add_eyes(bridge, label)
    c.run_tool("render_settings", {"width": 640, "height": 360})
    return c


def test_stop_ends_render_shots_after_the_beat_in_progress(dialogue, daz_home, tmp_path):
    server = create_server(dialogue)
    out = tmp_path / "escena"
    res = call(server, "render_shots", beats=BEATS, out_dir=out.as_posix(), previews=0, max_time=3)
    assert (res["stopped"], res["rendered"], res["remaining"], res["kept"]) == (True, 1, 2, 0)
    assert not (out / "shots.json").exists()
    assert JobStore().read(res["job_id"])["status"] == "stopped"
    dialogue.stop_after = 0
    again = call(server, "render_shots", beats=BEATS, out_dir=out.as_posix(), previews=0, max_time=3)
    assert (again["rendered"], again["kept"]) == (2, 1)
    assert (out / "shots.json").exists()
