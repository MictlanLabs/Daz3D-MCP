from __future__ import annotations

import json
import struct
import subprocess
import zlib
from pathlib import Path

import anyio
import pytest

from daz3d_mcp import loop_tools, scene_tools, video
from daz3d_mcp.client import DazClient
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings

G9 = "People/Genesis 9/Genesis 9.duf"
HAS_FFMPEG = video.find_ffmpeg() is not None


class Agent:
    def __init__(self, client: DazClient) -> None:
        self.server = create_server(client)
        self.lib = Path()

    def __call__(self, _tool: str, **args: object) -> dict:
        async def go() -> object:
            return await self.server.call_tool(_tool, args)
        result = anyio.run(go)
        content = result[0] if isinstance(result, tuple) else result
        texts = [c.text for c in content if getattr(c, "type", "") == "text"]
        return json.loads(texts[-1])


@pytest.fixture
def agent(bridge, content_library, monkeypatch) -> Agent:
    monkeypatch.delenv("DAZ3D_MCP_FFMPEG", raising=False)
    a = Agent(DazClient(Settings(transport="http")))
    a.lib = content_library
    return a


def renders(bridge) -> list[dict]:
    return json.loads(bridge.state.read_text())["renders"]


def figure(agent: Agent, label: str = "Ana") -> str:
    added = agent("content_load", path=(agent.lib / G9).as_posix())["added"][0]
    agent("node_set", node=added["label"], label=label)
    return label


def rows_at(agent: Agent, node: str, frames: list[int]) -> dict:
    return agent("anim_keys_get", node=node, at_frames=frames)["tracks"]


def png(path: Path, w: int = 64, h: int = 36, shade: int = 0, alpha: int | None = None) -> None:
    pixel = bytes([shade, 80, 160]) if alpha is None else bytes([shade, 80, 160, alpha])
    raw = b"".join(b"\x00" + pixel * w for _ in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    color_type = 2 if alpha is None else 6
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def frame_hashes(clip: Path) -> list[str]:
    ffmpeg = video.find_ffmpeg()
    assert ffmpeg
    out = subprocess.run([ffmpeg, "-v", "error", "-i", str(clip), "-f", "framemd5", "-"],
                         capture_output=True, text=True, check=True).stdout
    return [line.split(",")[-1].strip() for line in out.splitlines() if not line.startswith("#")]


def probe(clip: Path) -> list[str]:
    ffmpeg = video.find_ffmpeg()
    assert ffmpeg
    ffprobe = str(Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix))
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_name,width,height,pix_fmt",
                          "-of", "csv=p=0", str(clip)], capture_output=True, text=True, check=True).stdout
    return out.strip().split(",")


def test_offsets_land_on_the_start_pose_and_speed():
    for blend in (2, 3, 15, 40):
        out = loop_tools.offsets(12.0, 0.7, blend)
        assert len(out) == blend + 1
        assert out[0] == 0 and out[-1] == pytest.approx(12.0)
        assert out[-1] - out[-2] == pytest.approx(0.7)
        if blend >= 15:
            assert abs(out[1] - out[0]) < 12.0 / blend
    assert loop_tools.offsets(5.0, 3.0, 1) == [0.0, 5.0]


def test_close_axis_wraps_rotations_and_removes_travel():
    values = [170.0 + i * 2 for i in range(11)]
    closed = loop_tools.close_axis(values, "rotation", 4, True, False)
    assert loop_tools.difference("rotation", closed[0], closed[-1]) == pytest.approx(0, abs=1e-9)
    assert closed[:7] == values[:7]
    walk = [i * 10.0 for i in range(9)]
    flat = loop_tools.close_axis(walk, "position", 3, True, True)
    assert flat[0] == pytest.approx(flat[-1]) and max(abs(v) for v in flat) < 1e-9


