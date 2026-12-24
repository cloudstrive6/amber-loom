"""Voice takes for some of the lines, on the processor. Runs as the sandbox user; the model is pinned by revision.
  voices.py fetch <model folder>                              needs the network
  voices.py speak <model folder> <job folder> <out folder>    needs none
(job.json: {"lines": [...], "takes": n, "seed": n}; refs in cast/)"""
import json
import os
import sys
import time
from pathlib import Path

MODEL, REVISION = "openbmb/VoxCPM2", "7936080b41163874f38610f46f438e2c0757f9fd"


def fetch(model):
    from huggingface_hub import snapshot_download
    snapshot_download(MODEL, revision=REVISION, local_dir=str(model))


def main(model_dir, job, out):
    import soundfile as sf
    import torch
    from voxcpm import VoxCPM
    cfg = json.loads((job / "job.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(os.cpu_count() or 4)
    prev = torch.get_default_dtype()
    torch.set_default_dtype(torch.bfloat16)          # halves the memory peak while loading
    try:
        model = VoxCPM.from_pretrained(str(model_dir), load_denoiser=False, device="cpu")
    finally:
        torch.set_default_dtype(prev)
    sr, end = model.tts_model.sample_rate, time.time() + cfg.get("minutes", 60) * 60
    for k in range(cfg["takes"]):                    # one take of every line first, so a slow machine still gives some
        for ln in cfg["lines"]:
            if time.time() > end:
                print("time is up; the takes made so far are kept")
                return
            torch.manual_seed(cfg["seed"] + 37 * k)
            t = time.time()
            wav = model.generate(text=f"({ln['style']} tone){ln['text']}", cfg_value=2.0, inference_timesteps=10,
                                 reference_wav_path=str(job / "cast" / f"ref_{ln['who']}.wav"))
            sf.write(out / f"{ln['id']}.cand{k}.wav", wav, sr)
            print(ln["id"], k, f"{len(wav) / sr:.1f} s in {time.time() - t:.0f} s", flush=True)


if __name__ == "__main__":
    fetch(Path(sys.argv[2])) if sys.argv[1] == "fetch" else main(*map(Path, sys.argv[2:5]))
