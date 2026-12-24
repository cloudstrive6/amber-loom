"""What Whisper hears in the given files. Runs as the sandbox user, without network or keys.
  ears.py fetch <model folder>                       get the model (its SHA-256 is checked by the package)
  ears.py listen <model folder> <out.json> <file>... writes a list of texts, one per file"""
import json
import sys

import whisper

if sys.argv[1] == "fetch":
    whisper.load_model("small", device="cpu", download_root=sys.argv[2])
else:
    m = whisper.load_model("small", device="cpu", download_root=sys.argv[2])
    out = [m.transcribe(f, language="en", fp16=False)["text"] for f in sys.argv[4:]]
    with open(sys.argv[3], "w", encoding="utf-8") as f:
        json.dump(out, f)
