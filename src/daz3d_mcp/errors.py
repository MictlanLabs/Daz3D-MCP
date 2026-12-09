from __future__ import annotations

import json

from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from daz3d_mcp.transport import DazError, candidates_of

MAX_DETAILS_TEXT = 2000


class DazToolError(ToolError):
    def __init__(self, error: DazError, message: str | None = None):
        super().__init__(message or str(error))
        self.code = error.code
        self.message = error.message
        self.hint = error.hint
        self.details = error.details
        self.candidates = candidates_of(error.details)

    def payload(self) -> dict[str, object]:
        out: dict[str, object] = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        if self.candidates:
            out["candidates"] = self.candidates
        if self.details is not None:
            out["details"] = self.details
        return out


def find_daz_error(exc: BaseException) -> DazToolError | None:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, DazToolError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def readable_error(text: str, error: DazToolError) -> str:
    lines = [text]
    if error.candidates and "Did you mean" not in text:
        lines.append("Did you mean: " + ", ".join(error.candidates) + "?")
    if error.details is not None:
        details = json.dumps(error.details, ensure_ascii=False, default=str)
        if len(details) > MAX_DETAILS_TEXT:
            details = details[:MAX_DETAILS_TEXT] + "..."
        lines.append("Details: " + details)
    return "\n".join(lines)


def error_result(text: str, error: DazToolError) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=readable_error(text, error))],
                          structuredContent={"error": error.payload()}, isError=True)
