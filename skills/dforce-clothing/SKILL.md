---
name: dforce-clothing
description: How to make clothing fall onto a posed Daz Studio figure with dForce, the cloth simulation, using the daz3d MCP tools - dresses, skirts, robes, shirts, sheets and blankets that pass through the body or float when the figure lies down, sits, kneels or bends - and how to tune fabric, quality and collisions. Use when clothing does not sit right after posing, when the user mentions dForce, draping, cloth simulation or clothes that clip, and for clothing in animation loops.
---

# Clothing that falls onto the body: dForce

Read `characters` and, for beds and sofas, `furniture-poses` first. Ordinary
(conforming) clothing bends with the figure's bones. That works standing up,
but when the figure lies down, sits or bends, a skirt goes through the legs, a
dress stays stiff in the air and a blanket ignores the bed. dForce is Daz
Studio's cloth simulation: it lets the cloth fall and rest on the body and on
whatever is under it, like real fabric.

dForce runs on the graphics card (OpenCL). A simulation takes from seconds to a
few minutes for one garment; an animation takes much longer.

## The tools

- `dforce_info()` says whether dForce is available, shows the main simulation
  settings and lists every item with a dForce modifier. `dforce_info(item)` adds
  that item's surface settings and whether its figure's memorized pose is the
  zero pose. `all_settings=true` lists every setting with its real label.
- `dforce_setup(items, ...)` gives items a modifier (`dynamic`, `static`,
  `dynamic_add_on`), changes or removes it (`none`), sets fabric values,
  freezes a result (`freeze`) or leaves an item out of the simulation
  (`visible_in_simulation=false`).
- `dforce_simulate(...)` runs the simulation and waits for it.
- `dforce_clear(items)` puts the clothing back to its fitted shape; without
  items it clears the whole scene.

## Which clothing to simulate

- **dForce clothing** (its product or file name usually says dForce) already
  has a dynamic modifier and surface values tuned by its author. `dforce_info`
  lists it after loading. Simulate it as it is: do not change its surfaces
  unless the result is wrong.
- **Loose clothing without dForce** (skirts, dresses, robes, capes, curtains,
  sheets) can get one: `dforce_setup(items=["Dress"], modifier="dynamic",
  fabric="cotton")`. Results vary: open seams, parts made of separate layers or
  very few polygons can make it fall off, tear or explode. Look at the result
  before going on.
- **Tight clothing** (jeans, leggings, t-shirts, underwear, shoes) is usually
  better left as it is: it follows the body already. It still collides with
  the cloth.
- Every visible object collides with the cloth by default: figures, other
  clothing, beds, floors. A **static** modifier is only needed to change how a
  collider behaves (its friction or collision offset).
- Hair with dForce works the same way (`items=["Hair"]`), but it is slow; most
  hair is better posed with its own dials.

## A still image: lying, sitting, kneeling

```
scene_save()                                        # or scene_checkpoint()
pose_bones(...) / content_load(pose) ; place_on("Ana", "Bed", contact="back")
dforce_info(item="Long Dress")                      # has a modifier? memorized pose?
dforce_setup(items=["Long Dress"], modifier="dynamic", fabric="silk")   # only if it has none
dforce_simulate(items=["Long Dress"], colliders=["Bed"], quality="draft")
viewport_capture(camera="Shot") ; viewport_capture() from another side
dforce_simulate(items=["Long Dress"], colliders=["Bed"], quality="normal", freeze_after=true)
render(camera="Shot", ...)
```

How it works: on the **current frame**, dForce starts the figure in its
**memorized pose** (normally the zero pose, standing in A pose, where the
clothing fits), moves it to the current pose during `pose_transition_time`
(1 s by default) and lets the cloth settle during `stabilization_time` (1 s).
The cloth follows the body all the way, so it never starts inside it.

- `items` simulates only those items; the figure they are fitted to and its
  other clothing are the colliders. Add what the cloth rests on in
  `colliders` (the bed, the sofa, the floor). Without `items`, every dynamic
  item in the scene is simulated against everything.
