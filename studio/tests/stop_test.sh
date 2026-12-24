#!/bin/bash
# As root, in a mount and process namespace of its own: real sandbox.sh, real walls, a real second user id (no account is made).
set -uo pipefail
src=$(cd "$(dirname "$0")/.." && pwd)
if [ "${1:-}" != in ]; then
  exec unshare --mount --pid --fork --kill-child=KILL --mount-proc --propagation private -- /bin/bash "$0" in
fi
export PP_BOX_USER=54321
bad=0; ok() { echo "ok   $1"; }; no() { echo "FAIL $1"; bad=1; }
t=$(mktemp -d); cp "$src"/{walls,sandbox}.sh "$src"/{probe,proxy,film,agent,subscription}.py "$t/" 2> /dev/null
rc=$(cat /etc/resolv.conf); mount -t tmpfs none /mnt      # the big drives of a WSL machine are not part of this
r=$(readlink -m /etc/resolv.conf); mkdir -p "$(dirname "$r")"; [ -e "$r" ] || printf "%s\n" "$rc" > "$r"
mount -t tmpfs -o mode=0755 none /opt; mkdir -p /opt/pp/bin /opt/box/proxy /opt/src; cp "$t"/* /opt/pp/; cp "$t"/* /opt/src/; rm -rf "$t"
W=/opt/box/w; box="bash /opt/src/sandbox.sh"
$box lend $W
[ "$($box run $W /usr/bin/id -u)" = $PP_BOX_USER ] || no "the sandbox does not start"
alive() { pgrep -u $PP_BOX_USER > /dev/null; }

s=$SECONDS; PP_BOX_SECONDS=4 $box run $W /bin/bash -c 'setsid sleep 300 & sleep 300' > /dev/null; rc=$?
[ $rc != 0 ] && [ $((SECONDS - s)) -ge 4 ] && [ $((SECONDS - s)) -lt 12 ] && ! alive && ok "the time limit kills all of it" || no "time limit: rc $rc, $((SECONDS - s)) s"

$box run $W /bin/sleep 300 & p=$!; sleep 4; kill -KILL $p; sleep 1
alive && ok "killing only the script leaves the sandbox running (why stop exists)" || no "the old fault did not show"
$box stop && ! alive && ok "stop kills it" || no "stop"

cat > /opt/src/t.py <<'P'
import sys, time
sys.path.insert(0, "/opt/src")
import agent, os
t = time.monotonic()
got = agent._stream(["bash", "/opt/src/sandbox.sh", "run", "/opt/box/w", "/bin/sleep", "60"], "", "/opt", dict(os.environ), 4, (), ["bash", "/opt/src/sandbox.sh", "stop"])
sys.exit(0 if "timed out" in str(got[2]) and 4 <= time.monotonic() - t < 12 else 1)
P
python3 /opt/src/t.py && ! alive && ok "agent.py's own limit reaches inside" || no "agent.py's limit"
exit $bad
