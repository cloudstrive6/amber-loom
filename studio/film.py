"""Trusted look at a built scene, and the only thing that renders it. The AI-written scene.py builds film.blend in its own
process; this script then opens that file with auto-run scripts off, so no AI-written code runs beside these checks.

  blender -b --disable-autoexec film.blend -P film.py -- <folder with timeline.json> check
                                                          ... still <percent> <frame> [...]
                                                          ... render <first> <last>

check prints one RULE line each and SCENE RULES ALL PASS (or FAILED), and writes film.json: the results, the cut frames and
every span of fast movement, so the judges can be shown each frame of it (stills hide a whirling arm).
Exit code 0 only when the asked work was done; for check, only when every rule passes. render runs check first.
"""
import json
import math
import re
import sys
import time
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arms as A  # noqa: E402  (ours, beside this file: the arm rules)

PX = 1 / 16
CAMERA_TURN = 90        # degrees a second
STILL_WAIT = 1.5        # seconds without visible movement
FAST_ARM = 5.0          # degrees a frame at 60 fps that counts as fast
FAST_PX = 16            # pixels a frame at 60 fps (1080 wide) that counts as fast, for hands and heads


def bail(msg):
    print("FILM ERROR", msg)
    sys.stdout.flush()
    sys.exit(3)


args = sys.argv[sys.argv.index("--") + 1:]
ROOT, MODE = Path(args[0]), args[1]
TL = json.loads((ROOT / "timeline.json").read_text(encoding="utf-8"))
FPS = TL["fps"]
sc = bpy.context.scene
END = int(round(TL["total"] * FPS)) + 1
RULES = {}


def rule(name, ok, detail):
    RULES[name] = [bool(ok), detail]
    print("RULE", name, "OK" if ok else "FAIL", detail)


def fcurves(ob):
    ad = ob.animation_data
    return list(ad.action.fcurves) if ad and ad.action else []


def value(ob, path, i, f, default):
    for fc in fcurves(ob):
        if fc.data_path == path and fc.array_index == i:
            return fc.evaluate(f)
    return default


