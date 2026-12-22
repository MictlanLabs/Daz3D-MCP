from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import anyio
import pytest

from daz3d_mcp import sprite_tools
from daz3d_mcp.client import DazClient
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from daz3d_mcp.sprite_tools import (Measure, SpriteFace, SpriteFilter, SpriteOutfit, SpritePose, in_picture,
                                    opaque_top_row, plan_camera, renpy_tag, sprite_plan)

G9 = "People/Genesis 9/Genesis 9.duf"
SHIRT = "People/Genesis 9/Clothing/Basic Wear/Basic Wear Shirt.duf"
PANTS = "People/Genesis 9/Clothing/Basic Wear/Basic Wear Pants.duf"
DRESS = "People/Genesis 9/Clothing/Summer Dress/Summer Dress.duf"
HAIR = "People/Genesis 9/Hair/Short Bob Hair.duf"
STANDING = "People/Genesis 9/Poses/Standing Casual.duf"
CROSSED = "People/Genesis 9/Poses/Arms Crossed.duf"
CHAIR = "Props/Furniture/Wooden Chair.duf"


class Agent:
    def __init__(self, client: DazClient) -> None:
        self.server = create_server(client)
        self.lib = Path()
        self.images: list[str] = []

    def __call__(self, _tool: str, **args: object) -> dict:
        async def go() -> object:
            return await self.server.call_tool(_tool, args)
        result = anyio.run(go)
        content = result[0] if isinstance(result, tuple) else result
        texts = [c.text for c in content if getattr(c, "type", "") == "text"]
        self.images = [t for t in texts[:-1]]
        return json.loads(texts[-1])


@pytest.fixture
def agent(bridge, content_library) -> Agent:
    a = Agent(DazClient(Settings(transport="http")))
    a.lib = content_library
    return a


def load(agent: Agent, rel: str, target: str | None = None) -> str:
    args: dict[str, object] = {"path": (agent.lib / rel).as_posix()}
    if target:
        args["target"] = target
    added = agent("content_load", **args).get("added") or []
    return str(added[0]["label"]) if added else ""


def dressed_ana(agent: Agent) -> None:
    label = load(agent, G9)
    agent("node_set", node=label, label="Ana")
    for rel in (SHIRT, PANTS, DRESS, HAIR):
        load(agent, rel, "Ana")


def state(bridge) -> dict:
    return json.loads(bridge.state.read_text())


def node(bridge, label: str) -> dict:
    return next(n for n in state(bridge)["nodes"] if n.get("label") == label)


def bone(bridge, name: str) -> list[float]:
    ana = node(bridge, "Ana")
    found = next(n for n in state(bridge)["nodes"] if n.get("class") == "DzBone" and n.get("skel") == ana["id"]
                 and n.get("name") == name)
    return found.get("rotation") or [0, 0, 0]


def ana_render(entry: dict) -> dict:
    return next(f for f in entry["figures"] if f["label"] == "Ana")


def outfits() -> list[dict[str, object]]:
    return [{"name": "casual", "wear": ["Basic Wear Shirt", "Basic Wear Pants"]},
            {"name": "dress", "wear": ["Summer Dress"]}]


def poses(agent: Agent) -> list[dict[str, object]]:
    return [{"name": "standing", "preset": STANDING}, {"name": "crossed", "preset": (agent.lib / CROSSED).as_posix()}]


def png(path: Path, rows: list[bytes], width: int, color: int = 6, depth: int = 8) -> Path:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    header = struct.pack(">IIBBBBB", width, len(rows), depth, color, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows)))
                     + chunk(b"IEND", b""))
    return path


def test_plan_names_sprites_the_renpy_way() -> None:
    plan = sprite_plan("alex", [SpriteOutfit(name="casual", wear=[]), SpriteOutfit(name="work", wear=[])],
                       [SpritePose(name="standing", reset=True)],
                       [SpriteFace(name="happy", expression="smile"), SpriteFace(name="sad", expression="sad")])
    assert [s.file for s in plan] == ["alex casual standing happy.png", "alex casual standing sad.png",
                                      "alex work standing happy.png", "alex work standing sad.png"]
    assert sprite_plan("alex", None, None, [SpriteFace(name="Smile", expression="smile")])[0].file == "alex smile.png"
    assert [s.file for s in sprite_plan("alex", None, None, None)] == ["alex.png"]


