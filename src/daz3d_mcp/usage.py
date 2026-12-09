from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from daz3d_mcp.paths import config_dir

RETRY_WINDOW_SECONDS = 300.0
SCRIPT_TOOL = "run_script"
TOP_TOOLS = 10


def usage_dir() -> Path:
    return config_dir() / "usage"


@dataclass
class CallRecord:
    tool: str
    seconds: float
    ok: bool
    error: str | None
    retry: bool
    args: list[str]


@dataclass
class UsageLog:
    folder: Path | None = None
    clock: Callable[[], float] = time.time
    session: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    failed_at: dict[str, float] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def path(self) -> Path:
        return (self.folder or usage_dir()) / f"calls-{time.strftime('%Y%m%d', time.localtime(self.clock()))}.jsonl"

    def is_retry(self, tool: str) -> bool:
        last = self.failed_at.get(tool)
        return last is not None and self.clock() - last <= RETRY_WINDOW_SECONDS

    def record(self, tool: str, seconds: float, ok: bool, error: str | None, arg_names: Iterable[str]) -> CallRecord:
        with self.lock:
            entry = CallRecord(tool=tool, seconds=round(seconds, 3), ok=ok, error=error,
                               retry=self.is_retry(tool), args=sorted(arg_names))
            if ok:
                self.failed_at.pop(tool, None)
            else:
                self.failed_at[tool] = self.clock()
            line = {"time": round(self.clock(), 3), "session": self.session, "pid": os.getpid(),
                    "tool": entry.tool, "seconds": entry.seconds, "ok": entry.ok, "error": entry.error,
                    "retry": entry.retry, "args": entry.args}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(line, ensure_ascii=False) + "\n")
            except OSError:
                pass
            return entry


def read_calls(folder: Path | None = None, days: int | None = None, now: float | None = None) -> list[dict[str, object]]:
    base = folder or usage_dir()
    if not base.is_dir():
        return []
    since = (now or time.time()) - days * 86400 if days else None
    calls: list[dict[str, object]] = []
    for path in sorted(base.glob("calls-*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if not isinstance(data, dict) or not isinstance(data.get("tool"), str):
                continue
            stamp = data.get("time")
            if since is not None and isinstance(stamp, (int, float)) and stamp < since:
                continue
            calls.append(data)
    return calls


def summarize(calls: list[dict[str, object]]) -> dict[str, object]:
    per_tool: dict[str, dict[str, float]] = {}
    errors: dict[str, int] = {}
    sessions: set[str] = set()
    for c in calls:
        tool = str(c["tool"])
        stats = per_tool.setdefault(tool, {"calls": 0, "errors": 0, "retries": 0, "seconds": 0.0})
        stats["calls"] += 1
        stats["seconds"] += float(c.get("seconds") or 0)
        if not c.get("ok"):
            stats["errors"] += 1
            code = str(c.get("error") or "error")
            errors[code] = errors.get(code, 0) + 1
        if c.get("retry"):
            stats["retries"] += 1
        sessions.add(str(c.get("session")))
    total = sum(int(s["calls"]) for s in per_tool.values())
    retries = sum(int(s["retries"]) for s in per_tool.values())
    failed = sum(int(s["errors"]) for s in per_tool.values())
    scripts = int(per_tool.get(SCRIPT_TOOL, {}).get("calls", 0))
    tools = [{"tool": name, "calls": int(s["calls"]), "errors": int(s["errors"]), "retries": int(s["retries"]),
              "avg_seconds": round(s["seconds"] / s["calls"], 2) if s["calls"] else 0.0}
             for name, s in per_tool.items()]
    tools.sort(key=lambda t: (-int(t["calls"]), str(t["tool"])))
    return {
        "calls": total,
        "sessions": len(sessions),
        "calls_per_session": round(total / len(sessions), 1) if sessions else 0.0,
        "errors": failed,
        "retries": retries,
        "retry_rate": round(retries / total, 3) if total else 0.0,
        "run_script_calls": scripts,
        "run_script_share": round(scripts / total, 3) if total else 0.0,
        "distinct_tools": len(per_tool),
        "error_codes": dict(sorted(errors.items(), key=lambda kv: -kv[1])),
        "tools": tools,
    }


async def catalog_size(server: FastMCP) -> dict[str, object]:
    tools = await server.list_tools()
    rows = []
    for tool in tools:
        data = tool.model_dump(mode="json", exclude_none=True)
        rows.append({
            "tool": tool.name,
            "bytes": len(json.dumps(data, ensure_ascii=False).encode("utf-8")),
            "description_bytes": len((tool.description or "").encode("utf-8")),
            "input_schema_bytes": len(json.dumps(tool.inputSchema, ensure_ascii=False).encode("utf-8")),
            "output_schema_bytes": len(json.dumps(tool.outputSchema, ensure_ascii=False).encode("utf-8"))
            if tool.outputSchema else 0,
        })
    rows.sort(key=lambda r: -int(r["bytes"]))
    listing = [t.model_dump(mode="json", exclude_none=True) for t in tools]
    core = [{"name": t.name, "description": t.description, "inputSchema": t.inputSchema} for t in tools]
    return {
        "tools": len(tools),
        "bytes": len(json.dumps(listing, ensure_ascii=False).encode("utf-8")),
        "names_descriptions_inputs_bytes": len(json.dumps(core, ensure_ascii=False).encode("utf-8")),
        "description_bytes": sum(int(r["description_bytes"]) for r in rows),
        "input_schema_bytes": sum(int(r["input_schema_bytes"]) for r in rows),
        "output_schema_bytes": sum(int(r["output_schema_bytes"]) for r in rows),
        "largest": rows[:TOP_TOOLS],
    }
