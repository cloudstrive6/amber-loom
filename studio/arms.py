"""The arm and prop rules, on every frame of a built film: no arm whirls, none jumps away for one frame, none goes through a
body, and no prop blinks or jumps when one object is swapped for another.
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
SEEN = 24               # pixels across (of 1080): a prop smaller than this in the picture is not judged
SMALL = 0.6             # of its full size: a prop that drops below this for a moment blinks
SAME = 1.0              # of its own size: a copy that starts closer than this is a step (a signal, a lamp in a row), not a jump
REACH = 2.5             # of its own size: how far away a copy is still taken for the same thing
BLINK = 3               # frames: a gap this short is a flash, a longer one is on purpose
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


class Props:
    """The prop rule: nothing blinks and nothing jumps when one object is swapped for another.

    Scenes often show a thrown block with one object and the landed block with another. When the second one starts tiny, or
    starts at another angle or place, the viewer sees a flash. So whenever something disappears in the picture and a thing of
    the same materials is there one frame later, the second must begin where and how the first ended. A thing that shrinks for
    a frame or three and comes back is the same fault. Parts of the characters are left out: eyes and mouths swap all the time."""

    def __init__(self, cast):
        rigs = tuple(re.sub(r"\.\d+$", "", n) + "_" for n in cast)
        obs = [o for o in bpy.data.objects if o.type == "MESH" and not o.name.startswith(rigs)]
        self.kind, self.obs = [], []
        for o in obs:
            k = tuple(sorted({s.material.name for s in o.material_slots if s.material}))
            if k and len(o.data.vertices):
                self.kind.append(k)
                self.obs.append(o)
        self.kind = np.array([hash(k) for k in self.kind])
        self.box = np.array([[tuple(c) + (1,) for c in o.bound_box] for o in self.obs]).reshape(-1, 8, 4).transpose(0, 2, 1)
        self.past, self.wait, self.hits = [], [], []

    def _see(self, cam):
        """World corners and sizes, which objects are there at all, and which are big enough and in the picture (1080 x 1920)."""
        m = np.array([o.matrix_world for o in self.obs])
        w = (m @ self.box)[:, :3].transpose(0, 2, 1)
        vm, lens = np.array(cam.matrix_world.normalized().inverted()), cam.data.lens / 36 * 1920
        p = w @ vm[:3, :3].T + vm[:3, 3]
        z = np.maximum(-p[:, :, 2], 0.05)
        u, v = p[:, :, 0] / z * lens, p[:, :, 1] / z * lens
        there = np.abs(np.linalg.norm(m[:, :3, :3], axis=1)).min(1) > 0.02
        there &= np.array([not o.hide_render for o in self.obs])
        seen = there & (p[:, :, 2].max(1) < -0.1) & (np.linalg.norm(np.ptp(np.stack([u, v], 2), 1), axis=1) > SEEN)
        seen &= (u.max(1) > -540) & (u.min(1) < 540) & (v.max(1) > -960) & (v.min(1) < 960)
        return {"w": w, "c": w.mean(1), "size": np.linalg.norm(np.ptp(w, 1), axis=1) * there, "there": there, "seen": seen, "cam": cam}

    def frame(self, f, cut, cam):
        if not self.obs:
            return
        now = self._see(cam)
        now["f"] = f
        if cut:
            self.past, self.wait = [], []
        if self.past:
            for i in np.nonzero(self.past[-1]["seen"] & ~now["there"])[0]:
                self._gone(i, self.past[-1], now)
            self.wait = [w for w in self.wait if not self._back(*w, now)]
            self._dip(now)
        self.past = (self.past + [now])[-5:]

    def _gone(self, i, old, now):
        """Object i was in the picture a frame ago and does not exist any more: what took its place?"""
        s, full = old["size"][i], max(p["size"][i] for p in self.past[-3:])
        step = old["c"][i] - self.past[-2]["c"][i] if len(self.past) > 1 and self.past[-2]["there"][i] else 0
        kin = now["seen"] & (self.kind == self.kind[i])
        near = np.nonzero(kin & (now["size"] > 0.7 * s) & (np.linalg.norm(now["c"] - old["c"][i] - step, axis=1) < REACH * s))[0]
        if s < SMALL * full:            # it shrank on its way out: a blink when a full one stands there now, else it just went away
            new = kin & ~old["there"] & (now["size"] > 0.75 * full) & (np.linalg.norm(now["c"] - old["c"][i], axis=1) < 0.6 * full)
            for j in np.nonzero(new)[0][:1]:
                self._hit(old, "blinks", i, j, s / full)
            return
        off = [min(_apart(old["w"][i], now["w"][j]), _apart(old["w"][i] + step, now["w"][j])) / s for j in near]
        if off and min(off) <= SAME:
            return
        alike = [(o, j) for o, j in zip(off, near) if not old["there"][j] and now["size"][j] < 1.4 * s]
        if alike:
            o, j = min(alike)
            self._hit(now, "jumps", i, j, o)
        else:
            self.wait.append((i, old["c"][i] + step, s, now))

    def _back(self, i, c, s, then, now):
        """Nothing full-sized took its place at once. When a tiny copy stands there and is full a few frames later, it blinked."""
        new = now["seen"] & (self.kind == self.kind[i]) & (now["size"] > 0.75 * s) & then["there"] & (then["size"] < SMALL * s) & \
            (np.linalg.norm(now["c"] - c, axis=1) < 0.6 * s)
        for j in np.nonzero(new)[0][:1]:
            self._hit(then, "blinks", i, j, then["size"][j] / s)
            return True
        return now["f"] - then["f"] >= BLINK

    def _dip(self, now):
        """The same object small or away for a few frames, full size before and after, in the same place."""
        for n in range(1, min(BLINK, len(self.past) - 1) + 1):
            a, mid = self.past[-n - 1], self.past[-n:]
            low = np.max([p["size"] for p in mid], 0)
            ref = np.minimum(a["size"], now["size"])
            bad = a["seen"] & now["seen"] & (low < SMALL * ref) & (np.linalg.norm(a["c"] - now["c"], axis=1) < ref)
            for i in np.nonzero(bad)[0]:
                self._hit(mid[0], "blinks", i, i, low[i] / ref[i])

    def _hit(self, at, what, i, j, much):
        self.hits.append((at["f"], what, i, j, round(float(much), 2), at["cam"]))

    def faults(self):
        """The hits the camera really sees: what went is not hidden behind something in its last frame, nor what came."""
        sc, was, out = bpy.context.scene, bpy.context.scene.frame_current, {}
        for f, what, i, j, much, cam in self.hits:
            if len(out) >= 12:
                break
            if (f, i) not in out and self._shown(i, f - 1, cam) and (what == "blinks" or self._shown(j, f, cam)):
                out[f, i] = (f, what, self.obs[i].name, self.obs[j].name, much)
        sc.frame_set(was)
        return sorted(out.values())

    def _shown(self, i, f, cam):
        sc, o = bpy.context.scene, self.obs[i]
        sc.frame_set(f)
        dg, eye = bpy.context.evaluated_depsgraph_get(), cam.matrix_world.translation
        q, m = self.box[i][:3].T, o.matrix_world
        mid = q.mean(0)
        for p in [mid] + [mid + 0.8 * (x - mid) for x in q]:
            way = m @ Vector(p) - eye
            hit, *_, got, _ = sc.ray_cast(dg, eye, way.normalized(), distance=way.length + 1)
            if hit and got.name == o.name:
                return True
        return False

    def rule(self):
        bad = self.faults()
        return ("props never blink or jump", not bad, "(frame, fault, what went, what came, how much) " + str(bad) if bad else
                f"{len(self.obs)} props watched")


def _apart(a, b):
    """How far two sets of corners lie apart, whichever way a block is turned: the farthest corner from its nearest partner."""
    d = np.linalg.norm(a[:, None] - b[None], axis=2)
    return float(max(d.min(0).max(), d.min(1).max()))


class Watch:
    """Call frame() once for every frame, after frame_set; then rules()."""

    def __init__(self, fps):
        self.n = max(1, round(0.4 * fps))
        bpy.context.view_layer.update()             # a scene still being built holds old sizes, a saved one never does
        self.cast, self.missing = people()
        self.props = Props(self.cast)
        self.path, self.last = {}, {}
        self.worst, self.snaps, self.hits = (0.0, "", 0), [], []

    def frame(self, f, cut, cam):
        for c in self.cast.values():
            for _, a, _ in c["arms"]:
                self._turn(a, f, cut)
        self._bodies(f, cam)
        self.props.frame(f, cut, cam)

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
                ("no arm through a body", deep <= LIMIT, f"deepest {deep} px, limit {LIMIT}; over it (arm, into, first frame, last, depth): {runs(self.hits)[:12]}"),
                self.props.rule()]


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
