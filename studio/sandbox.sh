#!/usr/bin/env bash
# Runs AI work, AI-written code and third-party model packages as a separate user behind walls (walls.sh, probe.py).
#   sandbox.sh setup                          once per job, before anything untrusted: user, root-owned tools, a full check
#   sandbox.sh lend <work folder>             hand a folder to the user
#   sandbox.sh run  <work folder> <cmd...>    no network at all
#   sandbox.sh ai   <work folder> <cmd...>    no network; 127.0.0.1:8787 leads to the login proxy's socket (proxy.py)
#   sandbox.sh net  <work folder> <cmd...>    network on, for installing model packages; every other folder in /box stays shut
#   sandbox.sh stop                           kill whatever the user still runs, now
#   sandbox.sh done <work folder>             nothing of the user may still run; then take the folder back
# PP_BOX_SECONDS=<n> kills a run, ai or net call and all inside it after n seconds. Killing this script is not enough: the
# sandbox belongs to root and would live on.
# In every mode only <work folder> and a private /tmp can be written, no key is in reach and other processes are invisible.
set -euo pipefail
mode=$1; shift
user=${PP_BOX_USER:-ppbox}
bin=/opt/pp
sock=${PP_PROXY_SOCK:-/box/proxy/sock}
here=$(cd "$(dirname "$0")" && pwd)

stop() {   # nothing of the user may be left, seen twice in a row (a sandbox may just be starting)
  local clear=0
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    sudo -n pkill -KILL -u "$user" || true
    if pgrep -u "$user" > /dev/null; then clear=0; else clear=$((clear + 1)); fi
    [ "$clear" -ge 2 ] && return 0
    sleep 0.5
  done
  echo "the sandbox user still runs something"; return 1
}

enter() {   # enter <mode> <work> <cmd...>
  local m=$1 work=$2; shift 2
  local net=(--net); [ "$m" = net ] && net=()
  local limit=(); [ -n "${PP_BOX_SECONDS:-}" ] && limit=(/usr/bin/timeout --signal=KILL "$PP_BOX_SECONDS")
  sudo -n env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "${limit[@]}" \
    /usr/bin/unshare --mount --pid --ipc --uts "${net[@]}" --fork --kill-child=KILL -- \
    /bin/bash "$bin/walls.sh" "$m" "$work" "$user" "$sock" \
    HOME="$work/home" USER="$user" LANG=C.UTF-8 PATH="$bin/bin:/usr/local/bin:/usr/bin:/bin" TMPDIR="$work/tmp" \
    PP_LIB="$work/kit/lib" PP_FILM="$work/film" PP_FONT="${PP_FONT:-/usr/share/fonts/truetype/lato/Lato-Black.ttf}" \
    PP_PY=/usr/bin/python3 PP_PY311="${pythonLocation:-/usr}/bin/python3" PP_BLENDER=/opt/blender/blender PP_BIN="$bin" \
    PYTHONDONTWRITEBYTECODE=1 -- "$@"
}

case "$mode" in
  setup)
    id "$user" >/dev/null 2>&1 || sudo useradd --system --shell /usr/sbin/nologin --user-group "$user"
    # the runner image leaves /opt and /usr/share open to everyone: close whatever the runner executes or reads later
    for d in ${PP_HARDEN:-/opt /usr /etc /home}; do
      sudo find "$d" -xdev \( -type f -o -type d \) -perm /022 -exec chmod go-w {} +
    done
    sudo rm -rf "$bin"
    sudo install -d -o root -g root -m 0755 "$bin" "$bin/bin" "$bin/requirements"
    sudo install -o root -g root -m 0644 "$here"/{film,checks,arms,box,proxy,probe,voices,ears}.py "$here/walls.sh" "$bin/"
    sudo install -o root -g root -m 0644 "$here"/requirements/{build,voice,ears}.txt "$bin/requirements/"
    sudo install -o root -g root -m 0755 "$here"/bin/* "$bin/bin/"
    t=/box/walls; mkdir -p "$t"
    bash "$here/sandbox.sh" lend "$t"
    for m in run ai net; do enter "$m" "$t" /usr/bin/python3 -I "$bin/probe.py" full "$m" "$t"; done
    bash "$here/sandbox.sh" done "$t"
    echo "sandbox ready"
    ;;
  lend)
    work=$(readlink -f "$1")
    mkdir -p "$work/home" "$work/tmp" "$work/film"
    sudo chown -R -h "$user:$user" "$work"
    sudo chmod 0755 "$work"        # the runner reads the prompt here; it never writes here while the folder is lent
    ;;
  run|ai|net)
    work=$(readlink -f "$1"); shift
    enter "$mode" "$work" "$@"
    ;;
  stop) stop ;;
  done)
    work=$(readlink -f "$1")
    # each sandbox dies with its first process; this is the second lock
    stop
    sudo chown -R -h "$(id -u):$(id -g)" "$work"
    chmod 0700 "$work"
    ;;
  *) echo "unknown mode"; exit 2 ;;
esac
