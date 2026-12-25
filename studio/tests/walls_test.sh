#!/bin/bash
# Raises the real walls (walls.sh, probe.py, proxy.py) inside an unprivileged user namespace and attacks them. Linux or WSL, no
# sudo. Only the user switch is stood in for: one user id is all such a namespace has. tests/test_security.py runs this.
set -uo pipefail
src=$(cd "$(dirname "$0")/.." && pwd)
if [ "${1:-}" != in ]; then
  exec unshare --user --map-root-user --mount --pid --fork --kill-child=KILL --mount-proc --propagation private -- /bin/bash "$0" in
fi
bad=0; ok() { echo "ok   $1"; }; no() { echo "FAIL $1"; bad=1; }
t=$(mktemp -d /tmp/walls.XXXXXX); chmod 0755 $t; cp "$src"/{walls.sh,probe.py,proxy.py,film.py} "$src/tests/walls_attack.py" "$src/tests/walls_proxy.py" $t/
rc=$(cat /etc/resolv.conf); mount -t tmpfs none /mnt      # the big drives of a WSL machine are not part of this
r=$(readlink -m /etc/resolv.conf); mkdir -p "$(dirname "$r")"; [ -e "$r" ] || printf "%s\n" "$rc" > "$r"
printf "LABEL=cloudimg-rootfs / ext4 discard,commit=30,errors=remount-ro 0 1\n" > $t/fstab     # as on the runner
mount --bind $t/fstab /etc/fstab || no "no stand-in fstab"
# snap packages with device files, as on some of the runner's machines
if [ -d /snap ]; then mount -t tmpfs -o mode=0755 none /snap; mkdir -p /snap/core/1; touch /snap/core/1/null; mount --bind /dev/null /snap/core/1/null; fi
mount -t tmpfs -o mode=0755 none /opt; mkdir -p /opt/pp /opt/shim /opt/box/w/{home,tmp,film} /opt/box/proxy /opt/box/open
cp $t/* /opt/pp/; rm -rf $t; chmod 0777 /opt/pp /opt/box/open; chmod 0666 /opt/pp/film.py      # as open as the runner image was
printf '#!/bin/bash\na=(); for x in "$@"; do [ "$x" = --clear-groups ] && x=--keep-groups; a+=("$x"); done\nexec /usr/bin/setpriv "${a[@]}"\n' > /opt/shim/setpriv
chmod 0755 /opt/shim/setpriv
W=/opt/box/w; S=/opt/box/proxy/sock
enter() {  # enter <mode> <cmd...>
  local m=$1; shift; local net=(--net); [ "$m" = net ] && net=()
  env -i PATH=/opt/shim:/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/unshare --mount --pid --ipc --uts "${net[@]}" --fork --kill-child=KILL -- \
    /bin/bash "${WALLS:-/opt/pp/walls.sh}" "$m" $W root $S HOME=$W/home PATH=/usr/bin:/bin TMPDIR=$W/tmp PYTHONDONTWRITEBYTECODE=1 -- "$@"
}
py="/usr/bin/python3 -I"

$py /opt/pp/probe.py full run $W > /dev/null && no "the probe passes without walls" || ok "the probe fails without walls"
for m in run ai net; do enter $m $py /opt/pp/probe.py full $m $W && ok "$m: every wall stands, nothing else can be written" || no "$m: full probe"; done
sed '/|| true ;;/s/mount -o .*/true ;;/' /opt/pp/walls.sh > /opt/box/open/walls.sh
cmp -s /opt/pp/walls.sh /opt/box/open/walls.sh && no "the test did not weaken anything"
WALLS=/opt/box/open/walls.sh enter run true > /dev/null && no "a missed mount went unseen" || ok "one missed wall stops the job"
enter run $py /opt/pp/walls_attack.py run && ok "run: attacks fail" || no "run: attacks"
enter run /bin/bash -c 'setsid sleep 98765 & disown; exit 0'
sleep 0.3; grep -lsa 98765 /proc/[0-9]*/cmdline > /dev/null && no "a process outlived the sandbox" || ok "nothing outlives the sandbox"
enter run /bin/bash -c 'exit 7'; [ $? = 7 ] && ok "the exit code comes through" || no "exit code"

CLAUDE_CODE_OAUTH_TOKEN=REAL-LOGIN-VALUE $py /opt/pp/walls_proxy.py $S & p=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -S $S ] && break; sleep 0.3; done
enter ai $py /opt/pp/walls_attack.py ai && ok "ai: only the proxy answers and the login is nowhere" || no "ai: attacks"
kill $p
exit $bad
