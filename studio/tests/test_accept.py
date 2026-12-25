"""The rules for a builder's files, and that the builder sees them itself."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import checks as C  # noqa: E402

AB = [("Small table", 8), ("Big saw", 48)]


def match(script, cards, winner, said):
    side = lambda x: [{"label": a, "count": b} for a, b in x]
    C.reveal_matches({"reveal": {"sides": side(cards), "winner": said}}, {"reveal": {"sides": side(script), "winner": winner}})


class Reveal(unittest.TestCase):
    def test_the_scripts_own_words_pass(self):
        match(AB, AB, "Big saw", "Big saw")
        match(AB, [("BIG SAW", 48), ("SMALL TABLE", 8)], "Big saw", "BIG SAW")

    def test_anything_else_is_refused_and_the_builder_is_told_the_words(self):
        for cards, said in (([("Small table", 48), ("Big saw", 8)], "Big saw"), (AB, "Small table"), ([("TABLE", 8), ("Big saw", 48)], "Big saw"),
                            ([("Small table", 9), ("Big saw", 48)], "Big saw"), ([("Big saw", 48)], "Big saw"), ([*AB, ("Axe", 1)], "Big saw")):
            with self.subTest(cards=cards, said=said), self.assertRaisesRegex(C.Bad, "Small table: 8; Big saw: 48; winner Big saw"):
                match(AB, cards, "Big saw", said)


class Own(unittest.TestCase):
    def test_the_builder_is_told_what_is_wrong(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "film"
            f.mkdir()
            (Path(t) / "given.json").write_text("{}")
            for n in ("lines.json", "script.json", "timeline.json"):
                (f / n).write_text(json.dumps({}))
            r = subprocess.run([sys.executable, "-I", str(HERE.parent / "checks.py"), "accept", str(f), str(Path(t) / "given.json")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("ACCEPT FAIL scene.py: is missing", r.stdout)

    def test_scene_check_and_the_sandbox_carry_the_rules(self):
        self.assertIn('checks.py" accept', (HERE.parent / "bin/scene-check").read_text())
        self.assertRegex((HERE.parent / "sandbox.sh").read_text(), r"\{film,checks,")


if __name__ == "__main__":
    unittest.main()
