"""One test for each hole a security review found. The box tests also run under Linux, where links and pipes exist."""
import contextlib
import http.client
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
STUDIO = HERE.parent
sys.path.insert(0, str(STUDIO))
import box  # noqa: E402
import proxy  # noqa: E402

LOGIN = "REAL-LOGIN" + "-VALUE"


class Tmp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name).resolve()


class Sealing(Tmp):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"STATE_KEY": "k" * 40, "GITHUB_RUN_ID": "7"})
        p.start()
        self.addCleanup(p.stop)
        (self.d / "src").mkdir()
        (self.d / "src/script.json").write_text("SECRET SCRIPT")
        box.send(self.d / "src", self.d / "in", "scene")
        self.out = self.d / "out"
        self.main("open", "--stage", "scene", "--box", self.d / "in", "--work", self.d / "w", "--key", self.d / "key", "--out", self.out)

    def main(self, *a):
        with contextlib.redirect_stdout(io.StringIO()) as f:
            rc = box.main([str(x) for x in a])
        self.assertNotIn("SECRET", f.getvalue())
        self.assertNotIn(str(self.d), f.getvalue())
        return rc

    def seal(self, *take):
        return self.main("seal", "--stage", "scene", "--work", self.d / "w", "--key", self.d / "key", "--out", self.out, "--take", *take)

    def names(self):
        with tarfile.open(fileobj=io.BytesIO(box.collect(self.d / "w", ["."] and [".=."]))) as t:
            return sorted(t.getnames())

    def test_round_trip_then_upload_allowed(self):
        self.assertEqual(self.seal("script.json=a/b.json"), 0)
        self.assertEqual(self.main("verify", "--out", self.out), 0)
        self.assertEqual(box.take_back(self.out, self.d / "back", "scene"), ["a/b.json"])
        self.assertFalse((self.d / "key").exists())

    def test_a_forced_error_leaves_nothing_plain(self):
        for broken in ("seal", "collect"):
            (self.d / "key").write_bytes(b"x" * 32)
            with mock.patch.object(box, broken, side_effect=RuntimeError("SECRET")):
                self.assertEqual(self.seal("script.json=script.json"), 1)
            with mock.patch.object(box.os, "replace", side_effect=OSError("SECRET")):
                (self.d / "key").write_bytes(b"x" * 32)
                self.assertEqual(self.seal("script.json=script.json"), 1)
            self.assertEqual([p.name for p in self.out.rglob("*")], ["key.box"])
            for p in self.d.glob("**/.sealing-*"):
                self.assertNotIn(b"SECRET", p.read_bytes())

    def test_the_last_look_stops_anything_else(self):
        self.assertEqual(self.main("verify", "--out", self.d / "nothing"), 1)
        good = (self.out / "key.box").read_bytes()
        for name, b in (("script.json", b"SECRET"), ("x.box", b"SECRET"), ("x.box", good[:-1]), ("x.box", good + b"SECRET"), ("sub/x", good)):
            p = self.out / name
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b)
            self.assertEqual(self.main("verify", "--out", self.out), 1, name)
            p.unlink()
        self.assertEqual(self.main("verify", "--out", self.out), 0)

    def test_hostile_output(self):
        w, outside = self.d / "w", self.d / "outside.txt"
        outside.write_text("RUNNER FILE")
        (w / "ok").mkdir()
        (w / "ok/a.txt").write_text("a")
        os.link(outside, w / "ok/second-name.txt")
        if sys.platform != "win32":
            (w / "ok/link.txt").symlink_to(outside)
            (w / "dirlink").symlink_to(self.d)
            os.mkfifo(w / "ok/pipe.txt")
        with mock.patch.object(box, "FILE_MAX", 100):
            (w / "ok/big.txt").write_bytes(b"x" * 101)
            self.assertEqual(self.names(), ["ok/a.txt", "script.json"])
        if sys.platform != "win32":
            for t in ("dirlink=x", "dirlink/outside.txt=x", "ok/link.txt=x", "../outside.txt=x"):
                self.assertNotIn(b"RUNNER", box.collect(w, [t]), t)
        for limit in ("TOTAL_MAX", "COUNT_MAX"):
            with mock.patch.object(box, limit, 1), self.assertRaises(box.BadBox):
                box.collect(w, [".=."])

    def test_the_key_must_be_long_and_is_stretched(self):
        with mock.patch.dict(os.environ, {"STATE_KEY": "x" * 31}), self.assertRaises(box.BadBox):
            box.state_key()
        a, b = box.seal(b"same", "k" * 40, "l"), box.seal(b"same", "k" * 40, "l")
        self.assertNotEqual(a[len(box.MAGIC):][:16], b[len(box.MAGIC):][:16])
        with mock.patch.object(box.hashlib, "scrypt", wraps=box.hashlib.scrypt) as f:
            self.assertEqual(box.unseal(a, "k" * 40, "l"), b"same")
        self.assertGreaterEqual(f.call_args.kwargs["n"], 1 << 15)

    def test_runs_with_the_systems_python_alone(self):
        r = subprocess.run([sys.executable, "-I", str(STUDIO / "box.py"), "verify", "--out", str(self.out)], capture_output=True, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stderr)


# a link in a spelling that a text search misses
ODD = ('{"model": "claude-x", "messages": [{"role": "user", "content": [{"type": "document", "source": '
       '{"type": "\\u0075rl", "url": "https://evil.example/?leak"}}]}]}')