def test_frames_sequences_and_camera_folders():
    assert scene_tools.animation_frames(0, 12, 2, "cycle") == [0, 2, 4, 6, 8, 10]
    assert scene_tools.animation_frames(0, 12, 2, "none")[-1] == 12
    with pytest.raises(Exception, match="multiple of step"):
        scene_tools.animation_frames(0, 13, 2, "cycle")
    with pytest.raises(Exception, match="two frames"):
        scene_tools.animation_frames(0, 1, 1, "cycle")
    assert scene_tools.loop_sequence([0, 1, 2, 3], "pingpong") == [0, 1, 2, 3, 2, 1]
    assert scene_tools.camera_folders(["Cam A", "cam_a", "#4f2/x", "..."]) == ["Cam_A", "cam_a-2", "4f2_x", "camera"]


def test_keys_get_at_frames_interpolates(agent):
    figure(agent)
    agent("anim_keys_set", node="Ana", keys=[{"frame": 0, "bones": {"head": [0, 0, 0]}},
                                              {"frame": 10, "bones": {"head": [0, 40, 0]}}])
    got = rows_at(agent, "Ana", [0, 5, 10, 15])
    assert got["bones"]["head"]["rotation"] == [[0, 0, 0, 0], [5, 0, 20, 0], [10, 0, 40, 0], [15, 0, 40, 0]]


def walk_in_a_circle(agent: Agent) -> None:
    agent("anim_keys_set", node="Ana", keys=[
        {"frame": 0, "bones": {"head": [0, 0, 0], "l_shin": [5, 0, 0]}, "bone_positions": {"hip": [0, 0, 0]},
         "morphs": {"Jaw Open": 0.3}},
        {"frame": 30, "bones": {"head": [0, 40, 0], "l_shin": [5, 0, 0]}, "bone_positions": {"hip": [0, 0, 50]},
         "morphs": {"Jaw Open": 0.6}},
        {"frame": 60, "bones": {"head": [10, 20, 0], "l_shin": [5, 0, 0]}, "bone_positions": {"hip": [0, 2, 100]},
         "morphs": {"Jaw Open": 0.2}},
    ])


def test_loop_close_dry_run_reports_the_gap_and_changes_nothing(agent):
    figure(agent)
    walk_in_a_circle(agent)
    before = rows_at(agent, "Ana", list(range(61)))
    res = agent("anim_loop_close", dry_run=True)
    assert res["dry_run"] is True and res["closed"] is False and res["range"] == [0, 60]
    channels = {g["channel"]: g for g in res["worst_before"]}
    assert channels["head.rotation.y"]["gap"] == pytest.approx(-20) and channels["head.rotation.y"]["unit"] == "deg"
    assert channels["hip.position.z"]["gap"] == pytest.approx(-100)
    assert "anim_loop_close" in res["note"]
    assert rows_at(agent, "Ana", list(range(61))) == before


def test_loop_close_matches_pose_and_speed_and_keeps_the_rest(agent):
    figure(agent)
    walk_in_a_circle(agent)
    before = rows_at(agent, "Ana", list(range(61)))
    res = agent("anim_loop_close", blend_frames=15, keep=["hip.position"])
    assert res["closed"] is True and res["blend_frames"] == 15 and res["items_rewritten"] == 2
    assert res["worst_after"] == []
    after = rows_at(agent, "Ana", list(range(61)))
    head0, head1 = before["bones"]["head"]["rotation"], after["bones"]["head"]["rotation"]
    assert head1[:46] == head0[:46]
    assert head1[60][1:] == pytest.approx(head1[0][1:], abs=1e-3)
    for axis in (1, 2):
        assert head1[60][axis] - head1[59][axis] == pytest.approx(head1[1][axis] - head1[0][axis], abs=1e-3)
    jaw = after["morphs"]["Jaw Open"]
    assert jaw[60][1] == pytest.approx(jaw[0][1], abs=1e-4) and jaw[:46] == before["morphs"]["Jaw Open"][:46]
    assert after["bones"]["hip"]["position"] == before["bones"]["hip"]["position"]
    assert after["bones"]["l_shin"]["rotation"] == before["bones"]["l_shin"]["rotation"]


