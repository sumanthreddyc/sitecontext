"""Render a context.glb (and optionally your model) with Blender - a still and an orbit for a GIF.

    blender -b --factory-startup -P examples/render_blender.py -- context.glb out_dir [--model house.glb]
        [--still] [--orbit FRAMES] [--size 1600x1000] [--elev 38] [--azimuth 210] [--distance 1.15]

Writes out_dir/still.png and/or out_dir/orbit_####.png (turn them into a GIF with
``python examples/make_gif.py out_dir``). EEVEE, sun + sky, the glTF materials as exported.
"""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1 :]
ctx, out = Path(argv[0]).resolve(), Path(argv[1]).resolve()
opt = {
    a: argv[i + 1]
    for i, a in enumerate(argv)
    if a.startswith("--") and i + 1 < len(argv) and not argv[i + 1].startswith("--")
}
flags = set(a for a in argv if a.startswith("--"))
out.mkdir(parents=True, exist_ok=True)
W, H = (int(v) for v in opt.get("--size", "1600x1000").split("x"))

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
for p in [ctx] + ([Path(opt["--model"])] if "--model" in opt else []):
    bpy.ops.import_scene.gltf(filepath=str(p))

# bounds of the context (ignore the terrain skirt below ground)
pts = [o.matrix_world @ Vector(c) for o in scene.objects if o.type == "MESH" for c in o.bound_box]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
centre = (lo + hi) / 2
radius = max(hi.x - lo.x, hi.y - lo.y) / 2

# look: soft sun + sky, filmic, slight AO
world = bpy.data.worlds.new("sky")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.55, 0.66, 0.82, 1.0)
bg.inputs[1].default_value = 0.6
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy = 4.0
sun.data.angle = math.radians(3)
sun.rotation_euler = (math.radians(50), 0, math.radians(135))
scene.collection.objects.link(sun)
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = W, H
scene.render.film_transparent = False
scene.view_settings.view_transform = "Standard"
try:
    scene.eevee.use_shadows = True
    scene.eevee.taa_render_samples = 32
except AttributeError:
    pass

cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
cam.data.lens = 35
cam.data.clip_end = 10 * radius
scene.collection.objects.link(cam)
scene.camera = cam
target = bpy.data.objects.new("target", None)
target.location = (centre.x, centre.y, lo.z + 0.15 * (hi.z - lo.z))
scene.collection.objects.link(target)
track = cam.constraints.new("TRACK_TO")
track.target = target
track.track_axis, track.up_axis = "TRACK_NEGATIVE_Z", "UP_Y"

elev = math.radians(float(opt.get("--elev", 38)))
dist = float(opt.get("--distance", 1.0)) * radius / math.tan(math.radians(25)) * 1.25


def place(az_deg: float) -> None:
    a = math.radians(az_deg)
    cam.location = (
        target.location.x + dist * math.cos(elev) * math.sin(a),
        target.location.y - dist * math.cos(elev) * math.cos(a),
        target.location.z + dist * math.sin(elev),
    )


az0 = float(opt.get("--azimuth", 210))
if "--still" in flags or "--orbit" not in opt:
    place(az0)
    scene.render.filepath = str(out / "still.png")
    bpy.ops.render.render(write_still=True)
if "--orbit" in opt:
    n = int(opt["--orbit"])
    for i in range(n):
        place(az0 + 360.0 * i / n)
        scene.render.filepath = str(out / f"orbit_{i:04d}.png")
        bpy.ops.render.render(write_still=True)
print("done", out)
