---
name: third-party-assets
description: How to bring content from outside the Daz store into Daz Studio with the daz3d MCP tools - install .zip packages from Renderosity, RuntimeDNA, CGBytes or free sites, import loose OBJ and FBX models, turn imported garments into clothing that follows a figure, and attach props to hands or heads. Use when the user has a downloaded zip, an .obj or .fbx, or a model from Sketchfab, CGTrader or Blender.
---

# Third-party assets in Daz Studio

Read `daz-basics` and `scene-building` first. Content bought in the Daz store
is installed by Daz Install Manager or Daz Central; everything else comes as a
file the user downloaded. There are two kinds:

- **A Daz content package** (.zip with `data`, `People`, `Props`, `Runtime`...
  folders somewhere inside): install it with `package_install`, then use it
  like any installed content (`content_search`, `content_load`).
- **A 3D model** (.obj, .fbx, or a zip with only those): import it with
  `import_mesh`. A garment modeled for a figure then needs
  `wearable_from_mesh` to follow that figure.

Only use files the user gave you or that are on their disk. Ask for the path
when they say "the zip I downloaded"; look in `~/Downloads` only after asking.

## Installing a package (.zip)

```text
package_inspect(path="/Users/me/Downloads/LeatherJacket_G9.zip")
   -> layout, content_root, loadable files, meshes, warnings
package_install(path=...)            -> items (paths for content_load), meshes
content_load(path=items[0].path, target="Ana")
```

- Always `package_inspect` first and tell the user what is inside if it is not
  what they expect (wrong generation, only textures, Poser-only content,
  warnings).
- `requires` lists the products the package needs that are not in any content
  library: a base figure (`base_figure: true`, e.g. Genesis 8.1 Female), the
  outfit a morph pack is for, or a body morph pack whose dials its presets set
  (`morphs named BL...`; the package name or readme says which product). Tell
  the user before installing: without them the items load with a "missing
  files" dialog or do nothing.
- `layout`:
  - `daz`: Daz Studio content. Load the `items` as usual.
  - `poser`: Poser format (`Runtime/libraries`, .pz2/.cr2). It loads in Daz,
    but materials are older; prefer a Daz version when one exists.
  - `meshes`: no Daz content, only models. They are unpacked aside; use
    `import_mesh` on the paths in `meshes`.
- By default packages go into **Third Party Library**
  (`~/Documents/DAZ 3D/Third Party Library`), which is added to Daz's content
  libraries automatically. Pass `library=` only if the user wants another one.
- Files from another package with the same path but different contents are
  never replaced silently: the install stops and lists them. Ask before
  `overwrite=true`.
- Content often needs a base product (for example a character that needs the
  Genesis 9 Starter Essentials, or a texture add-on that needs the original
  outfit). The readme in `extras` usually says so. If a load reports missing
  files, tell the user which product is probably missing.
- Only .zip and folders are read. Ask the user to unpack .rar or .7z files
  (double click in Finder) and pass the folder.
- `package_list` shows what was installed; `package_uninstall` removes only
  the files the package created and that nobody changed since. Files that
  were already there stay, files it replaced with `overwrite=true` get their
  earlier version back, and files the user edited stay (`kept_modified`).
  Ask first.
- A folder that already holds content (an old library, an external drive):
  `content_add_library(path)`.

## Importing an OBJ or FBX

```text
mesh_inspect(path)        -> size, suggested_units, surfaces, textures, rigged
import_mesh(path, label="Tavern Table", drop_to_floor=true, position=[120, 0, 0])
viewport_capture()
```

- Daz works in centimeters. OBJ files have no units: `units="auto"` guesses
  from the size (a 1.8-unit-tall person is in meters). FBX stores its units
  and the importer converts them: **leave `units` on auto for FBX**.
- For FBX, read the size from `bbox_cm` (what Daz will make of it), not from
  `bbox_raw`. Blender keeps the object's unapplied scale and rotation, and
  its meters-to-cm factor, on the object instead of the vertices, so the raw
  vertices of a room can look like "4 m in meters" while Daz makes it 114 m.
- `import_mesh` compares the size Daz made with the size the FBX describes.
  `size_corrected` means Daz ignored the file's unit and the tool already
  fixed it: do not pass `scale` for that. A warning that the two sizes differ
  means the unit does not explain it: check against something of known size.
- If `mesh_inspect` or `import_mesh` gives `suggested_scale` (the size is not
  believable for a room, prop or person), import with `scale=` that value.
  Check the result against something of known size: a bed top is about 50 cm,
  a door about 200 cm, a ceiling 240-370 cm. Use `height=` in cm for an exact
  size.
- `import_mesh` leaves out the camera, light and empty nodes a Blender export
  brings along (`keep_empties=true` keeps them), and turns surfaces the file
  marks see-through (`transparent_surfaces`, e.g. windows) into clear Iray
  glass (`glass=false` to skip).

