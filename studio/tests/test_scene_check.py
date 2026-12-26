"""scene-check must see only what the render machines get."""
import os
import shutil
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import pipe  # noqa: E402

GIT = Path("C:/Program Files/Git/bin/bash.exe")
BASH = str(GIT) if GIT.exists() else shutil.which("bash")
CARRIED = ("script.json", "lines.json", "timeline.json", "voice.wav", "scene.py", "sound.py", "overlays.json")


class SceneCheck(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.film, self.bin = self.d / "w/film", self.d / "bin"
        for x in (self.film / "voices", self.film / "stills", self.d / "w/kit/examples/c", self.bin):
            x.mkdir(parents=True)
        for n in CARRIED:
            (self.film / n).write_text("carried", encoding="utf-8")
        for n in ("voices/l01.wav", "stills/a.png", "notes.txt", "rule_frames.json"):
            (self.film / n).write_text("old", encoding="utf-8")
        (self.d / "w/kit/examples/c/scene.py").write_text("x", encoding="utf-8")
        # the stand-in for the build: needs what the scene says it needs, and writes a file the sound reads
        self.tool("scene-build", 'cd "$PP_FILM"; ls -A | sort > "$PP_FILM/../seen"; ls -A ../kit >> "$PP_FILM/../seen"\n'
                                 'for n in $(cat "$PP_FILM/../needs"); do [ -e "$n" ] || { echo "no such file $n"; exit 1; }; done\n'
                                 'echo new > rule_frames.json; echo new > film.blend')
        self.tool("xvfb-run", 'echo "SCENE RULES ALL PASS"')
        self.tool("python", "exit 0")

    def tool(self, name, text):
        (self.bin / name).write_text("#!/bin/bash\n" + text + "\n", encoding="utf-8", newline="\n")
        os.chmod(self.bin / name, 0o755)

    def check(self, *args, needs="scene.py"):
        (self.d / "w/needs").write_text(needs, encoding="utf-8")
        sh = ('p() { cygpath -u "$1" 2>/dev/null || echo "$1"; }; B=$(p "$1"); W=$(p "$2"); S=$(p "$3"); shift 3; '
              'PATH="$B:$PATH" PP_FILM="$W/film" PP_LIB="$W/kit/lib" PP_BIN="$B" PP_PY="$B/python" PP_BLENDER=none bash "$S" "$@"')
        r = subprocess.run([BASH, "-c", sh, "x", str(self.bin), str(self.d / "w"), str(HERE.parent / "bin/scene-check"), *args],
                           capture_output=True, text=True, timeout=60)
        self.seen = (self.d / "w/seen").read_text().split()
        return r.returncode, r.stdout + r.stderr

    def names(self):
        return sorted(x.name for x in self.film.iterdir())

    def test_a_scene_with_its_own_files_only_passes_and_gets_the_rest_back(self):
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.seen, sorted([*CARRIED, "voices"]))                       # nothing else, and no examples either
        self.assertEqual((self.film / "notes.txt").read_text(), "old")
        self.assertEqual((self.film / "rule_frames.json").read_text().strip(), "new")   # an old one never hides the new
        self.assertTrue((self.film / "stills/a.png").exists() and (self.d / "w/kit/examples/c/scene.py").exists())
        self.assertFalse((self.d / "w/aside").exists())

    def test_a_scene_that_needs_a_helper_file_is_refused(self):
        (self.film / "card_boxes.py").write_text("x", encoding="utf-8")
        for args in ((), ("final",)):
            rc, out = self.check(*args, needs="scene.py card_boxes.py" if not args else "card_boxes.py")
            self.assertEqual(rc, 1)
            self.assertIn("put helper code inside scene.py", out)
            self.assertEqual((self.film / "card_boxes.py").exists(), not args)          # the builder keeps it to work on

    def test_the_final_look_leaves_nothing_for_the_sound_to_lean_on(self):
        rc, out = self.check("final")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("notes.txt", self.names())
        self.assertEqual((self.film / "rule_frames.json").read_text().strip(), "new")

    def test_a_check_that_was_cut_off_loses_nothing(self):
        (self.d / "w/aside/film").mkdir(parents=True)
        (self.d / "w/aside/film/plan.md").write_text("kept", encoding="utf-8")
        shutil.move(self.d / "w/kit/examples", self.d / "w/aside/examples")
        self.assertEqual(self.check()[0], 0)
        self.assertEqual((self.film / "plan.md").read_text(), "kept")
        self.assertTrue((self.d / "w/kit/examples/c/scene.py").exists())

    def test_a_changed_kit_is_refused(self):
        lib = self.d / "w/kit/lib"
        (lib / "__pycache__").mkdir(parents=True)
        (lib / "blocky.py").write_text("rigs", encoding="utf-8")
        (self.d / "w/kit.sum").write_text(pipe.lib_sums(lib), encoding="utf-8", newline="\n")
        (lib / "__pycache__/blocky.pyc").write_text("x", encoding="utf-8")
        self.assertEqual(self.check()[0], 0)
        for name in ("card_boxes.py", "blocky.py"):
            with self.subTest(name):
                (lib / name).write_text("changed", encoding="utf-8")
                rc, out = self.check("final")
                self.assertEqual(rc, 1)
                self.assertIn("kit/lib is not as it was given", out)
                (lib / "card_boxes.py").unlink(missing_ok=True)

    def test_the_timing_is_laid_out_before_the_build(self):
        self.tool("python", 'case "$1" in *timeline.py) echo laid > "$2/timeline.json";; esac; exit 0')
        self.tool("scene-build", 'cp "$PP_FILM/timeline.json" "$PP_FILM/../built-with"; echo x > "$PP_FILM/film.json"; ls > "$PP_FILM/../seen"')
        self.assertEqual(self.check("final")[0], 0)
        self.assertEqual((self.d / "w/built-with").read_text().strip(), "laid")
        self.assertFalse({"film.json", "check.log", "accept.log"} & set(self.names()))      # sound.py will not have them there

    def test_the_pipeline_asks_for_the_final_look(self):
        self.assertIn('["scene-check", "final"]', (HERE.parent / "pipe.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
