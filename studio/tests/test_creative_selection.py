"""Read the assembled prompts at the model boundary. No model, network, credentials or rendering."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pipe as pipeline

MARKER = "Per-video creative selection v1."


class Captured(BaseException):
    pass


class CreativeSelection(unittest.TestCase):
    def test_writer_and_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            args = SimpleNamespace(work=tmp, result=None)
            def save(name, value):
                p = work / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(value, encoding="utf-8")
            save("ctx.json", json.dumps(dict(lessons=["prior result"], past=[], reference=[])))
            save("config.json", "{}")
            save("prompts/write.md", "Writer prompt")
            save("scene.md", "Scene prompt")
            with patch.object(pipeline.C, "script_schema", return_value={}), patch.object(pipeline.agent, "run", side_effect=Captured) as ask:
                with self.assertRaises(Captured):
                    pipeline.cmd_write(args)
                prompt = ask.call_args.args[1]
                self.assertTrue(prompt.startswith("Writer prompt"))
                self.assertIn("prior result", prompt)
                self.assertEqual(prompt.count(MARKER), 1)
                self.assertIn("compare two", prompt)
            with patch.object(pipeline.agent, "build", side_effect=Captured) as build:
                with self.assertRaises(Captured):
                    pipeline.cmd_scene(args)
                prompt = build.call_args.args[0]
                self.assertTrue(prompt.startswith("Scene prompt"))
                self.assertEqual(prompt.count(MARKER), 1)
                self.assertIn("locked script", prompt)


if __name__ == "__main__":
    unittest.main()
