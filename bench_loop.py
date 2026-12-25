# our render loop against a plain animation render, on the real machine: same pixels, stops in time, nothing half done
import ast, os, sys, time
from pathlib import Path
import bpy
src = Path("film_py.txt").read_text()
fn = next(ast.get_source_segment(src, n) for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "render_range")
sc = s = bpy.context.scene
def bail(m): raise SystemExit(m)
exec(fn)
s.render.engine = "BLENDER_EEVEE_NEXT"; s.render.resolution_x, s.render.resolution_y, s.render.fps = 1080, 1920, 60
s.render.image_settings.file_format = "PNG"; s.render.image_settings.color_mode = "RGB"; s.render.use_overwrite = False
cube = bpy.data.objects.get("Cube"); cube.keyframe_insert("rotation_euler", frame=1); cube.rotation_euler.z = 2; cube.keyframe_insert("rotation_euler", frame=6)
for d in "abc": Path(d).mkdir()
t = time.time(); s.frame_start, s.frame_end = 1, 4; s.render.filepath = os.path.abspath("a/f_"); bpy.ops.render.render(animation=True); ta = time.time() - t
t = time.time(); r = render_range(1, 4, Path("b").resolve(), 9999); tb = time.time() - t
def px(p):
    i = bpy.data.images.load(os.path.abspath(p)); return list(i.pixels)
worst = max(max(abs(x - y) for x, y in zip(px(f"a/f_{f:04d}.png"), px(f"b/f_{f:04d}.png"))) for f in range(1, 5))
moved = max(abs(x - y) for x, y in zip(px("b/f_0001.png"), px("b/f_0004.png")))
r2 = render_range(1, 400, Path("c").resolve(), tb)
n = len(list(Path("c").iterdir()))
print(f"LOOP last {r} plain {ta:.1f}s loop {tb:.1f}s worst pixel difference {worst:.4f} moved {moved:.2f}; stopped at {r2} with {n} files", flush=True)
assert r == 4 and worst < 0.01 and moved > 0.1 and 1 <= r2 < 400 and n == r2
print("RULES ALL PASS", flush=True); bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath("film.blend"))
