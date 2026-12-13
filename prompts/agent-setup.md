# Set up Daz3D-MCP for the user

Reply in the user's language. Run each applicable command separately in
Windows PowerShell on the user's Daz Studio PC. If you lack
terminal access, explain that and share the [manual steps](https://github.com/MictlanLabs/Daz3D-MCP#install).
Never print tokens, credentials or complete client configuration files.

## 1. Check the PC and select the client

- Confirm Windows 10 or 11 x64 and Daz Studio 6 in its default location,
  usually `C:\Program Files\DAZ 3D\DAZStudio6\DAZStudio.exe`. Use the native
  Windows environment, including for the client's settings. If these checks
  fail, stop before making changes. If Daz Studio 6 is missing, direct the
  user to [Daz Studio](https://www.daz3d.com/get_studio).
- Use the client running this conversation unless the user named another.
  If unclear, ask which client to configure before changing anything.

| Client | Installer ID |
| --- | --- |
| Claude Code | `claude-code` |
| Codex | `codex` |
| Cursor | `cursor` |
| Antigravity | `antigravity` |
| Gemini CLI | `gemini-cli` |
| Claude Desktop | `claude-desktop` |
| Windsurf | `windsurf` |
| VS Code (Copilot) | `vscode` |

For other clients, use the [manual MCP settings](https://github.com/MictlanLabs/Daz3D-MCP#adding-it-by-hand)
in step 4. If the client cannot run local stdio servers, stop here.

## 2. Check uv

Run `uvx --version`. If it works, continue. If uv is missing, install it with
WinGet and let the user handle any Windows prompts.

```powershell
winget install --id=astral-sh.uv -e
```

If WinGet is unavailable, use the [official Windows installation instructions](https://docs.astral.sh/uv/getting-started/installation/).
Refresh the shell's PATH or open a fresh terminal and check `uvx --version`
again. If it still fails, resolve that before continuing. The client will
also need to find `uvx` after restart.

## 3. Install the bridge

If Daz Studio is running and `plugins\dsp_dazmcp_bridge.dll` exists in its
installation folder, run `uvx daz3d-mcp doctor` first. If the bridge and
Daz Studio respond as described in step 5, skip to step 4.

If you need to install the plugin and Daz Studio is open, ask the user to
save their work and close it. Wait for it to exit. Never force it to quit.

Tell the user that Windows may ask for administrator permission to copy the
plugin into Daz Studio. Run this as the current user with Daz Studio closed.

```powershell
uvx daz3d-mcp setup
```

This downloads the matching bridge from the project's GitHub release. If it
fails, report the cause and resolve it before continuing. Leave any permission
decision to the user. Do not bypass a refusal or switch to experimental
`--no-plugin` mode automatically.

## 4. Register the server and skills

Use the ID selected in step 1 in place of `codex` below. If the client
already has a customized `daz3d` entry, check with the user before replacing it.

```powershell
uvx daz3d-mcp install --client codex
```

Repeat `--client` for multiple requested clients. Use `install --all` only
if the user explicitly requested every detected client. Clients without a
skills folder get the guides through the `daz_guide` MCP tool.

Check the installer output for each requested client. If the installer
cannot edit a configuration file, preserve existing settings and comments.
Use the manual settings linked above to add just the `daz3d` entry. If you
cannot do that safely, explain what remains.

For Antigravity, check the [active user configuration](https://antigravity.google/docs/mcp/)
at `~/.gemini/config/mcp_config.json`. If an older installer wrote to
`~/.gemini/antigravity/mcp_config.json`, merge only the `daz3d` entry into
the active file's `mcpServers` object.

## 5. Verify the connection

Open Daz Studio 6 if needed and wait for it to finish starting. If you
cannot open it, ask the user to do so. Run the diagnostic.

```powershell
uvx daz3d-mcp doctor
```

- Check for `bridge.json found`, `transport answers` over HTTP without a
  protocol warning, and `Daz Studio answers`. A file transport response
  alone does not verify the plugin. If Daz is still starting, wait and retry.
- Confirm `MCP registered` for the selected client when detected. The
  diagnostic checks **all** detected clients and can exit with a failure
  for unrelated clients. Leave them alone. Investigate any other failures.
- Reload the selected client's MCP servers if possible. If a restart is
  needed, tell the user which app to restart and how to resume. Never end
  the current session yourself.
- Call `daz_status` when available. Report the client, what was installed,
  the Daz Studio version and any pending checks. If the tool is unavailable,
  say that verification in the client is pending and give the user this
  request for the next session in their language.

  > Call daz_status and tell me which version of Daz Studio is connected.
