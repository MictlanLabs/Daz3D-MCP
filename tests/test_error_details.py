from __future__ import annotations

import json

import anyio
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session

from daz3d_mcp.client import DazClient
from daz3d_mcp.errors import DazToolError, find_daz_error, readable_error
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from daz3d_mcp.transport import DazError


class FailingTransport:
    def __init__(self, error: dict[str, object]):
        self.error = error

    def execute(self, code: str, args: dict, timeout: float, rules: object = None) -> dict:
        return {"ok": False, "error": self.error, "log": []}

    def status(self) -> dict:
        return {"ok": True}


def _server(error: dict[str, object]):
    return create_server(DazClient(Settings(transport="http"), FailingTransport(error)))


def _call(server, tool: str, args: dict[str, object]):
    async def go():
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            return await session.call_tool(tool, args)
    return anyio.run(go)


NOT_FOUND = {"code": "not_found", "message": "No node labeled Genesis in the scene.",
             "details": {"ref": "Genesis", "candidates": ["Genesis 9", "Genesis 9 Shirt"],
                         "similar": ["Genesis 9", "Genesis 9 Shirt"]}}


def test_error_keeps_code_hint_details_and_candidates():
    result = _call(_server(NOT_FOUND), "node_set", {"node": "Genesis", "position": [0, 0, 0]})
    assert result.isError
    error = result.structuredContent["error"]
    assert error["code"] == "not_found"
    assert error["candidates"] == ["Genesis 9", "Genesis 9 Shirt"]
    assert error["details"]["ref"] == "Genesis"
    assert "scene_info" in error["hint"]
    text = result.content[0].text
    assert "[not_found]" in text and "Hint:" in text
    assert "Did you mean: Genesis 9, Genesis 9 Shirt?" in text
    assert '"candidates": ["Genesis 9", "Genesis 9 Shirt"]' in text
    assert text.count("Did you mean") == 1


def test_wrapped_errors_still_carry_the_details(tmp_path):
    server = _server(NOT_FOUND)
    result = _call(server, "render_animation", {"camera": "Genesis", "out_dir": str(tmp_path / "anim"),
                                                "video_format": "none"})
    assert result.isError
    assert result.structuredContent["error"]["candidates"] == ["Genesis 9", "Genesis 9 Shirt"]


def test_errors_without_daz_details_stay_plain():
    result = _call(_server(NOT_FOUND), "scene_open", {"path": "relative.duf"})
    assert result.isError
    assert result.structuredContent is None
    assert "absolute path" in result.content[0].text


def test_older_similar_details_become_candidates():
    error = {"code": "not_found", "message": "Missing.", "details": {"similar": ["Sofa"]}}
    result = _call(_server(error), "node_set", {"node": "Sof", "position": [0, 0, 0]})
    assert result.structuredContent["error"]["candidates"] == ["Sofa"]


def test_direct_calls_still_raise_tool_errors():
    server = _server(NOT_FOUND)

    async def go():
        await server.call_tool("node_set", {"node": "Genesis", "position": [0, 0, 0]})
    with pytest.raises(ToolError, match="Did you mean: Genesis 9"):
        anyio.run(go)


def test_find_daz_error_walks_the_chain():
    inner = DazToolError(DazError("not_found", "x", None, {"candidates": ["A"]}))
    try:
        try:
            raise inner
        except DazToolError as exc:
            raise ToolError(f"Frame 3 failed: {exc}") from exc
    except ToolError as outer:
        assert find_daz_error(outer) is inner
    assert find_daz_error(ToolError("plain")) is None


def test_log_wrapping_keeps_candidates():
    error = DazToolError(DazError("not_found", "x", None, {"details": {"candidates": ["A", "B"]}, "log": ["l"]}))
    assert error.candidates == ["A", "B"]
    text = readable_error(str(error), error)
    assert json.loads(text.split("Details: ", 1)[1])["log"] == ["l"]


def test_require_node_reports_candidates(bridge, scene_file):
    server = create_server(DazClient(Settings(transport="http")))
    _call(server, "scene_open", {"path": str(scene_file)})
    result = _call(server, "node_set", {"node": "Genesis", "position": [0, 0, 0]})
    assert result.isError
    error = result.structuredContent["error"]
    assert error["code"] == "not_found"
    assert "Genesis 9" in error["candidates"]
    assert error["details"]["ref"] == "Genesis"
    assert "Did you mean:" in result.content[0].text