def check():
    cuts = sorted([(m.frame, m.camera) for m in sc.timeline_markers if m.camera], key=lambda x: x[0])
    rule("film size", (sc.render.resolution_x, sc.render.resolution_y, sc.render.fps, sc.frame_start, sc.frame_end) ==
         (1080, 1920, FPS, 1, END), f"{sc.render.resolution_x}x{sc.render.resolution_y} {sc.render.fps} fps, "
         f"frames {sc.frame_start} to {sc.frame_end}, wanted 1 to {END}")
    rule("cameras", bool(cuts) and cuts[0][0] <= 1, f"{len(cuts)} shots, first at frame {cuts[0][0] if cuts else None}")
    if not cuts:
        return cuts, []
    first = [f for f, _ in cuts if 1 < f <= 3 * FPS]
    rule("a cut in the first 3 s", bool(first), f"cuts at frames {[f for f, _ in cuts]}")
    cutset = {f for f, _ in cuts}

    arms = [o for o in bpy.data.objects if re.search(r"_arm[LR](\.\d+)?$", o.name)]
    heads = [o for o in bpy.data.objects if re.search(r"_head(\.\d+)?$", o.name)]
    hands = [o for o in bpy.data.objects if re.search(r"_hand[LR](\.\d+)?$", o.name)]
    # the mouth of a standard face is an empty under <name>_face with one 3 x 1 pixel box
    mouths = [o for o in bpy.data.objects if re.search(r"_mouth(\.\d+)?$", o.name) and o.parent and "_face" in o.parent.name]
    if not arms or not mouths:
        rule("known characters", False, "no standard arms or mouths found, so they cannot be checked; use the cast rigs")
        return cuts, []

    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    loc = np.array([[tuple(c) + (1,) for c in o.bound_box] for o in meshes]).transpose(0, 2, 1)
    watch = A.Watch(FPS)
    turns, worst_turn = [], (0.0, 0)
    track, fast = {}, set()
    runs, start, prev = [], 1, None
    low, top, wide = (9.0, "", 0), (-9.0, "", 0), (0.0, "", 0)
    last_cam = None
    k60 = 60 / FPS
    for f in range(1, END + 1):
        sc.frame_set(f)
        cam = [c for a, c in cuts if a <= f][-1]
        cut = f in cutset or cam is not last_cam
        vm = cam.matrix_world.normalized().inverted()
        lens = cam.data.lens / 36 * 1920

        def screen(p):
            q = vm @ p
            return None if q.z > -0.1 else (540 + q.x / -q.z * lens, 960 - q.y / -q.z * lens)
        # camera turn, over 0.1 s
        d = cam.matrix_world.to_3x3() @ Vector((0, 0, -1))
        turns = [d] if cut else (turns + [d])[-(max(1, FPS // 10) + 1):]
        if len(turns) > 1:
            rate = math.degrees(turns[0].angle(turns[-1], 0.0)) / (len(turns) - 1) * FPS
            worst_turn = max(worst_turn, (rate, f))
        # arms: turning, one-frame snaps, and arms or hands inside anybody's head or torso
        watch.frame(f, cut, cam)
        for a in arms:
            step = (watch.path.get(a.name, (None, []))[1] or [0.0])[-1]
            at = screen(a.matrix_world.translation)
            if step >= FAST_ARM * k60 and at and -200 < at[0] < 1280 and -200 < at[1] < 2120:
                fast.add(f)
        for o in heads + hands:
            at = screen(o.matrix_world.translation)
            old = None if cut else track.get(o.name)
            track[o.name] = at
            if at and old and -100 < at[0] < 1180 and -100 < at[1] < 2020 and \
                    o.matrix_world.to_scale().x > 0.05 and math.dist(at, old) >= FAST_PX * k60:
                fast.add(f)
        # mouths: inside the face at every frame (pixels of a 16-pixel block; chin line 0, eyes start at 2.5)
        for o in mouths:
            if not o.children or o.matrix_world.to_scale().x < 0.05:
                continue
            s, l_ = o.scale, o.location
            z, h, w = l_.z / PX, abs(s.z) / 2, 1.5 * abs(s.x) + abs(l_.x) / PX
            low, top, wide = min(low, (z - h, o.name, f)), max(top, (z + h, o.name, f)), max(wide, (w, o.name, f))
        # stillness: every 0.1 s
        if f % max(1, FPS // 10) == 1 or f == END:
            P = np.array(vm) @ np.array([o.matrix_world for o in meshes]) @ loc
            z = np.maximum(-P[:, 2], 0.05)
            u, v = 540 + P[:, 0] / z * lens, 960 - P[:, 1] / z * lens
            ok = (P[:, 2].max(1) < -0.1) & (np.ptp(u, 1) + np.ptp(v, 1) > 20)
            if prev is None or prev[0] is not cam:
                runs.append((f - start, start, f))
                start = f
            else:
                mv = np.maximum(abs(u - prev[1]).max(1), abs(v - prev[2]).max(1)) >= 4
                w_ = np.clip(u.max(1), 0, 1080) - np.clip(u.min(1), 0, 1080)
                h_ = np.clip(v.max(1), 0, 1920) - np.clip(v.min(1), 0, 1920)
                if (w_ * h_)[ok & prev[3] & mv].sum() / (1080 * 1920) >= 0.004:
                    runs.append((f - start, start, f))
                    start = f
            prev = (cam, u, v, ok)
        last_cam = cam
    runs.append((END - start, start, END))
    for r in watch.rules():
        rule(*r)
    fast.update(f for _, f, _ in watch.snaps)
    rule("mouths stay on the face", low[0] > 0.0 and top[0] < 2.6 and wide[0] < 4.0,
         f"lowest {low[0]:.2f} (chin 0) {low[1]} f{low[2]}, top {top[0]:.2f} (eyes 2.5) {top[1]} f{top[2]}, "
         f"half width {wide[0]:.2f} of 4.00 {wide[1]} f{wide[2]}")
    rule("camera turns", worst_turn[0] < CAMERA_TURN, f"fastest {worst_turn[0]:.0f} degrees a second at frame {worst_turn[1]}")
    w = max(runs)
    rule("nothing sits still", w[0] / FPS <= STILL_WAIT, f"longest still wait {w[0] / FPS:.2f} s, frames {w[1]} to {w[2]}")

    def view(f):
        sc.frame_set(f)
        cam = [c for a, c in cuts if a <= f][-1]
        return [v for r in cam.matrix_world for v in r] + [cam.data.lens]
    gap = max(abs(a - b) for a, b in zip(view(1), view(END)))
    rule("loop camera", gap < 0.02, f"first and last frame cameras differ by {gap:.3f}")
    # spans of fast movement, two frames of margin each side, joined when closer than 0.1 s
    spans = []
    for f in sorted(fast):
        if spans and f - 2 <= spans[-1][1] + FPS // 10:
            spans[-1][1] = min(END, f + 2)
        else:
            spans.append([max(1, f - 2), min(END, f + 2)])
    return cuts, spans


def setup():
    """Our own output settings, whatever the file says."""
    r = sc.render
    r.engine = "BLENDER_EEVEE_NEXT"
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.use_overwrite, r.use_placeholder = False, False
    r.use_compositing, r.use_sequencer = False, False
    r.use_file_extension = True


RENDER_SECONDS = 150 * 60       # the machine is stopped at 200 minutes, and then every frame on it would be lost


def render_range(a, b, out, seconds):
    """Render frames in order until the time is up. Returns the last frame written; the rest go to the next run."""
    t0, last, longest = time.monotonic(), a - 1, 0.0
    sc.render.filepath = str(out / "f_")
    for f in range(a, b + 1):
        began = time.monotonic()
        if f > a and began - t0 + longest > seconds:
            break
        sc.frame_start = sc.frame_end = f
        bpy.ops.render.render(animation=True)
        if not (out / f"f_{f:04d}.png").is_file():
            bail(f"frame {f} was not written")
        last, longest = f, max(longest, time.monotonic() - began)
    return last


setup()
if MODE == "still":
    sc.render.resolution_percentage = max(10, min(100, int(args[2])))
    out = ROOT / "stills"
    out.mkdir(exist_ok=True)
    sc.render.use_overwrite = True
    for x in args[3:]:
        f = max(1, min(END, int(x)))
        sc.frame_set(f)
        sc.render.filepath = str(out / f"still_{f:04d}.png")
        bpy.ops.render.render(write_still=True)
    print("STILLS DONE")
elif MODE in ("check", "render"):
    cuts, spans = check()
    good = bool(RULES) and all(v[0] for v in RULES.values())
    (ROOT / "film.json").write_text(json.dumps({"rules": RULES, "pass": good, "end": END, "fast": spans,
                                                "cuts": [f for f, _ in cuts]}, indent=1), encoding="utf-8")
    print("SCENE RULES", "ALL PASS" if good else "FAILED: " + ", ".join(k for k, v in RULES.items() if not v[0]))
    if not good:
        sys.stdout.flush()
        sys.exit(4)
    if MODE == "render":
        a, b = int(args[2]), int(args[3])
        if not 1 <= a <= b <= END:
            bail("the range is outside the film")
        out = ROOT / "frames"
        out.mkdir(exist_ok=True)
        sc.render.resolution_percentage = 100
        last = render_range(a, b, out, RENDER_SECONDS)
        print("RENDER DONE" if last == b else "RENDER STOPPED: out of time, the rest go to the next run", a, last, "of", b)
else:
    bail("unknown mode")
sys.stdout.flush()
