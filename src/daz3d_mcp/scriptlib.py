"""Builds the DazScript code sent to Daz Studio for each tool."""

from __future__ import annotations

import re
from functools import lru_cache

from daz3d_mcp.paths import scripts_dir

ENTRY_FUNCTION = "dazmcp_entry"
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

# Scripts that run without an undo block (see "changes" in core.dsa). Every other script, run_script
# included, runs inside one, so what it changes counts as unsaved work in Daz Studio. A script that
# only reads in some calls skips it with dazmcpReadOnly(args) (wearable_refit check, dforce info).
UNTRACKED_SCRIPTS = frozenset({
    # They only read the scene. Some move the timeline to look at a frame and back, which Daz Studio
    # would count as a change.
    "status", "scene_info", "figure_info", "material_list", "morph_list", "content_libraries",
    "prop_surfaces", "fit_check", "anim_keys_get", "anim_sample", "anim_skeleton", "viewport_capture",
    # They clear, open or save the scene, or keep restore points, and set its saved state themselves.
    "scene_new", "scene_open", "scene_save", "scene_checkpoint", "checkpoint_settle",
    # They change the scene only for a render and put it back afterwards (render keeps its render settings
    # in an undo block of their own).
    "render", "render_cull",
})


def _header(tool: str, track: bool) -> str:
    return f'DazMcp.TOOL = "{tool}";\nDazMcp.TRACK_CHANGES = {"true" if track else "false"};'


@lru_cache(maxsize=None)
def _read(relative: str) -> str:
    return (scripts_dir() / relative).read_text(encoding="utf-8")


def available_tools() -> list[str]:
    return sorted(p.stem for p in (scripts_dir() / "tools").glob("*.dsa"))


def build_tool_code(tool: str) -> str:
    """core library + tool script + entry point, as one program."""
    if not _TOOL_NAME.match(tool):
        raise ValueError(f"Invalid tool name: {tool!r}")
    path = scripts_dir() / "tools" / f"{tool}.dsa"
    if not path.is_file():
        raise ValueError(f"Unknown DazScript tool: {tool}")
    return "\n".join(
        [
            _read("lib/core.dsa"),
            _header(tool, tool not in UNTRACKED_SCRIPTS),
            f"// ---- tool: {tool} ----",
            _read(f"tools/{tool}.dsa"),
            _read("lib/entry.dsa"),
        ]
    )


def build_user_code(code: str) -> str:
    """Wraps free-form agent code so it runs like a tool.

    The code runs as the body of dazmcpTool(args): it can read `args`, call
    DazMcp.log(...) and `return` a JSON-serializable value.
    """
    return "\n".join(
        [
            _read("lib/core.dsa"),
            _header("run_script", True),
            "// ---- run_script ----",
            "function dazmcpTool(args) {",
            code,
            "}",
            _read("lib/entry.dsa"),
        ]
    )
