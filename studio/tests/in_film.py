"""Test stand-in for sandbox.sh ai: runs the command inside the film folder."""
import os
import subprocess
import sys

env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
if any("test-login" in v for v in os.environ.values()):
    sys.exit("the login came along")
env["CLAUDE_CODE_OAUTH_TOKEN"] = "sandbox-placeholder"
sys.exit(subprocess.run(sys.argv[2:], cwd=os.path.join(sys.argv[1], "film"), env=env).returncode)
