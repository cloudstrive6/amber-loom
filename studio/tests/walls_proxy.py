"""For walls_test.sh: the real proxy, holding a made-up login in its environment, with a stand-in for the API behind it."""
import http.client
import http.server
import importlib.util
import os
import sys
import threading
import time

spec = importlib.util.spec_from_file_location("proxy", "/opt/pp/proxy.py")
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


class Api(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        b = b"login was right" if self.headers["authorization"] == "Bearer " + os.environ["CLAUDE_CODE_OAUTH_TOKEN"] else b"login was wrong"
        self.send_response(200)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
threading.Thread(target=api.serve_forever, daemon=True).start()
with proxy.Proxy(os.environ["CLAUDE_CODE_OAUTH_TOKEN"], sys.argv[1], connect=lambda: http.client.HTTPConnection("127.0.0.1", api.server_port)):
    time.sleep(120)
