---
name: rendering
description: How to render Daz Studio scenes with the daz3d MCP tools - render settings, Iray limits, test renders, cameras and output files. Use when the user asks for a render, a final image, or better render quality or speed.
---

# Rendering in Daz Studio

Read `daz-basics` and `scene-building` first. Daz Studio renders with NVIDIA
Iray: physically based, progressive (the image gets cleaner over time) and
slow without an NVIDIA GPU. On a Mac Iray runs on the CPU only, so keep
renders small and short there unless the user asks otherwise.

## Before rendering

1. A scene camera exists and frames the subject: `camera_create(frame=[...])`.
   Do not render from "Perspective View".
2. There is light: scene lights (`light_create`) and/or the dome
   (`environment_set`). `environment_set()` without arguments reports the
   current environment; `mode="scene_only"` with no lights renders black.
3. A `viewport_capture(camera=...)` looks right: framing, poses, nothing
   clipping. A capture costs seconds; a render costs minutes.

## Test render, then final render

- **Test:** `render(camera, width=800, height=450, max_time=60)`. Look at the
  image: lighting, exposure, framing.
- **Final:** larger size and more time, for example `width=1920, height=1080,
  max_time=600` or `max_samples=2000`. Ask the user before a render that will
  take more than about 10 minutes.
- Iray stops at whichever limit comes first: `max_samples`, `max_time`
  (seconds), or the quality target (`quality`, 1 = default). Always set
  `max_time` so a render cannot run for hours.
- `render_settings` reads the current renderer, size and limits, and changes
  them for later renders. `render(width, height, ...)` changes them too.
- The aspect ratio comes from `width` and `height`. Set it before framing a
  camera: the framing depends on it.

## Output

- `render` waits until Iray is done, saves the image and returns a preview.
  Daz Studio is busy for that whole time.
- Without `out_path` images go to `~/.daz3d-mcp/renders/` with a time stamp.
  With `out_path` (absolute, `.png` or `.jpg`) an existing file is never
  replaced unless `overwrite=true`.
- Tell the user where the file is. Describe what the image really shows,
  including problems (noise, dark areas, clipping).

## Rendering an animation

`render_animation` renders every frame of the timeline range (or
`start_frame`..`end_frame`) with Iray, saves `frame_0000.png`... in a folder
and joins them into `frame.mp4` (`video_format="webm"` for VP9, the format
Ren'Py plays; `"gif"` for a GIF; `"none"` for frames only). It uses ffmpeg
from PATH or the one Daz Studio ships. `cameras=[...]` renders the same frames
from several cameras into a subfolder each. Loops (`loop="cycle"` or
`"pingpong"`) and transparent videos (`side_mask`) are in `animation-loops`.

- **Time:** about frames x `max_time` (plus a few seconds per frame to load
  the scene into Iray). 120 frames at `max_time=30` is about an hour. Always
  set `max_time`, tell the user the estimate and ask before anything over
  about 10 minutes.
- **Test first:** a few frames spread over the range (`step=10`, small size,
  `max_time=10`) to check light, framing and motion. Then the final render.
- **Jobs:** `render_animation`, `render_shots` and `render_sprites` run as a
  job (`job_id` in the progress and the result). `render_job_status` shows it from any client;
  `render_job_stop` ends it after the frame or shot in progress, and the same
  call with the same `out_dir` resumes. While it runs, tools that would move
  its camera or replace its scene fail with `render_job_running`: wait, or ask
  the user before stopping it.
- **Noise flickers** between frames more than it shows in a still: give each
  frame enough samples, or accept a little grain.
- **Stopped or failed half way:** call it again with the same `out_dir`; it
  keeps the frames it already rendered and checked (`resume=true`, recorded
  in `render-manifest.json`) and renders the rest. Empty or cut frames, and
  frames made with another camera, other render settings or another saved
  version of the scene, are rendered again (`redone_broken`,
  `redone_out_of_date`). It cannot see unsaved scene changes: after changing
  the scene, save it or use a new `out_dir`.
- The video plays at the timeline fps divided by `step` (`fps` to change it).
  It returns a few frames as images and the folder and video paths: tell the
  user where they are.

## Sprites with a transparent background

`render_sprites` renders a character in many outfits, poses and expressions as
PNGs with a transparent background, all from one camera so they share size and
place, named the way Ren'Py reads them. See `character-sprites`.

## Fixing common problems

- **Too dark:** raise light `power` (lumens), add a fill light, or raise the
  dome `intensity`. Bright is easier to judge than dark.
- **Interiors and night scenes:** Iray's default exposure (EV 13) is for
  daylight. Lit rooms want `render_settings(exposure=7.5)` (7 to 9), night
  less; lower is brighter. `exposure` sets the Shutter Speed Iray really uses
  (setting "Exposure Value" alone by script would do nothing).
- **Noisy/grainy:** more `max_time` or `max_samples`; small lights and dark
  scenes need more.
- **Flat light:** move the key light to the side and above (45 degrees), lower
  the dome, add a rim light behind.
- **Subject cut off:** reframe with a bigger `margin` or another `yaw`/`pitch`.
- **Render takes too long or runs out of memory:** smaller size, lower
  `max_time`, fewer lights, and leave out what the camera does not see:
  `render(..., cull=true)` (see `render-culling`).
- **The render failed:** check the folder exists and that Daz shows no dialog.
