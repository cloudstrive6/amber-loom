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


def film(keys=(), apart=1.5, hand=True, sunk=False, away=False, props=(), wall=False, cut=0, grown=False, back=0, pan=False, hide=False):
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    person("ada", 0, hand)
    person("bo", apart)
    if sunk:
        bpy.data.objects["ada"].location.z = -40
    c = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(c)
    c.location, c.rotation_euler = (0.5, -8, 1), (math.pi / 2, 0, math.pi if away else 0)
    c.location.y -= back
    if pan:                         # the camera jerks sideways on the frame of the tick
        for f, x in ((9, 0.5), (10, 0.2)):
            c.location.x = x
            c.keyframe_insert("location", frame=f)
    arm = bpy.data.objects["ada_armR"]
    for f, rot in keys:
        arm.rotation_euler = [math.radians(v) for v in rot]
        arm.keyframe_insert("rotation_euler", frame=f)
    for i, (mat, ks) in enumerate(props):
        prop(f"block{i}", ks, mat)
    if wall:
        box("wall", (0.5, -3, 3), (4, 0.1, 2), None)
    if hide:                        # all blocks but the first stand behind a wall of their own
        for o in list(bpy.data.objects):
            if o.name.startswith("block") and o.name != "block0":
                o.delta_location.y = 4
        box("wall", (0.5, 1, 3), (9, 0.1, 9), None)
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
    "prop leaps": film(turned, props=[("dirt", [(1, 0, 1), (10, 0.5, 1)])]),
    "prop leaps at a cut": film(turned, props=[("dirt", [(1, 0, 1), (10, 0.5, 1)])], cut=10),
    "prop leaps behind a wall": film(turned, props=[("dirt", [(1, 0, 1), (10, 0.5, 1)])], wall=True),
    "prop moves over three frames": film(turned, props=[("dirt", [(1, 0, 1), (9, 0.17, 1), (10, 0.34, 1), (11, 0.5, 1)])]),
    "prop eases out fast": film(turned, props=[("dirt", [(1, 0, 1)] + [(9 + k, 1 - 2 ** (-10 * k / 6) if k < 6 else 1, 1) for k in range(1, 7)])]),
    "prop is knocked away": film(turned, props=[("dirt", [(1, 0, 1)] + [(9 + k, 0.7 * (1 - 0.3 ** k) / 0.7, 1) for k in range(1, 8)])]),
    "prop steps in a rhythm": film(turned, props=[("dirt", [(1, 0, 1), (5, 0.3, 1), (9, 0.6, 1), (13, 0.9, 1)])]),
    "prop flickers again and again": film(turned, props=[("dirt", [(f, 0.5 * (f in (5, 9, 13, 17)), 1) for f in (1, 5, 6, 9, 10, 13, 14, 17, 18)])]),
    "prop steps in from outside": film(turned, props=[("dirt", [(1, -3.2, 1), (5, -2.6, 1), (9, -2.0, 1), (13, -1.4, 1)])]),
    "prop steps out and back": film(turned, props=[("dirt", [(1, 0, 1), (10, 0.5, 1), (11, 0, 1)])]),
    "big prop steps a little of its size": film(turned, props=[("dirt", [(1, 0, 3), (10, 0.4, 3)])]),
    "far prop leaps too small to see": film(turned, props=[("dirt", [(1, 0, 1), (10, 0.5, 1)])], back=30),
    "small prop under a turning camera": film(turned, props=[("dirt", [(1, 0, 0.3), (10, 0.08, 0.3)])], pan=True),
    "one leaps behind twelve hidden ones": film(turned, props=[("dirt", [(1, 0.4, 1), (10, 0.9, 1)])] + [("dirt", [(1, 0, 1.4), (10, 0.7, 1.4)])] * 13, hide=True),
    "prop ticks a little": film(turned, props=[("dirt", [(1, 0, 1), (10, 0.05, 1)])]),
    "prop flies fast": film(turned, props=[("dirt", [(f, -2 + 0.25 * f, 1) for f in range(1, END + 1)])]),
    "prop grows in one frame": film(turned, props=[("dirt", [(1, 0, 0.5), (10, 0.4, 1)])]),
    "prop blinks beside another one": film(turned, props=[("dirt", [(1, 0.2, 1)]), ("dirt", [(1, 0, 1), (9, 0, 0.4), (10, 0, 0)]), ("dirt", [(1, 0, 0), (10, 0, 1)])]),
}


def faces(gap, mat="gold", wall=False, late=False, wide=1.0, names=("body", "cap"), squash=False, patch=A.PATCH, long=1.0, seconds=A.FACES_FOR):
    """A cap over a block, its top gap above the block's own top: does the surface warning name both?"""
    film(turned)
    A.PATCH, A.FACES_FOR = patch, seconds
    for n, z, h, w, m in ((names[0], 2.5, 1, wide, "dirt"), (names[1], 2.8 + gap, 0.4, 1.1 * wide, mat)):
        box(n, (0.5, 0, z), (w, w * long, h), None)
        o = bpy.data.objects[n]
        o.data.materials.append(bpy.data.materials.get(m) or bpy.data.materials.new(m))
        if late:                    # hidden while the check starts, as scene code does with a key on the first frame
            for f, hide in ((0, True), (5, False)):
                o.hide_render = hide
                o.keyframe_insert("hide_render", frame=f)
    if squash:                      # a turned child of a parent with no thickness: its matrix has no inverse
        flat = empty("flat", (0, 0, 0))
        flat.scale = (1, 1, 0)
        box("child", (0.5, 0, 1), (1, 1, 1), flat)
        bpy.data.objects["child"].rotation_euler = (math.pi / 4, 0, 0)
    if wall:
        box("wall", (0.5, -3, 4), (4, 0.1, 5), None)
    cam = bpy.data.objects["cam"]
    cam.location, cam.rotation_euler = (0.5, -5, 6), (math.radians(58), 0, 0)
    sc.frame_set(0)
    name, ok, text = A.look(END, [(1, cam)], 60).rules()[-1]
    assert ok and "warning only" in name
    if seconds < 0:
        return "stopped at frame" in text
    assert "not checked" not in text and "stopped" not in text, text
    return names[0] in text and names[1] in text


out["faces"] = {"level": faces(0), "level, shown later": faces(0, late=True), "apart": faces(0.02), "same material": faces(0, mat="dirt"),
                "behind a wall": faces(0, wall=True), "too small to see": faces(0, wide=0.05),
                "small, with a finer limit": faces(0, wide=0.05, patch=1), "beside a squashed one": faces(0, squash=True),
                "reaching behind the camera": faces(0, long=30), "parts of one character": faces(0, names=("ada_coat", "ada_hem")),
                "out of time": faces(0, seconds=-1)}
broken = A.Faces.__new__(A.Faces)       # anything unexpected switches the check off and never stops the film
broken.step, broken.hits, broken.spent, broken.note, broken.obs = 1, {}, 0.0, "", [None]
broken.frame(1, None)
out["faces"]["an error"] = broken.rule()[1] and "not checked from frame 1" in broken.rule()[2]
print("ARMS " + json.dumps(out))
