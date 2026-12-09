from __future__ import annotations

import json

import anyio
import pytest
from mcp.types import CallToolRequest, CallToolRequestParams

from daz3d_mcp import cli
from daz3d_mcp.client import DazClient
from daz3d_mcp.server import create_server
from daz3d_mcp.settings import Settings
from daz3d_mcp.usage import UsageLog, catalog_size, read_calls, summarize


def call_raw(server, tool, **args):
    async def go():
        return await server._mcp_server.request_handlers[CallToolRequest](
            CallToolRequest(method="tools/call", params=CallToolRequestParams(name=tool, arguments=args)))
    return anyio.run(go).root


def test_calls_errors_retries_and_run_script_are_recorded(bridge, daz_home):
    server = create_server(DazClient(Settings(transport="http")))
    assert not call_raw(server, "scene_info").isError
    assert call_raw(server, "node_set", node="Nobody", visible=False).isError
    assert call_raw(server, "node_set", node="Nobody", visible=False).isError
    assert not call_raw(server, "run_script", code="return 1;").isError
    calls = read_calls(daz_home / "usage")
    assert [(c["tool"], c["ok"], c["error"], c["retry"]) for c in calls] == [
        ("scene_info", True, None, False), ("node_set", False, "not_found", False),
        ("node_set", False, "not_found", True), ("run_script", True, None, False)]
    assert calls[1]["args"] == ["node", "visible"]
    assert "Nobody" not in "".join(p.read_text() for p in (daz_home / "usage").iterdir())
    assert len({c["session"] for c in calls}) == 1

    data = summarize(calls)
    assert (data["calls"], data["errors"], data["retries"], data["run_script_calls"]) == (4, 2, 1, 1)
    assert data["run_script_share"] == 0.25 and data["error_codes"] == {"not_found": 2}
    assert data["tools"][0]["tool"] == "node_set"


def test_recording_can_be_turned_off(bridge, daz_home):
    server = create_server(DazClient(Settings(transport="http", record_usage=False)))
    call_raw(server, "scene_info")
    assert read_calls(daz_home / "usage") == []


def test_a_success_ends_the_retry_window(tmp_path):
    clock = [0.0]
    log = UsageLog(folder=tmp_path, clock=lambda: clock[0])
    log.record("render", 1, False, "dialog_open", [])
    clock[0] = 10
    assert log.record("render", 1, True, None, []).retry is True
    assert log.record("render", 1, True, None, []).retry is False
    log.record("render", 1, False, "x", [])
    clock[0] = 10 + 301
    assert log.record("render", 1, False, "x", []).retry is False


def test_catalog_size_measures_what_list_tools_returns(daz_home):
    server = create_server(DazClient(Settings(transport="http")))
    data = anyio.run(catalog_size, server)
    names = [t.name for t in anyio.run(server.list_tools)]
    assert data["tools"] == len(names) and "render_job_status" in names
    assert data["bytes"] > data["names_descriptions_inputs_bytes"] > data["input_schema_bytes"] > 0
    assert data["largest"][0]["bytes"] >= data["largest"][-1]["bytes"]


@pytest.mark.parametrize("command", [["catalog", "--json"], ["usage", "--json"], ["jobs", "--json"]])
def test_cli_reports(command, daz_home, capsys):
    if command[0] == "usage":
        UsageLog().record("scene_info", 0.2, True, None, [])
    with pytest.raises(SystemExit) as done:
        cli.main(command)
    assert done.value.code == 0
    data = json.loads(capsys.readouterr().out)
    key = {"catalog": "tools", "usage": "calls", "jobs": "jobs"}[command[0]]
    assert key in data