- Check `memorized_pose` in the result. If it says bones are turned, the
  figure's memorized pose is not the zero pose and the cloth starts from it:
  use `start_pose="zero"`. `start_pose="current"` starts from the pose as it
  is, for clothing that is already draped and only needs to settle.
- Move a figure onto a bed with the figure itself (`node_set`, `place_on`),
  not with a big hip translation: the hip moves during the transition and a
  fast, long move can fling the cloth.
- After changing the pose, simulate again: the cloth keeps the old drape.
- `freeze_after=true` (or `dforce_setup(freeze=true)`) keeps the result when
  something else is simulated later. Simulate one character at a time in a
  scene with several, freezing each one.
- Save the scene after a good simulation, and render at the same frame.

## Animation and loops

```
dforce_simulate(items=["Long Dress"], frames="play_range", quality="normal")
dforce_simulate(items=["Long Dress"], frames=[0, 90])
```

- dForce simulates every frame of the range, one after the other. Give it a
  lead-in: start the range 15 to 30 frames before the part you render, with
  the figure in a calm pose there, so the cloth has settled when the shot
  starts. `start_pose="current"` is usual for animations whose first frame is
  already a natural pose.
- A loop's last frame and first frame will not match exactly, because cloth
  keeps moving. Animate two cycles, simulate both and render the second, or
  render it as `loop="pingpong"` (see `animation-loops`). Simulate again after
  `anim_loop_close`.
- Change the animation and the simulation is out of date: simulate again
  before `render_animation`.

## Fabric and quality

`fabric` sets density and buckling on every surface, community starting points
that each garment's mesh changes:

| fabric | density (g/m2) | buckling ratio | buckling stiffness |
|---|---|---|---|
| silk | 150 | 0.97 | 0.03 |
| cotton (Daz default) | 180 | 0.7 | 0.05 |
| wool | 270 | 0.55 | 0.15 |
| denim | 400 | 0.6 | 0.1 |
| leather | 650 | 0.55 | 0.2 |

`surfaces` sets any surface value, on every surface (`"*"`) or by surface
label, and wins over `fabric`:

- `dynamics_strength` (0 to 1): 1 moves freely, 0 follows the bones like
  conforming clothing; a weight map in Daz can mix both.
- `bend_stiffness`, `buckling_stiffness`, `buckling_ratio`: how it folds.
  Stiffer folds bigger and fewer.
- `stretch_stiffness`, `shear_stiffness`, `contraction_expansion_ratio`
  (below 1 shrinks it, above 1 enlarges it).
- `density`: heavier fabric falls faster and swings less.
- `friction`, `damping`, `self_collide`, `collision_offset` (cm between cloth
  and what it touches), `collision_layer`.

`quality` on `dforce_simulate`: `draft` (fast, to try), `normal` (Daz's
defaults), `high` (more subframes and the best collision mode, for the final
image or when cloth passes through thin parts). Any other setting goes in
`settings` by its label, as `dforce_info(all_settings=true)` shows it.

## When it goes wrong

- **Cloth passes through the body or the bed**: `quality="high"`, raise
  `collision_offset` (0.3 to 0.5), add the bed to `colliders`, or a longer
  `pose_transition_time` (2 to 3 s) for a big pose change.
- **Cloth explodes, flies away or the simulation stops** (`simulation_failed`):
  it started inside the body (`start_pose="zero"`, longer transition), the
  garment has open seams or layers (try `self_collide=false` on the layered
  surface, or use another garment), or a value is extreme (density far from
  100 to 500, very low stiffness).
- **Cloth hangs like a sheet of metal**: lower `bend_stiffness` and
  `buckling_stiffness`, or a lighter `fabric`.
- **Too slow or out of memory**: `quality="draft"` while trying, simulate only
  the garment (`items`), and leave far or heavy props out with
  `dforce_setup(items=[...], visible_in_simulation=false)`.
- **`dforce_unavailable`**: Daz has no dForce engine. Update the graphics card
  driver (OpenCL) and check that the dForce plug-in is installed.
- **`timeout`**: the simulation goes on in Daz. Wait, call
  `dforce_info()` (`simulating`) and only then simulate again or render.
- A pop-up from dForce stops the call with `dialog_open`: read it and answer
  with `daz_dialog`.
