---
name: animation-loops
description: How to make short animation loops with the daz3d MCP tools that play over and over without a jump - idle breathing, talking, swaying, sitting, intimate or background loops for a Ren'Py visual novel or any game - by closing the loop, rendering it once without the repeated frame, from several cameras, as a WebM (VP9) video, with transparency for sprites. Use when the user wants a looping video, a Ren'Py Movie, the same animation from other angles, or a loop that jumps when it restarts.
---

# Animation loops for Ren'Py and games

Read `animation` (keys, presets, imports) and `rendering` first. A loop is a
short animation, usually 2 to 6 seconds, that the game plays again and again.
It looks right only when three things hold:

1. The pose at the end is the pose at the start, and it keeps moving at the
   same speed across the seam, so nothing jumps or stops when it restarts.
2. The start pose is not shown twice: the last frame rendered is the one just
   before the start pose comes back.
3. The video is a format the game plays. Ren'Py plays WebM (VP9 or VP8), not
   MP4 with H.264.

## The steps

```
anim_timeline(fps=24, start_frame=0, end_frame=96)      # a 4 s loop at 24 fps
... animate: anim_preset_apply, anim_keys_set, anim_import ...
anim_loop_close(dry_run=true)                            # how far is the end from the start?
anim_loop_close()                                        # make frame 96 = frame 0
render_animation(loop="cycle", cameras=["Cam Wide", "Cam Close"],
                 video_format="webm", step=1, max_time=60,
                 out_dir="C:/.../game/images/loops/alex_idle")
```

- Frame 96 is the start pose again, so `loop="cycle"` renders frames 0 to 95
  and the video plays 4 s, then frame 0 follows frame 95 naturally.
- `render_animation(loop="cycle")` checks the seam before rendering and
  refuses a range whose ends do not match, naming the channel that differs
  most: close it first, or render with `loop="none"` and `end_frame` one less
  to keep the jump on purpose.
- With `step=2`, `end_frame - start_frame` must be a multiple of 2, or the
  loop timing breaks.

## Closing a loop: anim_loop_close

It changes only the last `blend_frames` (default one second, at most a third
of the loop) so the end lands on the start pose and keeps the start's speed.
Earlier frames keep their values. It works on every animated node (figures,
props, cameras, lights) or only `nodes=[...]`: bones, the hip, the node's own
transform and dials such as expressions.

- `dry_run=true` lists the gaps (`worst_before`: channel, gap in degrees or
  cm, `speed_gap` per frame) without changing anything.
- The result says `closed` and the gaps left (`worst_after`). A dial or bone
  at its limit (a mouth that cannot open less than 0) may keep a small
  `speed_gap`; the pose still matches.
- Bigger gaps need more `blend_frames`. A 30 degree gap over 6 frames looks
  like a snap; over 24 it looks like part of the motion. If the end is very
  far from the start, the motion itself is not cyclic: shorten the range to a
  part that returns near its start, or use `loop="pingpong"`.
- Fixed channels get a key on every frame of the range (baked), like a
  mocap import. Close the loop after the animation is final.
- Walks and runs: `in_place=true` removes the forward travel of the hip and
  of the node (X and Z), so the figure walks on the spot, for a loop seen by a
  camera that does not follow it. Without it, closing a walk would pull the
  figure back during the blend.
- `keep=["hip.position"]`, a bone, a node or a dial label leaves those alone.
- Change the animation after closing and close it again.

## Ping-pong loops

`render_animation(loop="pingpong")` renders the range once and makes the video
play it forward and then backward (frames 0..N..1), so it always loops without
closing anything. It suits breathing, swaying, a slow camera drift or hair in
the wind. It looks wrong for motions with a direction (walking, a hand wave
that snaps, a blink that should not reverse) and the motion stops for an
instant at both ends.

## The same loop from several cameras

`cameras=["Cam A", "Cam B", ...]` (up to 12) renders the same frames from each
camera, one after the other, into `<out_dir>/<camera>/` with its own frames,
`render-manifest.json` and video. Use it for the same pose from other angles
(a wide shot and a close-up of one moment). All cameras share the render
settings; set the size once. It takes cameras x frames x `max_time`: tell the
user the estimate. A stopped job resumes with the same call.

Make the cameras first: `camera_shot` frames a close-up, medium or two shot
on a face; `camera_create` places one by position and target. Check each with
`viewport_capture` or one `render(frame=...)` before the long render.

## Video for Ren'Py

- `video_format="webm"` makes VP9 (VP8 if that ffmpeg has no VP9). The
  result has `video_codec`, `video_frames`, `video_seconds`.
- If WebM fails with "no VP9 or VP8 encoder", the ffmpeg in use (often the
  one Daz Studio ships) lacks libvpx: the user installs a full ffmpeg build
  and sets `"ffmpeg"` in `~/.daz3d-mcp/settings.json` or puts it on PATH.
- `video_crf` sets the quality: 30 is the WebM default, 24 to 28 for close-ups
  and skin, 32 to 36 for small or background loops. Lower is bigger.
- Use one frame rate for every loop in the game (24 or 30): Ren'Py drops
  frames when movies with different rates play together.
- In Ren'Py:

```renpy
image alex idle = Movie(play="images/loops/alex_idle/Cam_Wide/frame.webm")
show alex idle
```

Movies loop by default in a `Movie` displayable.

## Transparent loops (sprites)

Still sprites (one PNG per expression, pose and outfit) are made by
`render_sprites` (see `character-sprites`). Ren'Py movies have no alpha channel. For a character loop over a background
drawn by the game, render PNG frames with a transparent background
(`environment_set(draw_dome=false)`, no backdrop and no floor or set behind
the figure; the dome can still light it), then
`render_animation(video_format="webm", side_mask=true)`. The video is twice
as wide: color on the left, transparency on the right. The result's `renpy`
field has the line to use:

```renpy
image alex talk = Movie(play="images/loops/alex_talk/frame.webm", side_mask=True)
```

## Length and render time

- 4 s at 24 fps is 96 frames; at `max_time=60` that is about 1.6 hours per
  camera. Try first with `step=4`, a small size and `max_time=10`, and watch
  the seam in the video (loop playback) before the final render.
- Keep loops short: 2 to 6 s. Longer loops cost render time and memory in the
  game without looking better.
- Noise flickers in a loop: give each frame enough samples or use the
  denoiser.

## Clothing and hair in loops

Conforming clothing follows the closed body. dForce cloth keeps moving and its
last frame will not match its first: simulate two cycles and render the
second, prefer `loop="pingpong"`, or keep loose cloth still (see
`dforce-clothing`). Simulate again after `anim_loop_close`.
