"""Keeps the Claude login away from the AI's shell. Standard library only.

Proxy   runs in the runner's own process. It listens on a Unix socket, takes the caller's login header off, puts the real
        one on and forwards only the paths below to the Anthropic API. It has a request cap and never logs anything.
relay   runs inside the sandbox, which has no network at all: 127.0.0.1:<port> there leads to that socket and nowhere else.
        It knows no secret.    proxy.py relay <port> <socket> <command...>   starts the command once the port is open
"""
from __future__ import annotations

import http.client
import http.server
import json
import os
import re
import socket
import socketserver
import ssl
import subprocess
import sys
import threading

UPSTREAM = "api.anthropic.com"
PATHS = {("POST", "/v1/messages"), ("POST", "/v1/messages/count_tokens")}
QUERY = re.compile(r"(beta=true)?")
CAP = 1500                      # requests per job; a scene takes at most 600 turns
BODY = 40 << 20
DUMMY = "sandbox-placeholder"   # what the sandbox holds instead of a login
SEND = re.compile(r"(content-type|accept|user-agent|x-app|anthropic-[a-z-]+|x-stainless-[a-z-]+|x-claude-code-[a-z-]+)")
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authenticate", "set-cookie", "content-length"}


def looked_at(body: bytes):
    """(why a request may not go out or "", the request to send). What goes out is written anew from what was checked, so no
    odd spelling (an escaped letter, a key given twice) can mean one thing here and another at the API. Tools that run on Anthropic's side (web search and fetch, code, MCP) would be a
    way round the closed network."""
    try:
        d = json.loads(body)
    except (ValueError, RecursionError):
        return "not JSON", b""
    why = _refused(d)
    return why, b"" if why else json.dumps(d).encode("ascii")


def _refused(d):
    if not isinstance(d, dict) or not str(d.get("model", "")).startswith("claude-"):
        return "no Claude model"
    if d.get("mcp_servers") or d.get("container"):
        return "server-side tools"
    tools = d.get("tools") or []
    if not isinstance(tools, list) or any(not isinstance(t, dict) or t.get("type") not in (None, "custom") for t in tools):
        return "server-side tools"
    # the same for links that Anthropic's side would fetch
    if _has_url(d):
        return "a link to fetch"
    return ""


def _has_url(x):
    todo = [x]
    while todo:
        v = todo.pop()
        if isinstance(v, dict):
            s = v.get("source")
            if v.get("type") in ("image", "document") and isinstance(s, dict) and s.get("type") == "url":
                return True
            todo += v.values()
        elif isinstance(v, list):
            todo += v
    return False


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 1800

    def log_message(self, *a):
        pass

    def address_string(self):
        return "sandbox"

    def deny(self, code, why):
        b = json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": "sandbox proxy: " + why}}).encode()
        self.close_connection = True
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.send_header("x-should-retry", "false")
        self.send_header("connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def go(self):
        s = self.server
        path, _, query = self.path.partition("?")
        n = self.headers.get("content-length", "0" if self.command != "POST" else "")
        known = re.fullmatch(r"\d{1,9}", n) and int(n) <= BODY and not self.headers.get("transfer-encoding")
        # read it before any answer: closing on unread data would cut the connection and lose the refusal
        body = self.rfile.read(int(n)) if known else b""
        if (self.command, path) not in PATHS or not QUERY.fullmatch(query):
            return self.deny(404, "this path is closed")
        if not known:
            return self.deny(413, "a body of a known, allowed size is needed")
        why, body = looked_at(body)
        if why:
            return self.deny(403, why)
        with s.lock:
            s.used += 1
            over = s.used > s.cap
        if over:
            return self.deny(403, "the request cap of this job is reached")
        head = {k: v for k, v in self.headers.items() if SEND.fullmatch(k.lower())}
        betas = [x.strip() for x in head.pop("anthropic-beta", self.headers.get("anthropic-beta", "")).split(",") if x.strip()]
        head = {k: v for k, v in head.items() if k.lower() != "anthropic-beta"}
        if "oauth-2025-04-20" not in betas:
            betas.append("oauth-2025-04-20")
        head.update({"anthropic-beta": ",".join(betas), "Authorization": "Bearer " + s.token, "Accept-Encoding": "identity"})
        started = False
        try:
            c = s.connect()
            try:
                c.request("POST", self.path, body=body, headers=head)
                r = c.getresponse()
                self.close_connection = True
                self.send_response(r.status)
                started = True
                for k, v in r.getheaders():
                    if k.lower() not in HOP and s.token not in v:
                        self.send_header(k, v)
                self.send_header("connection", "close")
                self.end_headers()
                while True:
                    b = r.read1(65536)
                    if not b:
                        break
                    self.wfile.write(b)
                    self.wfile.flush()
            finally:
                c.close()
        except (OSError, http.client.HTTPException):
            self.close_connection = True
            if not started:
                self.deny(502, "the API gave no answer")

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_OPTIONS = do_PATCH = go

    def send_response(self, code, message=None):
        self.send_response_only(code, message)


class _Tcp(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "sandbox", 0

    def handle_error(self, request, client_address):
        pass


if hasattr(socket, "AF_UNIX"):
    class _Unix(_Tcp):
        address_family = socket.AF_UNIX

        def get_request(self):
            c, _ = self.socket.accept()
            return c, ("sandbox", 0)


class Proxy:
    """with Proxy(token, "/box/proxy/sock"): ...     (a (host, port) pair listens on TCP instead, for tests)"""

    def __init__(self, token, where, cap=CAP, connect=None):
        if not token or re.search(r"[\r\n]", token):
            raise ValueError("no usable login")
        self.where = where
        if isinstance(where, str):
            if os.path.lexists(where):
                os.unlink(where)
            self.srv = _Unix(where, Handler)
            os.chmod(where, 0o666)          # only the sandbox user can reach it besides the runner itself
        else:
            self.srv = _Tcp(tuple(where), Handler)
        self.srv.token, self.srv.cap, self.srv.used, self.srv.lock = token, cap, 0, threading.Lock()
        self.srv.connect = connect or (lambda: http.client.HTTPSConnection(UPSTREAM, timeout=900, context=ssl.create_default_context()))

    def __enter__(self):
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()
        self.srv.token = ""
        if isinstance(self.where, str) and os.path.lexists(self.where):
            os.unlink(self.where)


def relay(port, sock, cmd):
    class H(socketserver.BaseRequestHandler):
        def handle(self):
            u = socket.socket(socket.AF_UNIX)
            u.connect(sock)

            def pump(a, b):
                try:
                    while True:
                        d = a.recv(65536)
                        if not d:
                            break
                        b.sendall(d)
                except OSError:
                    pass
                try:
                    b.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            t = threading.Thread(target=pump, args=(self.request, u), daemon=True)
            t.start()
            pump(u, self.request)
            u.close()

    class T(socketserver.ThreadingTCPServer):
        daemon_threads = allow_reuse_address = True

        def handle_error(self, request, client_address):
            pass
    srv = T(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(relay(int(sys.argv[2]), sys.argv[3], sys.argv[4:]) if sys.argv[1:2] == ["relay"] else 2)
