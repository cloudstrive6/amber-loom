"""The arm rules, on every frame of a built film: no arm whirls, none jumps away for one frame, none goes through a body.
film.py runs them on the finished file. The private kit packs this same file for the scene builder (as arm_clip), and its
finish step runs it too, so a scene cannot leave the rules out.

An arm goes through a body when a sleeve or a hand lies more than LIMIT inside its own head or torso, or anyone else's.
Points all over each arm box, inside as well, are measured in the space of the head or torso, in character pixels: a torso
is 8 wide. The first 5 pixels below the shoulder do not count against the arm's own torso, because the arm hangs on there.
"""
import math
import re

import bpy
import numpy as np
from mathutils import Vector

ARM_TURN = 270          # degrees an arm may turn in 0.4 s of one shot (one quick gesture is at most about 180)
SNAP = 8                # degrees: an arm that jumps away for one frame and comes back
LIMIT = 0.7             # character pixels: good poses reach about 0.6 (a raised arm brushing hair), bad ones start near 1
SHOULDER = 5            # character pixels
PARK = -5               # a character below this height is put away, unless the camera is down there too


def _box(o):
    q = np.array([tuple(c) for c in o.bound_box])
    return q.min(0), q.max(0)


def _grid(o):
    lo, hi = _box(o)
    ax = [np.linspace(a, b, n) for a, b, n in zip(lo, hi, (5, 5, 9))]
    return np.array([(x, y, z, 1.0) for x in ax[0] for y in ax[1] for z in ax[2]]).T


def _size(o):
    return np.array(o.matrix_world.to_scale())


def inside(a, b):
    """How deep the deepest point of box a lies inside box b, in blocks (0 when they do not touch)."""
    if abs(a.matrix_world.to_scale().x) < 0.01 or abs(b.matrix_world.to_scale().x) < 0.01:
        return 0.0
    lo, hi = _box(b)
    q = (np.array(b.matrix_world.inverted() @ a.matrix_world) @ _grid(a))[:3].T
    return max(0.0, float((np.minimum(q - lo, hi - q) * _size(b)).min(1).max()))


def people():
    """{name: its arms, their boxes, its head and torso}, and what could not be found on a character with arms."""
    out, missing = {}, []
    for a in bpy.data.objects:
        m = re.fullmatch(r"(.+)_arm([LR])(\.\d+)?", a.name)
        if not m:
            continue
        who, side, tail = m[1], m[2], m[3] or ""
        parts = [o for o in a.children if o.type == "MESH" and re.match(re.escape(who) + r"_(sleeve|hand|armm)[LR](\.\d+)?$", o.name)]
        c = out.setdefault(who + tail, {"arms": [], "body": []})
        c["arms"].append((side, a, [(o, _grid(o)) for o in parts]))
        if not parts:
            missing.append(a.name + " has no sleeve or hand")
        if not c["body"]:
            for k in ("torso", "skull"):
                o = bpy.data.objects.get(f"{who}_{k}{tail}")
                if o is None:
                    missing.append(f"{who}_{k}{tail}")
                else:
                    c["body"].append((k, o, *_box(o)))
    for n in [n for n, c in out.items() if len(c["body"]) < 2]:
        del out[n]
    return out, sorted(set(missing))


def in_view(c, cam):
    """Is any part of this character in the picture (1080 x 1920) and not put away?"""
    objs = [o for _, o, *_ in c["body"]] + [o for _, _, ps in c["arms"] for o, _ in ps]
    if objs[0].matrix_world.translation.z < PARK < cam.matrix_world.translation.z or abs(_size(objs[0])[0]) < 0.01:
        return False
    vm, lens = np.array(cam.matrix_world.normalized().inverted()), cam.data.lens / 36 * 1920
    p = np.concatenate([vm @ np.array(o.matrix_world) @ np.array([tuple(q) + (1,) for q in o.bound_box]).T for o in objs], 1)
    p = p[:, p[2] < -0.1]
    if not p.shape[1]:
        return False
    u, v = p[0] / -p[2] * lens, p[1] / -p[2] * lens
    return u.max() > -540 and u.min() < 540 and v.max() > -960 and v.min() < 960


