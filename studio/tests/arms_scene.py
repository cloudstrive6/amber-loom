"""Run by test_arms.py inside Blender: small made-up characters, one fault at a time. Prints one ARMS line per case."""
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import arms as A  # noqa: E402

PX, END, sc = 1 / 16, 20, bpy.context.scene


def empty(name, loc, parent=None):
    o = bpy.data.objects.new(name, None)
    sc.collection.objects.link(o)
    o.location, o.parent = loc, parent
    return o


def box(name, loc, size, parent):
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = bpy.context.object
    o.name, o.location, o.scale, o.parent = name, loc, size, parent


def person(n, x, hand=True):
    root = empty(n, (x, 0, 0))
    body = empty(n + "_body", (0, 0, 12 * PX), root)
    box(n + "_torso", (0, 0, 6 * PX), (8 * PX, 4 * PX, 12 * PX), body)
    head = empty(n + "_head", (0, 0, 12 * PX), body)
    box(n + "_skull", (0, 0, 4 * PX), (8 * PX, 8 * PX, 8 * PX), head)
    for s, k in (("L", -6), ("R", 6)):
        a = empty(f"{n}_arm{s}", (k * PX, 0, 11 * PX), body)
        if hand:
            box(f"{n}_sleeve{s}", (0, 0, -4 * PX), (4 * PX, 4 * PX, 8 * PX), a)
            box(f"{n}_hand{s}", (0, 0, -10 * PX), (3.6 * PX, 3.6 * PX, 4 * PX), a)


def prop(name, keys, mat="dirt"):
    """A block half a unit wide: keys are (frame, x, scale), each held until the next."""
    bpy.ops.mesh.primitive_cube_add(size=0.5)
    o = bpy.context.object
    o.name = name
    o.data.materials.append(bpy.data.materials.get(mat) or bpy.data.materials.new(mat))
    for f, x, s in keys:
        o.location, o.scale = (x, -1, 3), (s, s, s)
        for path in ("location", "scale"):
            o.keyframe_insert(path, frame=f)
    for fc in o.animation_data.action.fcurves:
        for k in fc.keyframe_points:
            k.interpolation = "CONSTANT"


def film(keys=(), apart=1.5, hand=True, sunk=False, away=False, props=(), wall=False, cut=0, grown=False):
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    person("ada", 0, hand)
    person("bo", apart)
    if sunk:
        bpy.data.objects["ada"].location.z = -40
    c = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(c)
    c.location, c.rotation_euler = (0.5, -8, 1), (math.pi / 2, 0, math.pi if away else 0)
    arm = bpy.data.objects["ada_armR"]
    for f, rot in keys:
        arm.rotation_euler = [math.radians(v) for v in rot]
        arm.keyframe_insert("rotation_euler", frame=f)
    for i, (mat, ks) in enumerate(props):
        prop(f"block{i}", ks, mat)
    if wall:
        box("wall", (0.5, -3, 3), (4, 0.1, 2), None)
    if grown:                       # the mesh gets its real size after Blender measured it, as scene code may do
        bpy.context.view_layer.update()
        for o in bpy.data.objects:
            if o.name.startswith("block"):
                o.data.transform(Matrix.Scale(5, 4))
    cuts = [(1, c)]
    if cut:
        d = c.copy()
        sc.collection.objects.link(d)
        cuts.append((cut, d))
    return {n: ok for n, ok, _ in A.look(END, cuts, 60).rules()}


def swap(gone, came, mat="dirt", **kw):
    return film(turned, props=[("dirt", gone), (mat, came)], **kw)


turned = [(1, (0, 0, 0)), (END, (0, 0, 0))]
FLY = [(1, 0, 1), (10, 0, 0)]                                      # a block that is there up to frame 9
out = {
    "good": film(turned),
    "raised beside the head": film([(1, (0, 178, 0))]),
    "own head": film([(1, (0, 150, 0))]),
    "own torso": film([(1, (0, 40, 0))]),
    "own torso between two good keys": film([(1, (-60, 0, 0)), (END, (60, 0, 0))]) | {"mid": film([(1, (0, 0, 0)), (10, (0, 40, 0)), (END, (0, 0, 0))])["no arm through a body"]},
    "somebody else": film([(1, (0, -90, 0))], apart=0.9),
    "snap": film([(9, (0, 0, 0)), (10, (0, -50, 0)), (11, (0, 0, 0))]),
    "whirl": film([(1, (0, 0, 0)), (END, (330, 0, 0))]),
    "no hand to check": film(turned, hand=False),
    "put away": film([(1, (0, 40, 0))], sunk=True),
    "out of the picture": film([(1, (0, 40, 0))], away=True),
    "prop swapped unseen": swap(FLY, [(1, 0, 0), (10, 0.05, 1)]),
    "prop shrinks and stays away": swap([(1, 0, 1), (9, 0, 0.4), (10, 0, 0)], [(1, 5, 0)]),
    "prop turns into something else": swap(FLY, [(1, 0, 0), (10, 0, 0.3), (12, 0, 1)], mat="gold"),
    "prop jumps at a cut": swap(FLY, [(1, 0, 0), (10, 1, 1)], cut=10),
    "prop jumps behind a wall": swap(FLY, [(1, 0, 0), (10, 1, 1)], wall=True),
    "prop steps along like a signal": swap(FLY, [(1, 0, 0), (10, 0.5, 1)]),
    "prop overlaps the next one": swap(FLY, [(1, 0, 0), (9, 1, 1)]),
    "prop resized while building": film(turned, props=[("dirt", FLY), ("dirt", [(1, 0, 0), (10, 1, 1)])], grown=True),
    "prop shrinks before the swap": swap([(1, 0, 1), (9, 0, 0.4), (10, 0, 0)], [(1, 0, 0), (10, 0, 1)]),
    "prop copy starts tiny": swap(FLY, [(1, 0, 0), (10, 0, 0.3), (12, 0, 1)]),
    "prop copy starts elsewhere": swap(FLY, [(1, 0, 0), (10, 1, 1)]),
    "prop itself blinks": film(turned, props=[("dirt", [(1, 0, 1), (9, 0, 0.3), (10, 0, 1)])]),
    "prop itself is away for a frame": film(turned, props=[("dirt", [(1, 0, 1), (9, 0, 0), (10, 0, 1)])]),
    "prop blinks beside another one": film(turned, props=[("dirt", [(1, 0.2, 1)]), ("dirt", [(1, 0, 1), (9, 0, 0.4), (10, 0, 0)]), ("dirt", [(1, 0, 0), (10, 0, 1)])]),
}
print("ARMS " + json.dumps(out))
