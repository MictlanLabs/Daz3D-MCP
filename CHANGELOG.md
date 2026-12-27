# Changelog

> [Leer en español](CHANGELOG.es.md)

All notable changes to the `daz3d-mcp` Python package (MCP server, DazScript
library and skills). The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/) as described in
[Versioning](README.md#versioning).

The bridge plugin (`bridge/`) has its own version in `bridge/src/version.h`,
noted below when it changes.

## [Unreleased]

### Added

- The English and Spanish READMEs include a [message to paste into an AI agent](README.md#install-with-your-ai-agent) to set up Daz3D-MCP and check the connection to Daz Studio.
- Node refs: `scene_info` gives every node a `ref` (`#<element id>`), a `path` (`Figure/Item`, bones left out), `parent_ref` and `fitted_to_ref`, and lists labels used by more than one node in `shared_labels`. Every tool that takes a node label also takes a ref, which keeps pointing at the node after a rename until the scene is replaced or Daz Studio closes, or a path. `node_set` returns the node's ref and path.
- Restore points for scenes, kept in `~/.daz3d-mcp/checkpoints/`. `scene_checkpoint` keeps a full copy of the open scene, unsaved changes included, and leaves the scene, its file name, its file (contents and date) and its unsaved state as they were; `scene_restore` puts one back in the scene's file, or in another `path`, and opens it, keeping first the file it replaces and any unsaved changes so the restore can be undone. Automatic ones: `scene_save` keeps the version it replaces, `scene_new` and `scene_open` keep the changes they discard (new `checkpoint` argument to skip it), and `run_script`, `render`, `render_animation` and `render_shots` keep unsaved changes first, at most once every 10 minutes per scene. `scene_open` returns `newer_checkpoint` when a restore point has work that was never saved to that file, for example after Daz Studio closed unexpectedly. If Daz Studio closes while one is being made, the next call puts the saved file back or keeps it as an `interrupted` restore point. Settings `auto_checkpoints`, `checkpoint_minutes`, `keep_checkpoints` and `max_checkpoints_gb`; `daz3d-mcp checkpoints` lists and deletes them.
- Render jobs: `render_animation` and `render_shots` run as a job with an id (`job_id` in the result and in each progress message) kept in `~/.daz3d-mcp/jobs/` with its status, images done, the frame or beat in progress and a heartbeat. `render_job_status` reads it from any client and marks a job whose server stopped answering as `abandoned`; `render_job_stop` (or `daz3d-mcp jobs --stop`) stops it after the frame or shot in progress, without cutting an Iray render short, and the same call with the same `out_dir` resumes. A stopped `render_animation` makes no video and a stopped `render_shots` does not rewrite `shots.json`.
- dForce cloth simulation, so clothing falls onto a lying, sitting or kneeling figure instead of passing through it or floating. `dforce_info` reports whether dForce is available, the main simulation settings and every item with a dForce modifier (with `item`: its surface values and whether its figure's memorized pose is the zero pose; `all_settings`: every setting with its label and options). `dforce_setup` adds, changes or removes a modifier (`dynamic`, `static`, `dynamic_add_on`, `none`), sets surface values on every surface or by surface label, with `fabric` starting points (silk, cotton, wool, denim, leather), and sets Freeze Simulation and Visible in Simulation. `dforce_simulate` runs the simulation and waits for it: on the current frame from the memorized pose (`start_pose`: `memorized`, `zero` even when the memorized pose is another one, or `current`), or over the play range or a frame range; only some `items` against their figure, its other clothing and extra `colliders`, or the whole scene; with `quality` presets, transition, stabilization, gravity and any other setting by label; `freeze_after` freezes the result. It keeps a restore point of the open scene first. `dforce_clear` clears the results of some items or of the scene. New skill `dforce-clothing`. Checked in Daz Studio 6.26 (issue 13): a frame range goes into its "Simulation Range" setting, and `start_frame` and `end_frame` read it; with `items`, the simulation emits no signal, so the result says `finished: true` when it ends without an error (Cancel still fails with `simulation_failed`); `dforce_clear(items)` clears each item through its own dForce modifier, since Daz Studio has no action for the selected items.
- Usage measurement: the server writes each tool call (tool, argument names, seconds, error code, whether it retries a call that failed in the last 5 minutes; never argument values) to `~/.daz3d-mcp/usage/` (setting `record_usage`, or `DAZ3D_MCP_RECORD_USAGE=0`). `daz3d-mcp usage` sums calls, errors, retries and `run_script` share; `daz3d-mcp catalog` measures the tool catalog `tools/list` returns.
- Animation loops for games such as Ren'Py visual novels. `anim_loop_close` makes the end of an animation land on its start pose at the same speed, so a video that plays over and over does not jump: it changes only the last `blend_frames` (default one second, at most a third of the loop) of every animated node or the given `nodes` (bones, hip, the node's transform, dials), bakes the channels it fixes, can keep a walk on the spot (`in_place`), leaves out channels in `keep`, and reports the gaps before and after (`dry_run` only reports them). `render_animation` gains `loop="cycle"`, which leaves out `end_frame` because it repeats `start_frame` and refuses a range whose ends do not match, and `loop="pingpong"`, which plays the frames forward and then back; `cameras` renders the same frames from up to 12 cameras, each into `<out_dir>/<camera>/` with its own manifest and video, in one job that resumes; `video_format="webm"` makes VP9 (VP8 when that ffmpeg has no VP9), the format Ren'Py plays; `side_mask` puts the transparency of PNG frames in a right half for Ren'Py's `Movie(side_mask=True)`; `video_crf` sets the video quality. `anim_keys_get` takes `at_frames` to read the values Daz interpolates at any frames. New skill `animation-loops`. Not yet tried in a real Daz Studio.
- Character sprites for visual novels: `render_sprites` renders one character in every combination of `outfits` (clothing, hair and props already in the scene, switched on and off), `poses` (pose presets and/or bone rotations, each from the starting pose or, with `reset`, the zero pose, kept on its spot with `keep_position`) and `expressions` (named or custom faces), or only the combinations in `only`, as PNGs from one camera framed on all the poses together (`framing`: `full_body`, `knees_up`, `thighs_up`, `waist_up`, `chest_up`, or `camera` to keep a camera as it is), so every sprite has the same size and place. The image width follows the framing unless given. Files are named `<tag> <outfit> <pose> <expression>.png`, which Ren'Py turns into images with a tag and attributes, and `sprites.json` lists them. `background="transparent"` turns off Draw Dome, Draw Ground and the backdrop for the batch; `isolate` leaves other figures and props in the picture out of the render; `eyes_to_camera` aims the eyes into the lens. Afterwards the figure's pose, face and outfit, the background and the isolated nodes are put back, also when a render fails. It runs as a render job, keeps a restore point first, resumes like the other render tools and warns when a sprite comes out with an opaque background. New skill `character-sprites`. Not yet tried in a real Daz Studio.

### Changed

- Every script a tool sends to Daz Studio that changes the scene, `run_script` included, runs inside one Daz Studio undo block named `Daz3D-MCP <script>`. Daz Studio counts the scene as changed only when an undo block is accepted, so until now changes made through the MCP left the scene looking saved: `scene_checkpoint` kept the saved file instead of the change, `scene_new` and `scene_open` cleared the scene without asking, and the automatic restore points before `run_script` and the renders were skipped. Now those changes are unsaved work, as if made by hand, and Edit > Undo in Daz Studio takes back one script. Tools that work in several scripts (`anim_import`, `anim_keys_set` with many bones, `anim_preset_apply`, `wearable_refit` with `fix`, `render_shots`, `render_sprites`) leave several undo steps. Scripts that only read the scene (also `wearable_refit` without `fix` and `dforce_info`), the ones that open, save or clear it, and the ones that change it only for a render and put it back do not use one, so they leave the scene as it was; `render` puts the render settings it keeps (`width`, `height`, `max_samples`, `max_time`, `quality`) in an undo block of their own. `wearable_from_mesh` and `wearable_refit` with `convert` mark the scene as changed without an undo step, because in Daz Studio 6.26 Redo of a Transfer Utility step makes an empty figure; `scene_restore` takes them back.
- A label shared by several nodes (two figures wearing the same shirt) is no longer resolved to the first one: the call fails with `ambiguous`, with each match's ref, path, parent and figure as `candidates` and `details.matches`. Bones never make a label ambiguous.
- While a render job runs, `scene_new`, `scene_open`, `scene_checkpoint` (create), `scene_restore`, `render`, `render_settings` (when changing something), `camera_shot`, `render_cull` (hide or restore) and a second render job fail with `render_job_running`, so one job drives the camera and the scene of its batch.
- The `daz-basics` skill lists every guide, and the server instructions, `rendering`, `dialogue-scenes` and `animation-loops` point to `character-sprites`. `render_job_status` and `render_job_stop` also follow `render_sprites`.

### Fixed

- `wearable_from_mesh` lost the size, turn and place of the mesh's node: the Transfer Utility works on the mesh's own points, so a garment from an FBX in meters that `import_mesh` corrected to 38 cm came out 0.4 cm wide at the world origin, and so did a mesh scaled with `scale` or `height` or moved with `node_set`. For a mesh without a skeleton of its own, the node's transform (around its origin) is now put into the points first (`transform_applied` in the result); nothing changes when the transform cannot be cleared, and a mirrored mesh is refused. A mesh with its own skeleton (a rigged FBX) gets a `warning` instead. The new clothing keeps the label the mesh had.
- `render_cull` restore could switch on nodes of another scene: its record kept only node ids and labels, and when an id was gone it looked the label up in whatever scene was open, for example after opening another scene from the Daz Studio interface. The record (`~/.daz3d-mcp/cull-active.json`, version 2) is now written atomically and bound to the Daz Studio session and to each node's id, internal name and class. Restore, a new hide and `scene_save` only touch nodes that still match; when none match, or Daz Studio was restarted, they change nothing and move the record to `cull-orphaned.json`, which keeps the last 20 (`skipped`, `orphaned`). Records written by older versions are still restored by id and label.
- Node identity read the element id with `getElementID()`, which Daz Studio 6 does not have (it has the `elementID` property). Every id fell back to `name|label`, so nodes sharing a name and label (the eyebrows of two figures) got the same id in `render_cull` records and content snapshots, and comparing two script wrappers of one node always said they differed. Ids now come from `elementID` (or `getElementID()` on older builds), and a node without one is an error instead of a guess.

- In a new scene, resuming `render_animation` or `render_shots` rendered every image again: the first render makes Daz Studio add its Tonemapper Options node, so the render settings recorded with each image gained an exposure block and no longer matched. Both tools now create that node before reading the settings, so the first and later runs record the same settings.

- `render_animation` repeated frames in the video: MP4s, and GIFs at some frame rates, ended with the last frame twice, and a 30 fps MP4 could also repeat one in the middle, a visible hitch in loops. Each rendered image is now shown exactly once.
- `import_mesh` brought in FBX files saved in meters 100x too small when Daz Studio did not convert the unit the file states, with a warning only below 1 cm. The imported size is now compared with the size the file describes, corrected when the file's unit explains the difference (`size_corrected` in the result) and reported in `warnings` when it does not.
- `import_mesh` with `scale` or `height` resized each object of a file with several separate objects in place, so they drifted apart. Their positions are now scaled with them.
- `import_mesh` with `position` put every separate object of a file on the same point. The file now moves as a whole, with its origin at `position`.

## [1.0.4] - 2026-12-09

### Fixed

- `package_uninstall` could delete a file that was in the library before the package: the record mixed files the install wrote with identical files it found already there. The record now keeps, for each file, whether the package created it, found it already there or replaced it (`overwrite=true`), with its SHA-1. Uninstalling deletes only created files nobody changed since, keeps files that were already there and files the user edited (`kept_modified`), and puts back the earlier version of replaced files (kept in `~/.daz3d-mcp/packages/backups/`; when the user also edited the file, the earlier version is left beside it as `<name>.dazmcp-original`). When two packages share a file, the one that stays takes it over, so the file goes with the last of them. Records written by older versions still work: files they did not write are kept. A reinstall no longer overwrites a package file the user edited unless `overwrite=true`.
- `render_animation` and `render_shots` counted any existing file as finished when resuming, even an empty (0 byte) or cut image. Each output is now checked (a complete PNG or JPEG) after rendering and recorded in `render-manifest.json` in the output folder, written after every image, with the saved scene (file and contents), camera and render settings it was made with; `render_shots` also records the beat (faces, gazes and shot carried over from earlier beats) and the camera framing. Resuming keeps only recorded images that still match and renders the missing, broken or out-of-date ones again (`redone_broken`, `redone_out_of_date`). A render that reports success but leaves an empty or cut file now fails instead of being kept. Images rendered by an older version are not recorded, so they are rendered once more. Unsaved scene changes cannot be detected: save the scene, or use another `out_dir`.
- `content_search` with `kind` could return an empty page with `more=true` and the same `next_offset` forever: the page stops after 3,000 header reads, but the cursor only counted results. `offset` and `next_offset` now count the files looked at, so every page moves forward even when none of them matched. A page can come back empty with `more=true`; pass `next_offset` until `more` is false.
- Errors from Daz Studio lost their details on the way to the agent: only the code and the hint reached the reply. Tool errors now keep them as structured content (`error.code`, `message`, `hint`, `candidates`, `details`) and in the text (`Did you mean: ...?` and `Details: {...}`) for clients that only read text. A node that is not found (`requireNode`) lists similar labels as `candidates`.

## [1.0.3] - 2026-11-16

### Fixed

- `render_settings(exposure=...)` and the tone mapper properties did nothing in a new scene, which has no Tonemapper Options node until the Render Settings pane or a render makes one; the node is now created when needed.
- `eyes_look_at` with `head > 0` added more head turn on every call; the head now takes the given share of the full turn, so repeating a call leaves it where it was.
- `face_expression("angry")` was barely visible on Genesis 8.1, which lacks the Brow Squeeze dial; it now uses the figure's own Angry expression dial, with the mouth held closer.
- `light_set(on=true)` set an Iray light's Illumination to "Diffuse Only" instead of "On".

### Changed

- The README (English and Spanish) shows the project logo, an architecture diagram and an examples section with renders made through the tools: facial expressions, lighting, dialogue shots and an animation GIF. The images live in `docs/images/` and are linked by absolute URLs so they also show on PyPI.

## [1.0.2] - 2026-11-16

### Fixed

- `install` and `doctor` find Claude Desktop's settings in `%LOCALAPPDATA%\Claude-Data\<folder>\claude_desktop_config.json`, where recent Windows builds (the Microsoft Store app) keep them, instead of `%APPDATA%\Claude`.

## [1.0.1] - 2026-11-16

### Fixed

- `setup` did not copy the plugin after Windows granted administrator rights when the Daz Studio plugins folder already existed (always, on a normal install).

## [1.0.0] - 2026-11-16

First public release: on PyPI (`uvx daz3d-mcp`) with the compiled bridge
plugin on the GitHub release.

### Changed

- `setup` asks Windows for administrator rights (a UAC prompt) when the Daz
  Studio plugins folder is protected, instead of failing. `--no-elevate` turns
  this off.
- `setup` stops with a clear message when Daz Studio is open and would keep
  the old plugin locked, and when the Daz Studio found is 4.24, which has no
  prebuilt plugin.
- The README (English and Spanish) is written for a first install: requirements,
  install, adding the server by hand to each client, updating, uninstalling and
  troubleshooting. Its links work on PyPI.
- The package says it runs on Windows only.

## [0.6.0] - 2026-11-16

### Added

- `wearable_refit` repairs any clothing from another Genesis generation, not
  only shoes. It reports `rig` (how much of the item hangs from bones the
  figure has) and `shape` (distance to the skin with and without each clone
  shape), with the problems `not_converted` and `other_shape`; `fix=true`
  rebuilds such a piece with Daz's Transfer Utility and the clone of its
  generation, then converts what was fitted to it (belts, zips, buttons).
  New `convert` argument.
- `wearable_refit(item=<figure>)` checks, or with `fix=true` repairs,
  everything a figure wears.
- `wearable_refit` reports `below_floor` for a sole under the floor, and
  `feet.*.heel_minus_toe_cm`.
- `daz_dialog` reports `more_dialogs` when Daz opens another dialog right after
  the stopped call finishes (Auto-Fit asks once for each piece of an outfit).

### Fixed

- Items of an outfit whose Auto-Fit dialog was never answered stayed with the
  other generation's bones and shape (a Genesis 9 overall on Genesis 8 kept
  its arms down and did not follow the pose). They are now found and rebuilt.
- Boots with a thick sole and no modeled insole were reported as
  `foot_floating`; an even gap is now a note.
- Camera framing assumed the 36 mm frame spans the picture's width; Daz Studio
  spreads it over the height. `render_cull` dropped things at the sides of a
  wide picture that were in view (a figure's eyelashes and gloves at the edge
  of a two shot), `camera_shot` framed 1.8 times wider than asked on 16:9
  pictures, and `camera_create(frame=...)` left extra room. Close-ups are now
  as tight as their shot names say, and `extreme_close_up` keeps the mouth in
  the picture.
- `wearable_refit` measured feet against an item fitted to another item; it
  now uses the figure that wears it.

## [0.5.1] - 2026-11-15

### Added

- `render_settings(exposure=...)` sets the Iray Exposure Value; the result
  reports `exposure` (EV, shutter speed, f-stop, ISO).
- `camera_shot(avoid_walls=true)`: walls and other props between the face and
  the camera are found by themselves (`wall`, `wall_cm`, `pulled_in_cm`).
- `package_inspect` and `package_install` report `requires`: products a package
  needs that are not installed.

### Fixed

- `light_create` made spot and point lights with Photometric Mode off, so Iray
  ignored their lumens. They are now made like Daz's Create menu makes them,
  and `light_set(power=...)` turns the mode on for an older light.
- Setting "Exposure Value" by script did not change the render: Iray uses the
  shutter speed, f-stop and ISO. The value is now turned into a shutter speed,
  and changing those three keeps Exposure Value in step.
- `import_mesh(room=true)` took the largest level surface for the floor, which
  in a building with a flat roof is the roof (the Wild West Saloon sank
  6.9 m). The floor is now the largest level surface with something over it
  and room to stand on it (of storeys about as big, the lowest), at the height
  most of it is at. The saloon now stands on its ground floor boards.
- `camera_shot` put the camera outside or behind the walls of a small room
  unless `max_distance` was given by hand. It now comes in front of the wall
  with a shorter lens that keeps the framing, and warns below 14 mm.
- `package_install` gave no warning when a package needs a base figure (e.g.
  Genesis 8.1 Female), the product a morph pack is for, or a body morph pack
  its presets dial (e.g. Vlad Gens, Breastacular).
- `package_inspect` could fail on Windows on packages with a nested .zip,
  while removing its temporary folder.

## [0.5.0] - 2026-11-15

### Added

- Furniture poses: `prop_surfaces` measures where a chair, sofa or bed can be
  sat or lain on, `place_on` puts a posed figure on it and `fit_check` reports
  body parts that float or pass through it; joint limits and landmarks in
  `figure_info`. New `furniture-poses` skill.
- Faces: `face_expression` (named expressions), `eyes_look_at` and `eye_color`.
  New `faces` skill.
- Dialogue scenes: `camera_shot` frames close-ups, over-the-shoulder and two
  shots that respect the 180-degree rule, and `render_shots` renders a
  conversation one image per line. New `dialogue-scenes` skill.
- Daz Studio dialogs: `daz_dialog` reads and answers pop-up dialogs that stop a
  call (`dialog_open`), with preset rules and overwrite prompts handled; the
  call resumes once the dialog is answered.
- `render_animation`: renders timeline frames with Iray, resumes partial runs
  and encodes MP4 or GIF with ffmpeg; `render` can render a single frame.
- `render_cull` leaves out of the render what the camera cannot see (out of the
  picture, behind it, clothing under other clothing) while keeping what lights
  the scene; `render`, `render_shots` and `render_animation` take `cull=true`.
  New `render-culling` skill.
- `wearable_refit` checks and repairs clothing and shoes fitted from another
  Genesis generation (G8/G8.1 on G9 and the reverse). New
  `cross-generation-clothing` skill.
- This changelog; the package version now lives only in `pyproject.toml`.

### Fixed

- Tools tested against a real Daz Studio 6 for the first time.
- Animation retargeting from Daz-exported FBX (rotation order, clamped dials,
  FBX transforms and placement).
- Windows plugin loading on Daz Studio 6.
- `mesh_inspect` and `import_mesh` with Blender FBX scenery: sizes are read as
  Daz will import them (`bbox_cm`), a `suggested_scale` is given when the size
  is not believable, camera, light and empty nodes are left out, and
  see-through surfaces become Iray glass.
- `eyes_look_at` aims better near the eye joint limits; `content_load` handles
  deferred Daz dialogs before returning.
- `render_animation` no longer hangs when ffmpeg waits for console input.

### Changed

- README: marked as early-stage, Windows only, and documented that Iray needs an
  NVIDIA GPU.
- Bridge plugin 0.2.0 (dialog handling). Rebuild it to use `daz_dialog`.

## [0.4.0] - 2026-11-10

### Added

- Animation: keyframes (`anim_keys_set`, `anim_keys_get`, `anim_keys_delete`,
  `anim_key_pose`), timeline, built-in and saved presets, Mixamo FBX and BVH
  import onto Genesis figures, retiming, offsets, foot contact and previews.
  New `animation` skill.

## [0.3.0] - 2026-11-10

### Added

- Third-party assets: `package_inspect`, `package_install`, `package_list`,
  `package_uninstall`, `mesh_inspect`, `import_mesh`, `wearable_from_mesh` and
  `wearable_adjust`. New `third-party-assets` skill.

## [0.2.0] - 2026-11-10

### Added

- Characters (figures, morphs, clothing with `wearable_fit`, hair, poses,
  bones) and Iray rendering tools. New `characters` and `rendering` skills.

## [0.1.0] - 2026-11-10

### Added

- First MCP server, bridge plugin, scene tools, `setup`, `install` and `doctor`
  commands.

[Unreleased]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.4...HEAD
[1.0.4]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/MictlanLabs/Daz3D-MCP/releases/tag/v1.0.0
[0.6.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/MictlanLabs/Daz3D-MCP/releases/tag/v0.1.0