class Watch:
    """Call frame() once for every frame, after frame_set; then rules()."""

    def __init__(self, fps):
        self.n = max(1, round(0.4 * fps))
        self.cast, self.missing = people()
        self.path, self.last = {}, {}
        self.worst, self.snaps, self.hits = (0.0, "", 0), [], []

    def frame(self, f, cut, cam):
        for c in self.cast.values():
            for _, a, _ in c["arms"]:
                self._turn(a, f, cut)
        self._bodies(f, cam)

    def _turn(self, a, f, cut):
        v = a.rotation_euler.to_matrix() @ Vector((0, 0, -1))
        old, steps = self.path.get(a.name, (None, []))
        steps = [] if old is None or cut else (steps + [math.degrees(old.angle(v, 0.0))])[-self.n:]
        self.path[a.name] = (v, steps)
        self.worst = max(self.worst, (sum(steps), a.name, f))
        # a one-frame snap: away from both neighbour frames while those two agree
        h = self.last[a.name] = ([] if cut else self.last.get(a.name, []))[-2:] + [v]
        if len(h) == 3:
            out, back, apart = (math.degrees(p.angle(q, 0.0)) for p, q in ((h[0], h[1]), (h[1], h[2]), (h[0], h[2])))
            if min(out, back) > SNAP and apart < 0.5 * min(out, back):
                self.snaps.append((a.name, f - 1, round(min(out, back))))

    def _bodies(self, f, cam):
        seen = {n: c for n, c in self.cast.items() if in_view(c, cam)}
        body = {n: [(k, np.array(o.matrix_world.inverted()), lo, hi, _size(o), abs(_size(o)[0]) * (hi - lo)[0] / 8 if k == "torso" else None)
                    for k, o, lo, hi in c["body"]] for n, c in seen.items()}
        for n, c in seen.items():
            own = next(b[5] for b in body[n] if b[0] == "torso")
            for side, a, parts in c["arms"]:
                if not parts:
                    continue
                pts = np.concatenate([np.array(o.matrix_world) @ g for o, g in parts], 1)
                hang = np.array(a.matrix_world.normalized().inverted())
                below = -(hang @ pts)[2] / own                              # pixels below the shoulder
                for m, bs in body.items():
                    px = next(b[5] for b in bs if b[0] == "torso")
                    for k, inv, lo, hi, size, _ in bs:
                        q = (inv @ pts)[:3].T
                        d = (np.minimum(q - lo, hi - q) * np.abs(size)).min(1) / px
                        if m == n and k == "torso":
                            d = np.where(below > SHOULDER, d, -9)
                        e = float(d.max())
                        if e > 0.05:
                            self.hits.append((f, f"{n} {side}", ("own" if m == n else m) + " " + k, round(e, 2)))

    def rules(self):
        """[(name, passed, what was measured)]"""
        w, deep = self.worst, max([h[3] for h in self.hits] or [0])
        return [("arms can be checked", bool(self.cast) and not self.missing, f"{len(self.cast)} characters with arms, missing: {self.missing[:6]}"),
                ("arms never whirl", w[0] <= ARM_TURN, f"most turning in 0.4 s is {w[0]:.0f} degrees, {w[1]} up to frame {w[2]}, limit {ARM_TURN}"),
                ("arms never snap", not self.snaps, f"one-frame snaps over {SNAP} degrees (arm, frame, degrees): {self.snaps[:6]}"),
                ("no arm through a body", deep <= LIMIT, f"deepest {deep} px, limit {LIMIT}; over it (arm, into, first frame, last, depth): {runs(self.hits)[:12]}")]


def runs(hits, limit=LIMIT):
    """Neighbouring frames over the limit, joined: [(arm, into, first, last, deepest)]."""
    r = {}
    for f, a, b, d in hits:
        if d > limit:
            q = r.setdefault((a, b), [])
            if q and f - q[-1][1] <= 2:
                q[-1][1], q[-1][2] = f, max(q[-1][2], d)
            else:
                q.append([f, f, d])
    return sorted((a, b, *x) for (a, b), v in r.items() for x in v)


def look(end, cuts, fps):
    """Go through the whole film. cuts is [(first frame, camera)] in order."""
    sc, w, last = bpy.context.scene, Watch(fps), None
    for f in range(1, end + 1):
        sc.frame_set(f)
        cam = [c for a, c in cuts if a <= f or a == cuts[0][0]][-1]
        w.frame(f, cam is not last or f in {a for a, _ in cuts}, cam)
        last = cam
    return w


def scan(last):
    """The body check alone, for a scene that is still being built and has its cuts in blocky.CUTS."""
    import blocky as B
    return look(last, sorted(B.CUTS, key=lambda x: x[0]), B.FPS).hits