def test_plan_filters_and_refuses_clashing_names() -> None:
    faces = [SpriteFace(name="happy", expression="smile"), SpriteFace(name="sad", expression="sad")]
    wear = [SpriteOutfit(name="casual", wear=[]), SpriteOutfit(name="work", wear=[])]
    picked = sprite_plan("alex", wear, None, faces, [SpriteFilter(outfit="work"), SpriteFilter(expression="happy")])
    assert [s.file for s in picked] == ["alex casual happy.png", "alex work happy.png", "alex work sad.png"]
    with pytest.raises(Exception, match="already used"):
        sprite_plan("alex", [SpriteOutfit(name="happy", wear=[])], None, faces)
    with pytest.raises(Exception, match="already used"):
        sprite_plan("alex", None, None, [SpriteFace(name="alex", expression="smile")])
    with pytest.raises(Exception, match="not one of them"):
        sprite_plan("alex", wear, None, faces, [SpriteFilter(pose="sitting")])
    with pytest.raises(Exception, match="same as the starting pose"):
        sprite_plan("alex", None, [SpritePose(name="a", reset=True), SpritePose(name="b")], None)
    assert renpy_tag("Alex Ropa (G9)") == "alex_ropa_g9"


def test_camera_plan_fits_every_pose_and_keeps_width_tight() -> None:
    standing = Measure((-25.0, 0.0, -15.0), (25.0, 180.0, 18.0), {"knee": 52.0, "waist": 106.0}, (0.0, 0.0, 1.0))
    arms_out = Measure((-80.0, 0.0, -15.0), (80.0, 175.0, 18.0), {"knee": 50.0, "waist": 104.0}, (0.0, 0.0, 1.0))
    plan = plan_camera([standing, arms_out], "full_body", 85, 0.04, 1080, None, 0)
    assert plan.height == 1080 and plan.width % 2 == 0
    assert 0.9 < plan.width / 1080 / ((160 + 2 * 7.2) / (180 + 2 * 7.2)) < 1.02
    assert plan.rotation == (0.0, 0.0, 0.0) and plan.position[2] > 18
    assert abs(plan.position[1] - 90) < 0.01 and abs(plan.position[0]) < 0.01
    for m in (standing, arms_out):
        assert in_picture(plan.view, m.low, m.high)
    view = plan.view
    top = ((0.0 - view.position[0]), 180 * 1.04 + 0.5 - view.position[1], 18.0 - view.position[2])
    assert top[1] / -top[2] > view.tan_y
    waist = plan_camera([standing, arms_out], "waist_up", 85, 0.04, 1080, None, 0)
    assert waist.bottom == 104.0 and waist.position[2] < plan.position[2]
    side = plan_camera([standing], "full_body", 85, 0.04, 1080, None, 90)
    assert abs(side.rotation[1] - 90) < 1e-6 and side.position[0] > 15


def test_in_picture_tells_what_the_camera_sees() -> None:
    plan = plan_camera([Measure((-25.0, 0.0, -15.0), (25.0, 180.0, 18.0), {}, (0.0, 0.0, 1.0))], "full_body", 85,
                       0.04, 1080, None, 0)
    assert in_picture(plan.view, (-500.0, -1.0, -500.0), (500.0, 0.0, 500.0))
    assert not in_picture(plan.view, (300.0, 0.0, -50.0), (350.0, 90.0, 0.0))
    assert not in_picture(plan.view, (-50.0, 0.0, plan.position[2] + 50), (50.0, 200.0, plan.position[2] + 100))


def test_opaque_top_row_reads_png_alpha(tmp_path) -> None:
    clear = bytes([10, 20, 30, 0]) * 4
    solid = bytes([10, 20, 30, 255]) * 4
    assert opaque_top_row(png(tmp_path / "a.png", [b"\x00" + clear, b"\x00" + solid], 4)) is False
    assert opaque_top_row(png(tmp_path / "b.png", [b"\x00" + solid, b"\x00" + clear], 4)) is True
    sub = bytes([10, 20, 30, 255]) + bytes([0, 0, 0, 0]) * 3
    assert opaque_top_row(png(tmp_path / "c.png", [b"\x01" + sub], 4)) is True
    assert opaque_top_row(png(tmp_path / "d.png", [b"\x00" + bytes([1, 2, 3]) * 4], 4, color=2)) is True
    assert opaque_top_row(png(tmp_path / "e.png", [b"\x00" + bytes([0, 0]) * 4], 4, color=4)) is False
    (tmp_path / "f.png").write_bytes(b"not a png")
    assert opaque_top_row(tmp_path / "f.png") is None


