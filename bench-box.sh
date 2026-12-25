#!/bin/bash
# Temporary: every sandboxed tool once, on a real machine, with made-up input.
set -euo pipefail
s="bash studio/sandbox.sh"; say() { echo "== $SECONDS s: $*"; }
speech() { sudo apt-get install -y -qq espeak-ng > /dev/null; espeak-ng -w "$1" "The quick brown fox jumps over the lazy dog, and then it sits down for a while."; }
case "$1" in
 voice) bash studio/setup.sh base science;; ears) bash studio/setup.sh base media;;
 blender) bash studio/setup.sh base blender science;;
 claude) python -m pip install -q --require-hashes --only-binary=:all: -r studio/requirements/ai.txt; bash studio/setup.sh base blender science claude;;
esac
say tools; $s setup; say walls; mkdir -p /box/w/film
case "$1" in
 voice)
  mkdir -p /box/w/part0/cast /box/tts; speech /box/w/part0/cast/ref_a.wav
  echo '{"minutes":15,"takes":1,"seed":7,"lines":[{"id":"l01","who":"a","style":"calm","text":"This is a short test."}]}' > /box/w/part0/job.json
  $s lend /box/tts; $s net /box/tts tts-setup; say model
  $s lend /box/w; $s run /box/w tts-speak /box/w/part0 /box/w/takes; ls -l /box/w/takes;;
 ears)
  mkdir /box/ears; speech /box/w/a.wav; $s lend /box/ears; $s net /box/ears ears-setup; say model
  $s lend /box/w; $s run /box/w ears-listen /box/w/o.json /box/w/a.wav; cat /box/w/o.json; echo;;
 blender)
  cp bench_loop.py /box/w/film/scene.py; cp studio/film.py /box/w/film/film_py.txt
  $s lend /box/w; $s run /box/w scene-build || { sudo tail -30 /box/w/film/build.log; exit 1; }; sudo grep LOOP /box/w/film/build.log; $s run /box/w py-kit -c "import numpy,scipy,PIL,soundfile;print('sound tools ok')";;
 claude)
  $s lend /box/w; $s run /box/w /opt/claude/bin/claude --version
  python - <<'P'
import os, sys; sys.path.insert(0, "studio")
import agent
box = ["bash", os.path.abspath("studio/sandbox.sh")]
real = agent._stream
def shown(*a, **k):
    r = real(*a, **k)
    for ln in r[0]: print("STREAM", ln.strip()[:400])
    print("rc", r[1], r[2], r[3]); return r
agent._stream = shown; agent.reset(calls=1, minutes=6)
agent.build("Use Bash to run: echo works > /box/w/film/hello.txt && py-kit --version . Then use Read on that file and stop.", "studio",
            prefix=[*box, "ai", "/box/w"], turns=10, timeout=300, halt=[*box, "stop"])
P
  grep -x works /box/w/film/hello.txt;;
esac
say done; $s done /box/w; echo "BENCH OK $1"
