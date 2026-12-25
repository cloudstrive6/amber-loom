"""Run as the sandbox user before anything untrusted: every wall must stand, or the job stops.
  probe.py quick|full <mode> <work>       full also walks the whole file system for anything that can be written"""
import os
import re
import socket
import subprocess
import sys


def fail(why):
    print("sandbox wall is open:", why)
    sys.exit(1)


full, mode, work = sys.argv[1] == "full", sys.argv[2], sys.argv[3]
free = {work, "/tmp", "/var/tmp", "/dev/shm"}

st = open("/proc/self/status").read()
if not re.search(r"^NoNewPrivs:\s*1$", st, re.M) or re.search(r"^Cap(Eff|Prm|Bnd|Inh|Amb):\s*0*[1-9a-f]", st, re.M):
    fail("the user can gain rights")
if len([p for p in os.listdir("/proc") if p.isdigit()]) > 5:
    fail("other processes are visible")
if [k for k in os.environ if re.search(r"TOKEN|SECRET|STATE_KEY|B2_|ACTIONS_|GITHUB_|_KEY$", k) and os.environ[k] != "sandbox-placeholder"]:
    fail("a secret name is in the environment")
for line in open("/proc/self/mountinfo"):
    at = line.split()[4].encode().decode("unicode_escape")
    if at in free or at == "/proc" or at.startswith("/proc/"):
        continue
    try:
        if any(at.startswith(d + "/") and os.stat(at).st_dev == os.stat(d).st_dev for d in free):
            continue            # an older mount, buried under a folder that was replaced
        if not os.statvfs(at).f_flag & os.ST_RDONLY:
            fail(f"{at} is not read-only")
    except OSError:
        pass                    # out of reach for this user
for d in free - {"/var/tmp"}:
    p = os.path.join(d, ".probe")
    open(p, "w").close()
    os.unlink(p)
for p in ("/run/dbus", "/run/systemd/resolve/io.systemd.Resolve", "/var/run/docker.sock"):
    if os.path.exists(p):
        fail("a system service can be reached")
if os.listdir("/home"):
    fail("the runner's home is visible")
if mode != "net":
    ports = {x.split(":")[0].strip() for x in open("/proc/net/dev").readlines()[2:]}
    # tunnel devices that the kernel adds to every new network by itself; they are down and nobody here may raise them
    if not all(re.fullmatch(r"lo|(tunl|sit|gre|gretap|erspan|ip_vti|ip6_vti|ip6tnl|ip6gre)0", x) for x in ports) or len(open("/proc/net/route").readlines()) > 1:
        fail("there is a network")
    try:
        socket.create_connection(("1.1.1.1", 443), 3)
        fail("the network answers")
    except OSError:
        pass
    try:
        socket.getaddrinfo("example.com", 443)
        fail("names can be looked up")
    except OSError:
        pass
if full:
    skip = []
    for p in sorted(free | {"/proc", "/dev"}):
        skip += ["-path", p, "-prune", "-o"]
    r = subprocess.run(["/usr/bin/find", "/", *skip, "!", "-type", "l", "-writable", "-print"], capture_output=True, text=True)
    if r.returncode < 0:
        fail("the look for open places was cut short")
    if r.stdout.strip():
        fail(", ".join(r.stdout.split("\n")[:12])[:900] + " can be written")
