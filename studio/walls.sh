#!/bin/bash
# Started by sandbox.sh as root inside new mount, process, IPC and (except mode net) network namespaces. Builds the walls,
# proves them as the sandbox user, then runs the command as that user. It stays process 1: when it ends, all inside is killed.
#   walls.sh <mode> <work> <user> <proxy socket> NAME=value... -- command...
set -euo pipefail
mode=$1; work=$2; user=$3; sock=$4; shift 4
vars=(); while [ "$1" != -- ]; do vars+=("$1"); shift; done; shift
mount --make-rprivate /
dns=""; [ "$mode" = net ] && dns=$(cat /etc/resolv.conf)
resolv=$(readlink -f /etc/resolv.conf)

# hidden: sockets of system services (D-Bus answers DNS questions), the runner's home and checkout, others' temp files
mount -t tmpfs -o mode=0755,size=64m,nosuid,nodev none /run
[ -d /home ] && mount -t tmpfs -o mode=0755,size=1m,nosuid,nodev none /home
[ -d /root ] && mount -t tmpfs -o mode=0700,size=1m,nosuid,nodev none /root
# device files stay writable on a read-only mount: AppArmor's folder has one, snap packages (on some machines only) have several
for d in /sys/kernel/security /snap /var/lib/snapd; do
  if [ -d "$d" ]; then mount -t tmpfs -o mode=0755,size=1m,nosuid,nodev none "$d"; fi
done
if [ "$mode" = net ] && [ "${resolv#/run/}" != "$resolv" ]; then
  mkdir -p "$(dirname "$resolv")"; printf '%s\n' "$dns" > "$resolv"
fi
mount -t tmpfs -o mode=1777,size=4g,nosuid,nodev none /tmp
[ -L /var/tmp ] || mount -t tmpfs -o mode=1777,size=1g,nosuid,nodev none /var/tmp
mkdir -m 1777 /tmp/.X11-unix

# a small /dev
mkdir /tmp/dev; mount -t tmpfs -o mode=0755,size=1m,nosuid none /tmp/dev
for n in null zero full random urandom tty; do touch "/tmp/dev/$n"; mount --bind "/dev/$n" "/tmp/dev/$n"; done
mkdir /tmp/dev/shm
ln -s /proc/self/fd /tmp/dev/fd; ln -s fd/0 /tmp/dev/stdin; ln -s fd/1 /tmp/dev/stdout; ln -s fd/2 /tmp/dev/stderr
mount --move /tmp/dev /dev; rmdir /tmp/dev
mount -t tmpfs -o mode=1777,size=2g,nosuid,nodev none /dev/shm
mount -t proc -o nosuid,nodev,noexec proc /proc

# everything else becomes read-only; probe.py stops the job if one mount was missed. "none": without a source, mount adds the
# options of /etc/fstab, and those of a real disk (discard, errors=) make the remount fail
mount --bind "$work" "$work"
mapfile -t mounts < /proc/self/mountinfo
for line in "${mounts[@]}"; do
  read -r _ _ _ _ at opts _ <<< "$line"
  at=$(printf '%b' "${at//\\0/\\00}")
  case "$at" in
    "$work"|/tmp|/var/tmp|/dev/shm) mount -o "remount,bind,rw,nosuid,nodev" none "$at" ;;
    /proc|/proc/*) ;;
    *) keep=""; [ "${opts/,/}" != "$opts" ] && keep=",${opts#*,}"
       case "$at" in /dev|/dev/*) ;; *) keep="$keep,nodev" ;; esac      # no device file works outside our own /dev
       mount -o "remount,bind,ro$keep" none "$at" 2> /dev/null || true ;;
  esac
done
[ "$mode" = ai ] && ip link set lo up

as_user=(setpriv --reuid "$user" --regid "$user" --clear-groups --no-new-privs --bounding-set=-all --inh-caps=-all --ambient-caps=-all
         env -i -C "$work" "${vars[@]}")
"${as_user[@]}" /usr/bin/python3 -I /opt/pp/probe.py quick "$mode" "$work" || exit 97
if [ "$mode" = ai ]; then
  as_user+=(ANTHROPIC_BASE_URL=http://127.0.0.1:8787 CLAUDE_CODE_OAUTH_TOKEN=sandbox-placeholder
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1
            /usr/bin/python3 -I /opt/pp/proxy.py relay 8787 "$sock")
fi
rc=0; "${as_user[@]}" "$@" || rc=$?
exit $rc