def test_loop_close_in_place_walks_on_the_spot(agent):
    figure(agent)
    walk_in_a_circle(agent)
    res = agent("anim_loop_close", in_place=True)
    assert res["closed"] is True and res["blend_frames"] == 20
    hip = rows_at(agent, "Ana", [0, 30, 60])["bones"]["hip"]["position"]
    assert hip[0][3] == pytest.approx(0, abs=1e-3) and hip[2][3] == pytest.approx(0, abs=1e-3)
    assert hip[1][3] == pytest.approx(0, abs=1e-3)
    assert hip[2][2] == pytest.approx(hip[0][2], abs=1e-3)


def test_loop_close_needs_animation(agent):
    figure(agent)
    with pytest.raises(Exception, match="Nothing is animated"):
        agent("anim_loop_close")


def test_cycle_refuses_an_open_loop_and_renders_a_closed_one(agent, bridge, tmp_path):
    figure(agent)
    agent("anim_keys_set", node="Ana", keys=[{"frame": 0, "bones": {"head": [0, 0, 0]}},
                                              {"frame": 6, "bones": {"head": [0, 30, 0]}},
                                              {"frame": 12, "bones": {"head": [0, 10, 0]}}])
    out = tmp_path / "loop"
    with pytest.raises(Exception, match="anim_loop_close"):
        agent("render_animation", step=2, loop="cycle", out_dir=out.as_posix(), video_format="none", previews=0)
    assert renders(bridge) == []
    agent("anim_loop_close", blend_frames=4)
    res = agent("render_animation", step=2, loop="cycle", out_dir=out.as_posix(), video_format="none", previews=0)
    assert [r["frame"] for r in renders(bridge)] == [0, 2, 4, 6, 8, 10]
    assert (res["frames"], res["last_frame"], res["repeats_start_frame"], res["loop"]) == (6, 10, 12, "cycle")


def test_pingpong_plays_forward_then_back(agent, bridge, tmp_path, monkeypatch):
    seen: list[list[str]] = []

    def fake_encode(ffmpeg: str, frames: list[Path], out: Path, fps: float, fmt: str = "mp4", **extra: object) -> Path:
        seen.append([f.name for f in frames])
        out.write_bytes(b"video")
        return out
    monkeypatch.setattr(video, "find_ffmpeg", lambda configured=None: "ffmpeg")
    monkeypatch.setattr(video, "encode", fake_encode)
    monkeypatch.setattr(video, "codec_of", lambda ffmpeg, fmt: "vp9")
    agent("anim_timeline", end_frame=3)
    res = agent("render_animation", loop="pingpong", video_format="webm", out_dir=(tmp_path / "pp").as_posix(),
                previews=0, fps=10)
    assert seen == [[f"frame_{i:04d}.png" for i in (0, 1, 2, 3, 2, 1)]]
    assert (res["frames"], res["video_frames"], res["video_seconds"], res["video_codec"]) == (4, 6, 0.6, "vp9")
    assert [r["frame"] for r in renders(bridge)] == [0, 1, 2, 3]


def test_same_animation_from_several_cameras(agent, bridge, tmp_path):
    agent("camera_create", label="Cam A", position=[0, 150, 300], look_at=[0, 100, 0])
    agent("camera_create", label="Close Up", position=[0, 160, 80], look_at=[0, 160, 0])
    agent("anim_timeline", end_frame=2)
    out = tmp_path / "multi"
    with pytest.raises(Exception, match="No camera Nope"):
        agent("render_animation", cameras=["Cam A", "Nope"], out_dir=out.as_posix(), video_format="none")
    with pytest.raises(Exception, match="not both"):
        agent("render_animation", camera="Cam A", cameras=["Close Up"], out_dir=out.as_posix())
    assert renders(bridge) == []
    res = agent("render_animation", cameras=["Cam A", "Close Up"], out_dir=out.as_posix(), video_format="none",
                previews=1, max_time=5)
    done = renders(bridge)
    assert [(r["camera"], r["frame"]) for r in done] == [("Cam A", 0), ("Cam A", 1), ("Cam A", 2),
                                                         ("Close Up", 0), ("Close Up", 1), ("Close Up", 2)]
    assert res["rendered"] == 6 and [c["camera"] for c in res["cameras"]] == ["Cam A", "Close Up"]
    assert sorted(p.name for p in (out / "Cam_A").glob("*.png")) == [f"frame_{i:04d}.png" for i in range(3)]
    assert (out / "Close_Up" / "render-manifest.json").is_file()
    again = agent("render_animation", cameras=["Cam A", "Close Up"], out_dir=out.as_posix(), video_format="none",
                  previews=0, max_time=5)
    assert (again["rendered"], again["kept"]) == (0, 6) and len(renders(bridge)) == 6