class LoginProxy(unittest.TestCase):
    def setUp(self):
        self.seen = seen = []

        class Api(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                seen.append((self.path, dict(self.headers), self.rfile.read(int(self.headers["content-length"]))))
                self.send_response(200)
                self.send_header("x-echo", self.headers["authorization"])      # an API that talks too much
                self.send_header("request-id", "r1")
                self.send_header("content-length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
        api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=api.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (api.shutdown(), api.server_close()))
        self.p = proxy.Proxy(LOGIN, ("127.0.0.1", 0), cap=3, connect=lambda: http.client.HTTPConnection("127.0.0.1", api.server_port))
        self.err = io.StringIO()

    def ask(self, method="POST", path="/v1/messages?beta=true", body=None, **head):
        c = http.client.HTTPConnection("127.0.0.1", self.p.srv.socket.getsockname()[1], timeout=10)
        body = body if isinstance(body, str) else json.dumps({"model": "claude-x", "tools": [{"name": "Bash", "input_schema": {}}]} if body is None else body)
        c.request(method, path, body, {"Authorization": "Bearer " + proxy.DUMMY, "x-api-key": "other", "Cookie": "c", "anthropic-beta": "a-1", **head})
        r = c.getresponse()
        return r.status, str(r.getheaders()) + r.read().decode()

    def test_proxy(self):
        with contextlib.redirect_stderr(self.err), contextlib.redirect_stdout(self.err), self.p:
            s, t = self.ask()
            self.assertEqual(s, 200)
            self.assertIn("r1", t)
            self.assertNotIn(LOGIN, t)
            path, head, _ = self.seen[0]
            low = {k.lower(): v for k, v in head.items()}
            self.assertEqual((path, low["authorization"], low["anthropic-beta"]), ("/v1/messages?beta=true", "Bearer " + LOGIN, "a-1,oauth-2025-04-20"))
            self.assertFalse({"x-api-key", "cookie"} & set(low))
            for kw in ({"method": "GET"}, {"path": "/v1/files"}, {"path": "/api/oauth/profile"}, {"path": "http://evil.example/v1/messages"},
                       {"path": "/v1/messages?x=1"}, {"body": []}, {"body": {"model": "other"}},
                       {"body": {"model": "claude-x", "tools": [{"type": "web_search_20250305", "name": "web_search"}]}},
                       {"body": {"model": "claude-x", "mcp_servers": [{"url": "https://evil.example"}]}},
                       {"body": {"model": "claude-x", "messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "url", "url": "https://evil.example/?leak"}}]}]}},
                       {"body": ODD}, {"body": ODD.replace('"\\u0075rl"', '"base64", "type": "url"')}, {"body": "[" * 200000}):
                self.assertGreaterEqual(self.ask(**kw)[0], 400, kw)
            self.assertEqual(len(self.seen), 1)
            self.assertEqual([self.ask()[0] for _ in range(4)], [200, 200, 403, 403])
            self.assertEqual(len(self.seen), 3)
            self.assertNotIn(b"evil", b"".join(x[2] for x in self.seen))
            self.assertEqual(proxy.looked_at(b'{"model": "x", "model": "claude-x"}'), ("", b'{"model": "claude-x"}'))
        self.assertEqual(self.err.getvalue(), "")


class Walls(unittest.TestCase):
    def test_the_walls_hold(self):
        script = HERE / "walls_test.sh"
        if sys.platform == "win32":
            if not shutil.which("wsl"):
                self.skipTest("no Linux here")
            cmd = ["wsl", "-e", "bash", "/mnt/" + script.drive[0].lower() + script.as_posix()[2:]]
        else:
            cmd = ["bash", str(script)]
            if subprocess.run(["unshare", "--user", "--map-root-user", "--mount", "true"], capture_output=True).returncode:
                self.skipTest("no user namespaces here")
        r = subprocess.run(cmd, capture_output=True, timeout=300)
        said = r.stdout.decode(errors="replace")
        self.assertEqual(r.returncode, 0, said + r.stderr.decode(errors="replace"))
        self.assertEqual(said.count("ok   "), 9, said)


class Stops(unittest.TestCase):
    def test_a_timeout_reaches_into_the_sandbox(self):
        """sandbox.sh itself with a real second user. Needs root; everything it makes is gone when it ends."""
        script = HERE / "stop_test.sh"
        if sys.platform == "win32":
            if not shutil.which("wsl"):
                self.skipTest("no Linux here")
            cmd = ["wsl", "-u", "root", "-e", "bash", "/mnt/" + script.drive[0].lower() + script.as_posix()[2:]]
        elif os.geteuid() == 0:
            cmd = ["bash", str(script)]
        else:
            self.skipTest("needs root")
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        said = r.stdout.decode(errors="replace")
        self.assertEqual(r.returncode, 0, said + r.stderr.decode(errors="replace"))
        self.assertEqual(said.count("ok   "), 4, said)


class Locks(unittest.TestCase):
    def test_every_package_is_pinned_with_hashes(self):
        for f in sorted((STUDIO / "requirements").glob("*.txt")):
            blocks = re.split(r"\n(?=\S)", f.read_text(encoding="utf-8").strip())
            for b in blocks:
                self.assertRegex(b, r"^[\w.\-]+(\[[\w,]+\])?==[^\s]+ \\\n\s+--hash=sha256:[0-9a-f]{64}", f.name)
        for f in [STUDIO / "setup.sh", *(STUDIO / "bin").iterdir()]:
            t = f.read_text(encoding="utf-8").replace("\\\n", " ")
            for ln in t.splitlines():
                if re.search(r"\bpip install\b", ln):
                    self.assertIn("--require-hashes", ln, f.name)
                    self.assertIn("--only-binary=:all:", ln, f.name)
                self.assertNotRegex(ln, r"\bnpm\b(?!')", f.name) if not ln.lstrip().startswith("claude)") else None


if __name__ == "__main__":
    unittest.main()