def test_render_sprites_batch(agent, bridge, tmp_path) -> None:
    dressed_ana(agent)
    agent("face_expression", figure="Ana", values={"Jaw Open": 0.2})
    agent("pose_bones", figure="Ana", bones={"head": [0, 12, 0]})
    out = tmp_path / "images" / "ana"
    result = agent("render_sprites", figure="Ana", outfits=outfits(), poses=poses(agent),
                   expressions=["neutral", {"name": "open", "expression": "mouth_open"}], max_time=5,
                   out_dir=out.as_posix(), previews=2)
    assert result["sprites"] == 8 and result["rendered"] == 8 and result["kept"] == 0
    assert result["tag"] == "ana" and result["background"] == "transparent"
    assert result["camera"]["label"] == "Sprite Camera" and result["camera"]["created"] is True
    assert result["examples"][:2] == ["ana casual standing neutral.png", "ana casual standing open.png"]
    assert result["renpy"]["show"] == "show ana casual standing neutral"
    assert "warnings" not in result
    assert len(agent.images) == 2
    assert sorted(p.name for p in out.glob("*.png")) == sorted(
        f"ana {o} {p} {e}.png"
        for o in ("casual", "dress") for p in ("standing", "crossed") for e in ("neutral", "open"))
    renders = state(bridge)["renders"]
    assert len(renders) == 8
    width, height = result["size"]
    assert height == 1080 and width % 2 == 0 and width < height
    for entry in renders:
        ana = ana_render(entry)
        name = Path(entry["file"]).stem.split(" ")
        assert entry["camera"] == "Sprite Camera" and entry["draw_dome"] is False and entry["draw_ground"] is False
        assert entry["width"] == width and entry["height"] == height
        assert ana["corners_in_frame"] == 8
        expected = {"casual": ["Basic Wear Shirt", "Basic Wear Pants"], "dress": ["Summer Dress"]}[name[1]]
        assert sorted(ana["showing"]) == sorted(expected + ["Short Bob Hair"])
        if name[2] == "standing":
            assert ana["pose"]["l_upperarm"] == [0, 0, -65] and ana["pose"]["head"] == [-5, 10, 0]
        else:
            assert ana["pose"]["l_forearm"] == [0, -110, 0] and ana["pose"]["head"] == [0, 12, 0]
            assert "l_thigh" not in ana["pose"]
        assert ana["face"] == ({"Jaw Open": 0.55} if name[3] == "open" else {})
    assert node(bridge, "Basic Wear Shirt").get("visible", True) is True
    assert node(bridge, "Summer Dress").get("visible", True) is True
    assert state(bridge)["renderProps"]["Draw Dome"]["value"] is True
    assert state(bridge)["renderProps"]["Draw Ground"]["value"] is True
    assert bone(bridge, "head") == [0, 12, 0] and bone(bridge, "l_upperarm") == [0, 0, 0]
    jaw = next(m for m in node(bridge, "Ana")["morphs"] if m["label"] == "Jaw Open")
    assert jaw["value"] == 0.2
    sheet = json.loads((out / "sprites.json").read_text())
    assert sheet["tag"] == "ana" and len(sheet["sprites"]) == 8
    assert sheet["sprites"][0] == {"file": "ana casual standing neutral.png", "image": "ana casual standing neutral",
                                   "outfit": "casual", "pose": "standing", "expression": "neutral", "exists": True}

    again = agent("render_sprites", figure="Ana", outfits=outfits(), poses=poses(agent),
                  expressions=["neutral", {"name": "open", "expression": "mouth_open"}], max_time=5,
                  out_dir=out.as_posix())
    assert again["rendered"] == 0 and again["kept"] == 8
    assert len(state(bridge)["renders"]) == 8

    slower = agent("render_sprites", figure="Ana", outfits=outfits(), poses=poses(agent),
                   expressions=["neutral", {"name": "open", "expression": "mouth_open"}], max_time=9,
                   out_dir=out.as_posix(), only=[{"outfit": "dress", "expression": "open"}])
    assert slower["sprites"] == 2 and slower["rendered"] == 2 and slower["redone_out_of_date"] == 2
    assert slower["camera"]["position"] == result["camera"]["position"]


