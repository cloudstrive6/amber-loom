"""The rules for a builder's files, and that the builder sees them itself."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import checks as C  # noqa: E402
import kitlib as K  # noqa: E402
import pipe  # noqa: E402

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


class Timing(unittest.TestCase):
    def test_a_field_we_would_drop_is_refused(self):
        old = json.loads(K.scene_files(C.lines_json(K.script(), K.CFG))["lines.json"])
        C.timing(old, json.loads(json.dumps(old)))
        for change in (lambda d: d.update(voice_pitch=1.2), lambda d: d.update(fps=24), lambda d: d["lines"][0].update(gain=2)):
            new = json.loads(json.dumps(old))
            change(new)
            with self.assertRaisesRegex(C.Bad, "put back or remove: (voice_pitch|fps|gain)"):
                C.timing(old, new)


class Links(unittest.TestCase):
    def test_a_link_in_the_kit_is_never_followed(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "a.py").write_text("x")
            with mock.patch.object(Path, "is_symlink", lambda p: p.name == "a.py"), self.assertRaisesRegex(pipe.agent.Failed, "plain file"):
                pipe.lib_sums(t)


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


class Loop(unittest.TestCase):
    def cards(self, **last):
        o = json.loads(json.dumps(K.OVERLAYS))
        o["cards"][3].update(last)
        return C.overlays(o, ["l07"], ["reveal_start", "reveal_end"])

    def test_the_last_frame_shows_the_cards_of_the_first(self):
        self.cards()
        self.cards(pop=False)
        for last in ({"parts": [["OH.", "#ffffff"]]}, {"sub": "NEW"}, {"y": 0.21}, {"size": 71}, {"t1": "reveal_end"}):
            with self.subTest(last=last), self.assertRaisesRegex(C.Bad, "does not loop"):
                self.cards(**last)


if __name__ == "__main__":
    unittest.main()
