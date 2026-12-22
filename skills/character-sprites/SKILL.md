---
name: character-sprites
description: How to render a character's sprites for a Ren'Py visual novel or any 2D game with the daz3d MCP tools - one character in several expressions, poses and outfits, as transparent PNGs with the same size and framing so they swap without jumping, named the way Ren'Py reads them. Use when the user wants sprites, a sprite set, character art for a visual novel, expression sheets, or the same character in many outfits or poses with a transparent background.
---

# Character sprites for visual novels

Read `characters`, `faces` and `rendering` first. A sprite set is many images
of ONE character standing on its own, cut out on a transparent background. The
game puts them over its own backgrounds and swaps them while the character
talks, so every image must have the same size, the same camera and the
character in the same place: if one is framed a little differently, the
character jumps on screen when the expression changes.

`render_sprites` does the whole batch in one call: every combination of
outfits x poses x expressions, from one camera framed once for all of them.

## Get the scene ready

1. One scene for the sprites, saved (`scene_save`): the character, the light
   and nothing else in front of the camera. Other figures and props the camera
   sees are left out of the render anyway (`isolate`, on by default), but walls
   and furniture around change the light.
2. The character, dressed and with hair (`content_load`). Load the clothing of
   EVERY outfit now, on the same figure: the tool only switches items on and
   off, it does not load or fit anything. Items that clip into each other are
   fine, only one outfit is shown at a time.
3. Light that suits all the sprites: a soft key, fill and rim
   (`light_create`) or a dome (`environment_set`). The dome keeps lighting the
   figure when the background is made transparent.
4. The pose presets to use (`content_search(kind="pose")`) and a test of one
   expression (`face_expression`), with a `viewport_capture`.

## The call

```
render_sprites(figure="Alex",
               outfits=[{"name": "casual", "wear": ["Basic Tee", "Jeans", "Sneakers"]},
                        {"name": "work", "wear": ["Overalls", "Work Boots"]}],
               poses=[{"name": "standing", "preset": "People/Genesis 9/Poses/Standing Casual.duf"},
                      {"name": "crossed", "preset": "People/Genesis 9/Poses/Arms Crossed.duf"}],
               expressions=["neutral", "smile", "sad", "angry", "surprised",
                            {"name": "smug", "expression": "smirk", "strength": 0.7}],
               max_time=90,
               out_dir="C:/Users/.../game/images/alex",
               only=[{"outfit": "casual", "pose": "standing", "expression": "neutral"}])
```

That `only` renders one sprite: look at it (framing, light, transparency)
before the full batch. Then call again without `only`: the sprite already made
is kept, and the other 23 are rendered. The full batch takes about sprites x
`max_time`; tell the user the estimate and ask before a long one.

- **outfits**: `{name, wear: [items]}`. An outfit shows its items and hides
  the items of the other outfits. Items in no outfit (hair, the eyebrows,
  geografts) stay as they are. `wear: []` hides every outfit item. Hair can be
  part of an outfit too (a hat outfit without the long hair).
- **poses**: `{name, preset}` and/or `bones` (as in `pose_bones`, applied
  after the preset). Each pose starts from the pose the figure had when the
  call began (`reset: true` starts from the zero pose), so a preset that
  leaves out some bones never inherits the previous pose. A preset that would
  move or turn the figure is kept on its spot (`keep_position`).
- **expressions**: named ones (`face_expression` names) or `{name,
  expression, strength, values}` for custom faces. Each one clears the face
  first.
- Leave out a list to keep that part as it is (and out of the file names).
- `eyes_to_camera=true` makes the character look at the player in every pose.
- Names are single words (letters, digits, `_`) and all different: Ren'Py
  tells sprites apart by them.

## Framing

The camera (`Sprite Camera`, created if missing) is level, faces the figure
(`camera_angle` turns it around the figure) and is framed on all poses
together, so the largest pose fits and the rest keep the same scale and place.

| framing | shows |
| --- | --- |
| `full_body` (default) | head to feet, with `margin` of room around |
| `knees_up` | cut at the knees |
| `thighs_up` | cut at mid-thigh |
| `waist_up` | cut at the waist |
| `chest_up` | cut at the chest |
| `camera` | the camera as it is: frame it yourself |

- `height` is the image height (default 1080). The width follows the framing
  so no space is wasted; pass `width` for a fixed canvas.
- `focal_length` (default 85 mm) keeps perspective flat, as sprites look
  best. Lower values make the head look bigger than the feet.
- Adding a pose with arms spread later changes the framing, so every sprite
  would be rendered again to match. To add sprites to a finished set without
  touching it, keep the camera: `framing="camera", camera="Sprite Camera"`
  with the `width` and `height` of the first batch (its result's `size`).

## Transparency

`background="transparent"` (default) turns off Draw Dome, Draw Ground and the
backdrop for the batch and puts them back after; the dome still lights the
figure. Sprites are always PNG. If a sprite still has an opaque background,
the result has a warning: something fills the picture behind the figure (a
wall, a floor `isolate` did not catch, a backdrop image).

`background="scene"` keeps whatever the scene shows behind the figure.

## After the batch

The figure's pose, face and outfit, the background settings and the nodes
that were isolated are put back as they were, also when a render fails. The
camera stays, for the next batch.

`sprites.json` in the folder lists every sprite with its outfit, pose and
expression. A stopped or failed batch resumes with the same call: sprites
already rendered for the same saved scene, camera and settings are kept;
changed ones are redone. While it runs, `render_job_status` follows it and
`render_job_stop` stops it after the sprite in progress.

## In Ren'Py

Copy the PNGs anywhere under `game/images` (or render straight there). Ren'Py
makes an image of each file: `alex casual standing smile.png` is the image
`alex casual standing smile`, with the tag `alex`.

```renpy
show alex casual standing neutral
alex "Hi."
show alex smile        # keeps casual and standing, changes only the face
show alex work         # same face and pose, other clothes
```

When an attribute is given, Ren'Py picks the image that has it and shares the
most attributes with the one shown. Each sprite is one whole picture; layered
images (body, clothes and face as separate layers) are not made by this tool.

## Notes

- Characters in a still scene: on an animated figure each sprite sets keys at
  the current frame (the result warns).
- Big batches: split them by outfit with `only` or in several calls with the
  same `out_dir` and the same camera.