def test_render_sprites_isolates_what_the_camera_sees(agent, bridge, tmp_path) -> None:
    dressed_ana(agent)
    near = load(agent, CHAIR)
    agent("node_set", node=near, position=[0, 0, -60])
    far = load(agent, CHAIR)
    agent("node_set", node=far, label="Far Chair", position=[0, 0, 2000])
    result = agent("render_sprites", figure="Ana", expressions=["smile"], max_time=5,
                   out_dir=(tmp_path / "s").as_posix())
    assert result["isolated"] == ["Wooden Chair"]
    entry = state(bridge)["renders"][-1]
    assert "Wooden Chair" in entry["not_in_render"] and "Far Chair" not in entry["not_in_render"]
    assert node(bridge, "Wooden Chair").get("render_visible", True) is True
    assert (tmp_path / "s" / "ana smile.png").is_file()

    kept_in = agent("render_sprites", figure="Ana", expressions=["sad"], max_time=5, isolate=False,
                    background="scene", out_dir=(tmp_path / "t").as_posix())
    assert "isolated" not in kept_in
    entry = state(bridge)["renders"][-1]
    assert entry["not_in_render"] == [] and entry["draw_dome"] is True
    assert "warnings" not in kept_in


def test_render_sprites_framings_and_camera_reuse(agent, bridge, tmp_path) -> None:
    dressed_ana(agent)
    waist = agent("render_sprites", figure="Ana", framing="waist_up", height=600, max_time=5, tag="ana_top",
                  out_dir=(tmp_path / "w").as_posix())
    assert waist["framing"]["bottom_cm"] == 106 and waist["size"][1] == 600
    assert (tmp_path / "w" / "ana_top.png").is_file()
    full = agent("render_sprites", figure="Ana", camera="Full Cam", max_time=5, out_dir=(tmp_path / "f").as_posix())
    assert full["camera"]["position"][2] > waist["camera"]["position"][2]
    reuse = agent("render_sprites", figure="Ana", framing="camera", camera="Full Cam", expressions=["sad"],
                  max_time=5, out_dir=(tmp_path / "r").as_posix())
    assert reuse["framing"] == {"mode": "camera"} and reuse["camera"]["position"] == full["camera"]["position"]
    assert reuse["size"] == full["size"]
    assert state(bridge)["renders"][-1]["camera"] == "Full Cam"


def test_render_sprites_puts_the_scene_back_when_a_render_fails(agent, bridge, tmp_path, monkeypatch) -> None:
    dressed_ana(agent)
    monkeypatch.setenv("DAZMCP_FAKE_EMPTY_RENDER_FRAME", "0")
    with pytest.raises(Exception, match="failed"):
        agent("render_sprites", figure="Ana", outfits=outfits(), poses=poses(agent), max_time=5,
              out_dir=(tmp_path / "x").as_posix())
    monkeypatch.delenv("DAZMCP_FAKE_EMPTY_RENDER_FRAME")
    assert node(bridge, "Summer Dress").get("visible", True) is True
    assert state(bridge)["renderProps"]["Draw Dome"]["value"] is True
    assert bone(bridge, "l_upperarm") == [0, 0, 0]
    status = agent("render_job_status")
    assert status["running"] is None and status["jobs"][0]["status"] == "failed"


def test_render_sprites_checks_its_input(agent, bridge, tmp_path) -> None:
    dressed_ana(agent)
    with pytest.raises(Exception, match="No node labeled Jacket"):
        agent("render_sprites", figure="Ana", outfits=[{"name": "coat", "wear": ["Jacket"]}],
              out_dir=(tmp_path / "a").as_posix())
    with pytest.raises(Exception, match="not a pose preset"):
        agent("render_sprites", figure="Ana", poses=[{"name": "x", "preset": SHIRT}],
              out_dir=(tmp_path / "b").as_posix())
    with pytest.raises(Exception, match="fitted to Ana"):
        agent("render_sprites", figure="Summer Dress", out_dir=(tmp_path / "c").as_posix())
    with pytest.raises(Exception, match="already used"):
        agent("render_sprites", figure="Ana", poses=[{"name": "smile", "reset": True}], expressions=["smile"])
    assert state(bridge)["renders"] == []


def test_render_sprites_is_listed_for_agents() -> None:
    server = create_server(DazClient(Settings(transport="http")))
    tools = anyio.run(server.list_tools)
    assert "render_sprites" in {t.name for t in tools}
    assert sprite_tools.MAX_SPRITES == 500