### A room or set from Blender

```text
mesh_inspect(path)                     -> bbox_cm, suggested_scale, extra_nodes, transparent_surfaces
import_mesh(path, label="Bedroom", scale=<suggested_scale if any>, drop_to_floor=true, room=true)
prop_surfaces(node="Bedroom")          -> floor at 0, bed / sofa / chair tops for furniture-poses
```

- `room=true` stands the floor on Y = 0: the largest level surface with
  something over it (an upper floor, a ceiling, a roof) and room to stand on
  it; of storeys about as big, the lowest. So a flat roof, a second storey, a
  street around the building or the ground under the floor boards is not taken
  for the floor (`floor.was_at_y`, `covered`,
  `levels`). Without it `drop_to_floor` uses the lowest point, which in a set
  is often ground or scenery under the floor.
- For fit_check in a room, name the room in `against` when the figure is near
  other props; the figure's own toon outlines and held props are left out.
- Tell the user that applying all transforms in Blender (Object > Apply > All
  Transforms) before exporting gives a cleaner node.
- Model downloads from Blender or 3ds Max may be Z-up: if an OBJ imports lying
  down, delete it and import with `up_axis="Z"`.
- `drop_to_floor=true` for props and furniture. **Never** for clothing modeled
  around a figure: its height is what lines it up with the body.
- `missing_textures` means the model will look grey or wrong. Tell the user;
  textures must sit where the .mtl / .fbx says (usually next to it).
- Daz only imports .obj and .fbx. For .glb, .gltf, .blend, .dae or .stl ask
  the user to convert (Blender: File > Export > FBX).
- A **rigged FBX** (it has its own skeleton) imports as a figure with its own
  bones. It is not a Genesis figure: Genesis poses, morphs and clothing do not
  apply to it.

## Making an imported garment follow a figure

Clothing, hats, armor or hair modeled around a Genesis figure (exported from
Daz, made in Blender or Marvelous Designer over a Genesis base) become real
clothing with the Transfer Utility:

```text
pose_reset(figure="Ana")                        # if she is posed
import_mesh(path="/Users/me/Downloads/Hero Cape.fbx", label="Cape")
viewport_capture()                              # the cape must sit on her body
wearable_from_mesh(item="Cape", figure="Ana")   -> fitted_to: "Ana"
content_load(pose, target="Ana")                # pose again: the cape follows
```

- The mesh must line up with the figure **in its default pose and shape**,
  at the same place (usually the figure at the origin, no rotation). If the
  figure was moved, move it back to [0, 0, 0] first, convert, then move it.
  `wearable_from_mesh` refuses meshes that do not touch the figure, and
  posed figures (`figure_posed`): reset the pose, convert, pose again.
- A garment without a skeleton of its own whose size `import_mesh` corrected
  (`size_corrected`), or that you scaled or moved onto the body, keeps that
  size and place: the result's `transform_applied` says the node's transform
  went into the mesh first. A rigged garment (imported as a figure) may lose
  it: check its size, and read the result's `warning`.
- `shape="current"` when the garment was made around a character's shape
  (a character preset or morphs dialed in) instead of the base figure.
- `kind="hair"` for hair, so Daz files it as hair.
- It also re-rigs clothing made for another generation that `content_load`
  could not fit: `wearable_from_mesh(item="Old Jacket", figure="Ana")`.
- Results depend on the mesh. Always check from two angles
  (`camera_set(yaw=...)`) after posing.

## Fixing poke-through and fit

- `wearable_adjust(item, collision_iterations=4)`: more collision pushes the
  cloth out of the skin. Items made with `wearable_from_mesh` have mesh
  smoothing and collision with their figure; `wearable_adjust(item)` alone
  reports the values.
- `smoothing_iterations` (2-6) smooths jagged folds.
- Many store outfits have fit dials: `morph_list(node=item, query="loose")`
  then `morph_set`.
- Last resort: hide the body under it with `material_set(node=figure,
  surfaces=[...], properties={"Cutout Opacity": 0})` only if the user agrees.

## Props in a hand or on a head

A sword, phone, cup or hat that is not clothing is a prop attached to a bone:

```text
import_mesh(path=".../Sword.obj", label="Sword")
node_set(node="Sword", position=[...], rotation=[...])   # put it in the hand
node_set(node="Sword", parent="Ana", parent_bone="r_hand")
```

It keeps its place when attached and moves with the bone after that.
`parent=""` detaches it. Genesis 9 bones: `r_hand`, `l_hand`, `head`; Genesis
8: `rHand`, `lHand`, `head`.

## What to tell the user

- What the package or model contains, where it was installed, and what you
  loaded.
- Anything that looks off in the capture (scale, missing textures, poke-through)
  and what you did about it.
- Third-party content keeps its own license; do not redistribute it.
