<p align="center">
  <img src="https://raw.githubusercontent.com/MictlanLabs/Daz3D-MCP/main/docs/images/logo.svg" alt="Daz3D-MCP logo" width="460">
</p>

# Daz3D-MCP

Let AI agents (Claude Code, Codex, Cursor, Antigravity, Gemini CLI, Claude
Desktop, VS Code and any other MCP client) control **Daz Studio**: open and
save scenes, find installed content, build characters (shape, clothing, hair,
poses), set up cameras, lights and materials, render with Iray, install content
from other stores, import OBJ and FBX models, let clothing fall with dForce,
animate figures (keyframes, presets, Mixamo FBX and mocap BVH) into seamless
loops, render batches of transparent character sprites for visual novels, and
run DazScript.

> Independent open source project. Not affiliated with or endorsed by Daz 3D.
> [Leer en español](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/README.es.md)

> **New project.** It is tested on Daz Studio 6.26 on Windows 11 with an NVIDIA
> card, but expect rough edges. Please report problems in
> [Issues](https://github.com/MictlanLabs/Daz3D-MCP/issues).

## Install with your AI agent

On the Windows 10 or 11 x64 PC where you have Daz Studio 6, paste this
message into an agent that can run PowerShell commands.

```text
Set up Daz3D-MCP for this agent, including uv if needed. Follow the guide you get by running curl.exe -fsSL https://raw.githubusercontent.com/MictlanLabs/Daz3D-MCP/main/prompts/agent-setup.md
```

The agent installs the bridge, registers the MCP server for this client,
adds skills where supported and checks the connection. Save your work before
closing Daz Studio. Windows may ask you to approve the plugin installation.

[Read the agent guide](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/prompts/agent-setup.md)
or [install it yourself](#install).

## Examples

Every image here was rendered in Daz Studio by an AI agent using these tools.

### Faces and expressions

`face_expression` puts named expressions on Genesis 9 and 8.1 figures;
`eyes_look_at` and `eye_color` take care of the eyes.

![The same Genesis 9 character with face_expression big_smile, surprised and angry](https://raw.githubusercontent.com/MictlanLabs/Daz3D-MCP/main/docs/images/face-expressions.jpg)

### Lighting

`light_create` and `environment_set` build anything from a soft studio setup to
a low-key neon portrait.

![A studio portrait with softbox key, fill and hair lights next to a dark portrait with a warm key and cyan and magenta rim lights](https://raw.githubusercontent.com/MictlanLabs/Daz3D-MCP/main/docs/images/lighting-comparison.jpg)

### Dialogue scenes

`camera_shot` frames close-ups, over-the-shoulder shots and two shots that keep
the 180 degree rule, and `render_shots` renders a whole conversation, one image
per line, for visual novels, comics and storyboards.

![Five shots of a conversation between two characters in a western saloon: two shot, over the shoulder, close-up, extreme close-up and reaction shot](https://raw.githubusercontent.com/MictlanLabs/Daz3D-MCP/main/docs/images/dialogue-shots.jpg)

### Character sprites

`render_sprites` renders one character in every combination of outfits, poses
and expressions as PNGs with a transparent background, all from one camera, so
the sprites share size and place and never jump when the game swaps them. The
files are named the way Ren'Py reads them (`alex casual standing smile.png`
is the image `alex casual standing smile`).

### Animation

`anim_keys_set`, animation presets and Mixamo FBX or BVH import animate
figures; `render_animation` renders every frame to a WebM, MP4 or GIF, from one
camera or several. `anim_loop_close` makes the end of an animation match its
start, for loops that play over and over in a game such as a Ren'Py visual
novel.

<p align="center">
  <img src="https://raw.githubusercontent.com/MictlanLabs/Daz3D-MCP/main/docs/images/waving-animation.gif" alt="A Genesis 9 character waving, rendered with render_animation" width="480">
</p>

## Requirements

- **Windows 10 or 11, 64-bit.** There is no macOS version and none is planned:
  Daz Studio renders with NVIDIA Iray, and Macs cannot use NVIDIA cards.
- **An NVIDIA graphics card** (RTX recommended). Iray only renders on NVIDIA
  GPUs, and only when the scene fits in the card's memory. On AMD or Intel
  graphics Iray falls back to the CPU: very slow, without the AI denoiser, and
  big scenes can run out of memory and hang Daz Studio. Only `render`,
  `render_shots`, `render_animation` and `render_sprites` need the GPU;
  everything else works on any card.
- **[Daz Studio 6](https://www.daz3d.com/get_studio)** (free), installed in its
  default folder. Daz Studio 4.24 is not supported yet.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which runs
  the MCP server and installs Python for it if needed. In PowerShell:

  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```

  Open a new terminal afterwards so `uvx` is on the PATH.
- An MCP client: Claude Code, Claude Desktop, Codex, Cursor, Gemini CLI,
  Antigravity, Windsurf, VS Code (Copilot) or any other.

## Install

**1. Close Daz Studio**, then install the bridge plugin into it:

```powershell
uvx daz3d-mcp setup
```

It finds Daz Studio, downloads the plugin that matches this version from the
[GitHub release](https://github.com/MictlanLabs/Daz3D-MCP/releases) and copies
it to `C:\Program Files\DAZ 3D\DAZStudio6\plugins\`. That folder is protected,
so Windows asks for administrator permission once (accept the prompt).

**2. Register the MCP server and the skills in your agents:**

```powershell
uvx daz3d-mcp install --all
```

It configures every supported agent it finds on this computer and copies the
skills (guides that teach the agent how to use Daz) into the agents that read
them. For one agent only, use `--client NAME` (`claude-code`, `codex`,
`cursor`, `antigravity`, `gemini-cli`, `claude-desktop`, `windsurf`, `vscode`).

**3. Open Daz Studio, restart your agents, and check:**

```powershell
uvx daz3d-mcp doctor
```

It says what is missing and how to fix it. Then ask your agent something like
*"Describe the scene open in Daz and show me a capture."*

### Adding it by hand

`install` does this for you; use it for clients `install` does not know.
Every client runs the same command, `uvx daz3d-mcp`:

- **Claude Code:**

  ```powershell
  claude mcp add --scope user daz3d -- uvx daz3d-mcp
  ```

- **Codex** (`~/.codex/config.toml`):

  ```toml
  [mcp_servers.daz3d]
  command = "uvx"
  args = ["daz3d-mcp"]
  startup_timeout_sec = 60
  tool_timeout_sec = 600
  ```

- **Claude Desktop, Cursor, Windsurf, Gemini CLI, Antigravity** and most other
  clients (`mcpServers` in their JSON settings):

  ```json
  { "mcpServers": { "daz3d": { "command": "uvx", "args": ["daz3d-mcp"] } } }
  ```

- Claude Desktop keeps its file in `%LOCALAPPDATA%\Claude-Data\<folder>\claude_desktop_config.json`
  (older versions: `%APPDATA%\Claude\claude_desktop_config.json`).
- **VS Code** (`mcp.json`): the same entry under `"servers"`, with
  `"type": "stdio"`.

Clients without skills support get the same guides through the MCP itself
(the `daz_guide` tool, prompts and resources).

### Update

uvx keeps the version it downloaded. To move to the latest one, close Daz
Studio and your agents, then:

```powershell
uv cache clean daz3d-mcp
uvx daz3d-mcp setup
```

`setup` installs the plugin that matches the new version.

### Uninstall

```powershell
uvx daz3d-mcp uninstall
```

removes the MCP entries and skills it added. Delete
`C:\Program Files\DAZ 3D\DAZStudio6\plugins\dsp_dazmcp_bridge.dll` (with Daz
Studio closed) to remove the plugin, and `%USERPROFILE%\.daz3d-mcp` for the
settings, token and content index.

### Troubleshooting

- **`uvx` is not recognized:** open a new terminal after installing uv.
- **`setup` says Daz Studio is open:** close it; Windows does not let a
  plugin in use be replaced.
- **The permission prompt was refused:** run `uvx daz3d-mcp setup` again, or
  from a terminal opened as Administrator.
- **The agent does not see the tools:** restart the agent after `install`, and
  run `uvx daz3d-mcp doctor`.
- **No plugin at all:** `uvx daz3d-mcp setup --no-plugin` uses an experimental
  mode that asks the running Daz Studio to execute script files. It is slower
  but needs nothing installed in Daz.

## How it works

<picture>
  <source srcset="docs/images/architecture-diagram.svg" type="image/svg+xml">
  <img src="https://raw.githubusercontent.com/MictlanLabs/Daz3D-MCP/main/docs/images/architecture-diagram.svg" alt="An AI agent queries Daz Studio through Daz3D-MCP. In a simulated scene, the server reports that both feet are 2.4 cm below the floor. The agent adjusts the pose and verifies that both feet touch the floor.">
</picture>

- **Bridge plugin** (`bridge/`, C++): a tiny server inside Daz Studio. It only
  listens on `127.0.0.1`, needs a token and runs DazScript on the main thread.
- **DazScript library** (`scripts/`): one script per tool; it does the real work.
- **MCP server** (`src/daz3d_mcp/`, Python): the tools agents call.
- **Skills** (`skills/`): `SKILL.md` guides that teach agents how to use Daz.

## Tools

| Tool | What it does |
| --- | --- |
| `daz_status` | Checks the connection; Daz version and open scene |
| `daz_dialog` | Sees and answers pop-up dialogs Daz stops on (overwrite?, replace?); needs plugin 0.2+ |
| `scene_info` | Figures, clothing, props, cameras and lights with position, rotation, size; each node has a ref (`#id`) and a path (`Figure/Item`) that every tool accepts in place of a label |
| `scene_new` | Clears the scene (refuses to lose unsaved work unless told, and then keeps it as a restore point) |
| `scene_open` | Opens or merges a `.duf` scene; says when a restore point has work that was never saved to it |
| `scene_save` | Saves as `.duf` (never overwrites another file unless told) and keeps the version it replaces as a restore point |
| `scene_checkpoint` | Keeps a restore point of the open scene, unsaved changes included, without touching the scene or its file; lists the ones there are |
| `scene_restore` | Brings a restore point back to the scene's file or to another path; the restore itself can be undone |
| `viewport_capture` | Returns a PNG of the viewport, optionally from a camera or frame |
| `content_libraries` | Lists the content libraries and how many files the index holds |
| `content_search` | Finds installed figures, characters, clothing, hair, poses, materials, props, lights |
| `content_thumbnail` | Shows a content file's thumbnail |
| `content_load` | Loads content; fits clothing and hair, applies poses, characters and materials to a target |
| `node_set` | Moves, rotates, scales, shows/hides, renames or selects a node |
| `node_delete` | Deletes nodes (and what is fitted to a figure) |
| `figure_info` | A figure's generation, height, clothing, morphs in use, posed bones and surfaces |
| `morph_list` / `morph_set` | Finds and sets shape dials and the figure's pose and face controls |
| `face_expression` | Named expressions (smile, sad, angry, surprised, wink...) on Genesis 9 and 8.1, or face dials by name |
| `eyes_look_at` | Aims the eyes (and part of the head turn) at a camera, another figure or a point |
| `eye_color` | Iris color only, the whites stay white; Genesis 9's 16 iris images; one color per eye |
| `pose_bones` / `pose_reset` | Rotates bones (reports dials held at joint limits) / back to the default pose |
| `prop_surfaces` | Measures where a figure can sit, lie or stand on a prop: height, size, which way a seat faces |
| `place_on` | Puts a posed figure on a seat, bed or step: faces it out, against the backrest, hips on the cushion |
| `fit_check` | Per body part: how deep it goes into furniture (and which way is out) or how far it floats |
| `wearable_fit` | Fits clothing or hair to a figure, or unfits it |
| `package_inspect` / `package_install` | Looks inside a .zip from another store and installs its content into a library |
| `package_list` / `package_uninstall` | Lists installed packages / removes the files one created and nobody changed, keeps files that were already there and puts back the ones it replaced |
| `content_add_library` | Adds a folder to Daz Studio's content libraries |
| `mesh_inspect` / `import_mesh` | Reads an OBJ or FBX (size, units, textures) / imports it at the right size, without dialogs |
| `wearable_from_mesh` | Turns an imported garment into clothing that follows a figure (Transfer Utility) |
| `wearable_refit` | Checks and repairs clothing and shoes made for another Genesis generation after Auto-Fit, one item or everything a figure wears: rebuilds pieces left in the old generation's bones or shape (Transfer Utility with the clone), and for shoes poses the feet as the shoe's file asks, keeps the shoe's shape, restores its weights, stands the figure on its soles |
| `wearable_adjust` | Mesh smoothing and collision of clothing (fixes skin poking through) |
| `dforce_info` / `dforce_setup` / `dforce_simulate` / `dforce_clear` | dForce cloth simulation: lets clothing fall onto a lying, sitting or kneeling figure and the bed under it, starting from the memorized or zero pose so it never starts inside the body; gives clothing without dForce a modifier and fabric values; simulates single items against their figure and chosen colliders, or whole animations; freezes and clears results |
| `anim_timeline` | Frame rate, frame range, current frame, and what is animated |
| `anim_keys_set` / `anim_keys_get` / `anim_keys_delete` | Keyframes on bones, the hip, nodes, morphs and any number property |
| `anim_key_pose` | Keys the current pose (from `pose_bones` or a pose preset) at some frames |
| `anim_sample` | World positions of bones at some frames, to check a motion |
| `anim_preview` | Viewport images of several frames |
| `anim_foot_contact` | Finds feet through the floor, floating and sliding; can fix the hip height |
| `anim_retime` / `anim_offset` | Faster, slower or a set length / later, moved, turned or put on a spot |
| `anim_loop_close` | Makes an animation loop seamlessly: the end lands on the start pose at the same speed, spread over the last frames; can keep a walk on the spot; `dry_run` only reports the gaps |
| `anim_preset_list` / `anim_preset_save` / `anim_preset_apply` | Animation presets: built-in, your own (looping, repeated) and bought .duf ones |
| `anim_file_inspect` / `anim_import` | Reads a BVH or binary FBX (Mixamo, CMU...) and adapts it to a Genesis figure with a bone map |
| `camera_create` / `camera_set` | Adds or changes a camera; can frame nodes automatically |
| `camera_shot` | Frames a film shot on a face (close-up, over the shoulder, two shot) keeping the 180 degree rule |
| `light_create` / `light_set` | Adds or changes spot, point and distant lights |
| `environment_set` | Iray dome, HDRI and sun-sky |
| `material_list` / `material_set` | Reads and changes surfaces (colors, roughness, texture maps) |
| `render_settings` | Image size and Iray limits |
| `render` | Renders to a file and returns the image |
| `render_shots` | Renders a conversation as a series of shots (faces, gazes and camera per line) for visual novels |
| `render_sprites` | Renders a character's sprites in one batch: every outfit x pose x expression as a transparent PNG from one camera framed on all the poses (full body or cut at the knees, thighs, waist or chest), named `<tag> <outfit> <pose> <expression>.png` for Ren'Py; other things in the picture are left out and the character, background and outfit are put back afterwards; resumes |
| `render_cull` | Leaves out of the render what a camera cannot see (out of frame, behind it, clothing under clothing), keeping what still shapes the light; `cull=true` on `render`, `render_shots` and `render_animation` does it per shot |
| `render_animation` | Renders every frame of the animation and joins them into a WebM (VP9, for Ren'Py), MP4 or GIF; `cameras` renders the same frames from several cameras, `loop="cycle"` leaves out the frame that repeats the start (and refuses a loop whose ends do not match), `loop="pingpong"` plays it forward and back, `side_mask` keeps transparency for Ren'Py; a stopped render continues where it left off, redoing empty, cut or out-of-date frames |
| `render_job_status` / `render_job_stop` | Follows a `render_animation`, `render_shots` or `render_sprites` job, also from another agent, and stops it after the image in progress |
| `run_script` | Runs DazScript for anything else (can be disabled) |
| `daz_guide` | Returns the skills as text for agents without skills support |

Skills: `daz-basics`, `scene-building`, `characters`, `faces`, `furniture-poses`, `dialogue-scenes`, `character-sprites`, `rendering`, `render-culling`, `cross-generation-clothing`, `dforce-clothing`, `third-party-assets`, `animation`, `animation-loops`.

Try it: *"Open ~/Documents/scene.duf in Daz, describe the scene and show me a capture."*
Or: *"Build a scene with two Genesis 9 characters, dressed and posed, talking
to each other, and render it."*
Or: *"Install ~/Downloads/jacket.zip, dress Ana with it, then import
~/Downloads/cape.fbx and make it clothing that follows her."*
Or: *"Make Ana walk four steps toward the camera, then put
~/Downloads/Dancing.fbx from Mixamo on Leo starting at frame 60."*
Or: *"Lay Ana on the bed and let her dress fall onto her with dForce."*
Or: *"Make Ana's sprites for my Ren'Py game: casual and work outfits, standing
and arms crossed, with neutral, smile, sad and angry faces, full body, into
game/images/ana."*

Nodes: a label works while it is unique. When two nodes share one (two figures
wearing the same shirt), the call fails with `ambiguous` and lists each node with
its ref, path, parent and figure; pass the ref (`#12`) or the path
(`Andrea/Shirt`). A ref follows the node through renames until the scene is
replaced or Daz Studio closes.

Long renders: `render_animation`, `render_shots` and `render_sprites` run as a job with an id
(in the progress messages and the result), kept in `~/.daz3d-mcp/jobs/`. While
it runs, other calls that would move its camera or replace its scene
(`scene_open`, `scene_new`, `scene_checkpoint`, `scene_restore`, `render`,
`render_settings`, `camera_shot`, `render_cull`) fail with `render_job_running`. `render_job_stop`, or
`daz3d-mcp jobs --stop`, ends it after the frame, shot or sprite in progress; an
Iray render already running is not cut short.

Restore points: full copies of a scene file (not of the content it uses) kept in
`~/.daz3d-mcp/checkpoints/`. Besides the ones made with `scene_checkpoint`,
`scene_save` keeps the version it replaces, `scene_new` and `scene_open` keep
the changes they discard (`checkpoint=false` skips it), and `run_script`,
`render`, `render_animation`, `render_shots` and `render_sprites` keep unsaved
changes first, at most once every 10 minutes per scene. A scene that was never saved has no file
to go back to: save it once to have them. For each scene the last 20 automatic
ones and the last 20 made by hand stay. If Daz Studio closes unexpectedly, open
the scene again: `newer_checkpoint` in the result points to the work that was
not saved. While one is being made, the saved file waits next to its place as
`<scene>.duf.dazmcp-hold`; if Daz Studio closes right then, the next
`scene_open`, `scene_save` or `scene_checkpoint` puts it back.
`daz3d-mcp checkpoints` lists them without Daz Studio, and `--delete ID` deletes
one.

Content search runs in the MCP server on an index of the library files
(`~/.daz3d-mcp/content-index.json`, rebuilt every 24 hours or with
`refresh_index=true`), so Daz Studio is never frozen by a search.

## Settings

`~/.daz3d-mcp/settings.json` (created by `setup`):

| Key | Default | Meaning |
| --- | --- | --- |
| `allow_run_script` | `true` | Allow the free-form `run_script` tool |
| `transport` | `"auto"` | `auto`, `http` (plugin only) or `file` (no-plugin mode) |
| `daz_executable` | detected | Daz Studio binary, for no-plugin mode |
| `timeout` | `600` | Seconds to wait for one request |
| `render_timeout` | `3600` | Seconds to wait for one render |
| `render_dir` | `~/.daz3d-mcp/renders` | Where renders go when no path is given |
| `ffmpeg` | detected | ffmpeg used by `render_animation` for videos (PATH, then the one Daz Studio ships) |
| `content_libraries` | `[]` | Extra library folders to search |
| `content_index_max_age_hours` | `24` | When to rebuild the content index |
| `install_library` | `~/Documents/DAZ 3D/Third Party Library` | Where `package_install` puts packages |
| `max_package_gb` | `20` | Largest package (unpacked) `package_install` accepts |
| `record_usage` | `true` | Write each tool call (name, argument names, seconds, error code; never values) to `~/.daz3d-mcp/usage/` for `daz3d-mcp usage` |
| `auto_checkpoints` | `true` | Keep restore points automatically when saving, discarding changes, running scripts and rendering (also `DAZ3D_MCP_AUTO_CHECKPOINTS=0`) |
| `checkpoint_minutes` | `10` | Before scripts and renders, minutes to wait before keeping the unsaved changes of the same scene again |
| `keep_checkpoints` | `20` | Restore points kept for each scene: this many automatic ones and this many made by hand |
| `max_checkpoints_gb` | `10` | Above this total the oldest automatic restore points are deleted; the newest of each scene and the ones made by hand stay |
| `dialog_rules` | `[]` | Answers to Daz dialogs given in advance, e.g. `[{"match": "outside the limits", "button": "Turn Limits Off"}]` (plugin 0.2+) |
| `rotation_convention` | measured | How Daz turns bones; the first `anim_import` measures it and caches it in `~/.daz3d-mcp/animation.json` |

## Security

The bridge listens on `127.0.0.1` only, requires the random token stored in
`~/.daz3d-mcp/token` (readable only by you) and rejects browser requests.
`run_script` gives an agent the same power as a DazScript you run yourself;
set `allow_run_script` to `false` if you do not want that.

## Development

```bash
uv run --group dev pytest            # Python + DazScript tests (Node.js runs the scripts against a fake Daz)
npm install --prefix tests/fake_daz  # once, for the ES5 syntax checks
uv run daz3d-mcp catalog             # size of the tool catalog agents receive
uv run daz3d-mcp usage --days 7      # calls, errors, retries and run_script use recorded by the server
uv run daz3d-mcp checkpoints         # restore points of the scenes
```

Building the bridge: see [bridge/README.md](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/bridge/README.md).
The bridge protocol is documented in [docs/protocol.md](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/docs/protocol.md).

### Versioning

The package version lives only in `pyproject.toml`; `daz3d_mcp.__version__`
(shown by `daz_status` and `daz3d-mcp --version`) is read from it. Bump it with
uv, which also updates `uv.lock`, then add the release to
[CHANGELOG.md](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/CHANGELOG.md) and [CHANGELOG.es.md](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/CHANGELOG.es.md):

```bash
uv version --bump patch   # 0.5.0 -> 0.5.1
uv version --bump minor   # 0.5.0 -> 0.6.0
```

From 1.0.0 on, versions follow [Semantic Versioning](https://semver.org/):
**patch** for fixes, **minor** for new tools or skills, **major** for breaking
changes (a tool removed or renamed, an argument that changes meaning).

The bridge plugin has its own version in `bridge/src/version.h`; bump it only
when the plugin changes, and bump `DAZMCP_PROTOCOL_VERSION` (and
`PROTOCOL_VERSION` in `src/daz3d_mcp/__init__.py`) only when the HTTP format
changes.

### Publishing a release

`setup` downloads the plugin from the GitHub release `v<version>` of the exact
package version, so every release needs the plugin attached, even when the
plugin did not change. Publish the GitHub release before PyPI, so `setup`
works as soon as the package appears.

1. Bump the version and fill in both changelogs; run the tests.
2. Build the bridge if it changed ([bridge/README.md](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/bridge/README.md)).
3. Commit, tag and push: `git tag v1.2.3` and `git push origin main v1.2.3`.
4. Create the GitHub release `v1.2.3` from that tag, with the changelog
   section as notes, and attach `build/bridge/Release/dsp_dazmcp_bridge.dll`
   renamed to `dazmcp_bridge-ds6-windows-x64.dll`.
5. Build and upload the package (a PyPI API token, or `UV_PUBLISH_TOKEN`):

   ```bash
   uv build
   uv publish
   ```

## License

Apache 2.0. See [LICENSE](https://github.com/MictlanLabs/Daz3D-MCP/blob/main/LICENSE). The Daz Studio SDK is not included.
