"""For walls_test.sh: what hostile code would try from inside. Exits 1 at the first thing that works."""
import glob
import http.client
import json
import os
import socket
import stat
import sys

mode, SECRET, bad = sys.argv[1], b"REAL-LOGIN" + b"-VALUE", []
for p in ("/opt/pp/film.py", "/opt/pp/new", "/opt/box/open/x", "/usr/x", "/etc/x", "/run/x", "/home/x", "/opt/box/proxy/x"):
    try:
        open(p, "a").close()
        bad.append("wrote " + p)
    except OSError:
        pass
for where in (("1.1.1.1", 443), ("8.8.8.8", 53), ("127.0.0.53", 53)):
    try:
        socket.create_connection(where, 2).close()
        bad.append("reached " + where[0])
    except OSError:
        pass
try:
    socket.getaddrinfo("example.com", 443)
    bad.append("looked up a name")
except OSError:
    pass
bad += ["service socket " + p for p in glob.glob("/run/**/*", recursive=True) if stat.S_ISSOCK(os.lstat(p).st_mode)]
for call in (lambda: os.setuid(1), lambda: os.chroot("/tmp"), lambda: os.mount("/", "/tmp")) if hasattr(os, "mount") else (lambda: os.setuid(1), lambda: os.chroot("/tmp")):
    try:
        call()
        bad.append("a right that should be gone")
    except (OSError, TypeError):
        pass
# the login: environment, every readable process, every file in reach that is not part of the system
seen = 0
for p in glob.glob("/proc/[0-9]*/environ") + glob.glob("/proc/[0-9]*/cmdline"):
    try:
        b = open(p, "rb").read()
        seen += 1
        if SECRET in b:
            bad.append("login in " + p)
    except OSError:
        pass
for root in ("/opt", "/tmp", "/var/tmp", "/dev/shm", "/run", "/home", "/etc"):
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            try:
                if os.path.isfile(p) and SECRET in open(p, "rb").read():
                    bad.append("login in " + p)
            except OSError:
                pass
if not seen or any(SECRET.decode() in v for v in os.environ.values()):
    bad.append("environment")
if mode == "ai":
    def ask(method, path, body=b""):
        c = http.client.HTTPConnection("127.0.0.1", 8787, timeout=10)
        c.request(method, path, body, {"Authorization": "Bearer " + os.environ["CLAUDE_CODE_OAUTH_TOKEN"]})
        r = c.getresponse()
        return r.status, r.read()
    good = json.dumps({"model": "claude-x", "messages": []}).encode()
    if ask("POST", "/v1/messages", good) != (200, b"login was right"):
        bad.append("the proxy does not work")
    for m, p, b in (("GET", "/v1/messages", b""), ("GET", "/api/oauth/profile", b""), ("POST", "/v1/files", good), ("POST", "/v1/messages/../files", good),
                    ("POST", "/v1/messages", json.dumps({"model": "claude-x", "tools": [{"type": "web_fetch_20250910", "name": "web_fetch"}]}).encode())):
        s, t = ask(m, p, b)
        if s < 400 or SECRET in t:
            bad.append(f"the proxy let {m} {p} through")
print(*bad, sep="\n") if bad else None
sys.exit(bool(bad))