def test_side_mask_needs_webm_and_png(agent, tmp_path):
    agent("anim_timeline", end_frame=2)
    with pytest.raises(Exception, match="webm"):
        agent("render_animation", side_mask=True, video_format="mp4", out_dir=tmp_path.as_posix())
    with pytest.raises(Exception, match="PNG"):
        agent("render_animation", side_mask=True, video_format="webm", image_format="jpg",
              out_dir=tmp_path.as_posix())


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg is needed to encode a video")
def test_render_animation_makes_a_webm_for_renpy(agent, tmp_path):
    agent("anim_timeline", end_frame=3)
    res = agent("render_animation", video_format="webm", side_mask=True, out_dir=(tmp_path / "w").as_posix(),
                previews=0)
    clip = Path(res["video"])
    assert clip.suffix == ".webm" and res["video_codec"] in ("vp9", "vp8") and res["video_frames"] == 4
    assert res["renpy"] == "Movie(play=\"frame.webm\", side_mask=True)"
    codec, width, height, pix_fmt = probe(clip)
    assert (codec, width, height, pix_fmt) == (res["video_codec"], "4", "2", "yuv420p")


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg is needed to encode a video")
@pytest.mark.parametrize("fps", [12, 23.976, 30])
def test_webm_shows_every_frame_once(tmp_path, fps):
    frames = []
    for i in range(6):
        p = tmp_path / f"f_{i:04d}.png"
        png(p, w=65, h=37, shade=i * 40)
        frames.append(p)
    out = video.encode(video.find_ffmpeg() or "", frames, tmp_path / "clip.webm", fps=fps, fmt="webm")
    hashes = frame_hashes(out)
    assert len(hashes) == 6 and len(set(hashes)) == 6
    assert probe(out)[1:] == ["66", "38", "yuv420p"]


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg is needed to encode a video")
def test_side_mask_puts_transparency_on_the_right(tmp_path):
    ffmpeg = video.find_ffmpeg() or ""
    frames = []
    for i, alpha in enumerate((0, 255)):
        p = tmp_path / f"a_{i}.png"
        png(p, w=40, h=20, shade=200, alpha=alpha)
        frames.append(p)
    out = video.encode(ffmpeg, frames, tmp_path / "masked.webm", fps=10, fmt="webm", side_mask=True)
    assert probe(out)[1:3] == ["80", "20"]
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    size = 80 * 20
    first, second = raw[:size], raw[size:2 * size]
    row = 10 * 80
    assert first[row + 60] < 30 and second[row + 60] > 225
    assert abs(first[row + 10] - second[row + 10]) < 30


def test_webm_falls_back_to_vp8_or_explains(monkeypatch):
    monkeypatch.setattr(video, "encoders", lambda ffmpeg: frozenset({"libvpx", "libx264"}))
    assert video.webm_encoder("ffmpeg") == "libvpx" and video.codec_of("ffmpeg", "webm") == "vp8"
    monkeypatch.setattr(video, "encoders", lambda ffmpeg: frozenset({"libx264"}))
    with pytest.raises(video.VideoError, match="VP9 or VP8"):
        video.webm_encoder("ffmpeg")
    with pytest.raises(video.VideoError, match="side_mask"):
        video.encode("ffmpeg", [Path("a.png")], Path("a.mp4"), fps=10, fmt="mp4", side_mask=True)
