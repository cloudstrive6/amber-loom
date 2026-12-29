"""The arm rules of film.py on made-up characters. Needs Blender (PP_BLENDER, or blender on the PATH); skipped without it."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO = HERE.parent
BLENDER = os.environ.get("PP_BLENDER") or shutil.which("blender")
BODY, SNAP, WHIRL, CAN = "no arm through a body", "arms never snap", "arms never whirl", "arms can be checked"
PROPS = "props never blink or jump"


class Arms(unittest.TestCase):
    @unittest.skipUnless(BLENDER, "Blender is not here")
    def test_rules(self):
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "9", "-P", str(HERE / "arms_scene.py")],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
        got = json.loads(next(x for x in r.stdout.splitlines() if x.startswith("ARMS "))[5:])
        for name in ("good", "raised beside the head", "put away", "out of the picture", "prop swapped unseen", "prop shrinks and stays away",
                     "prop turns into something else", "prop jumps at a cut", "prop steps along like a signal", "prop overlaps the next one", "prop resized while building", "prop jumps behind a wall",
                     "prop leaps at a cut", "prop leaps behind a wall", "prop moves over three frames", "prop eases out fast", "prop is knocked away",
                     "prop steps in a rhythm", "prop steps in from outside", "big prop steps a little of its size", "far prop leaps too small to see", "small prop under a turning camera", "prop ticks a little", "prop flies fast", "prop grows in one frame"):
            self.assertTrue(all(got[name].values()), (name, got[name]))
        for name, broken in (("own head", BODY), ("own torso", BODY), ("somebody else", BODY), ("snap", SNAP), ("whirl", WHIRL), ("no hand to check", CAN)):
            self.assertFalse(got[name][broken], (name, got[name]))
        for name in ("prop shrinks before the swap", "prop copy starts tiny", "prop copy starts elsewhere", "prop itself blinks",
                     "prop itself is away for a frame", "prop leaps", "prop steps out and back", "prop flickers again and again", "one leaps behind twelve hidden ones", "prop blinks beside another one"):
            self.assertEqual([k for k, ok in got[name].items() if not ok], [PROPS], (name, got[name]))
        self.assertFalse(got["own torso between two good keys"]["mid"])
        self.assertEqual({k for k, named in got["faces"].items() if named}, {"level", "level, shown later", "small, with a finer limit", "beside a squashed one",
                         "reaching behind the camera", "out of time", "an error"}, got["faces"])

    def test_film_uses_them_and_the_sandbox_has_them(self):
        film = (STUDIO / "film.py").read_text(encoding="utf-8")
        self.assertIn("watch.frame(f, cut, cam)", film)
        self.assertIn("for r in watch.rules():\n        rule(*r)", film)
        self.assertIn("{film,checks,arms,", (STUDIO / "sandbox.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
