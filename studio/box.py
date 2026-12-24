"""Sealed boxes for anything passed between jobs. Artifacts of a public repo can be downloaded by strangers, so every
bundle is packed and encrypted (AES-256-GCM, in chunks, so a cut or reordered file is refused).

Two keys:
  - STATE_KEY (a repo secret) seals what a trusted job hands on. Only a job's first step ("open") sees it.
  - "open" also makes a random one-time key and stores it sealed under STATE_KEY. The step after an AI (or AI-written
    code) seals the results with that one-time key, so no step that follows AI work ever needs a secret.

The boxes are public, so anyone may try keys on them for ever. STATE_KEY therefore must be a long random text (32 characters
or more) and goes through scrypt with a fresh salt for every box. Nothing plain is ever written to the upload folder:
a box is finished in memory, written next to it and moved in, and `verify` looks at every file once more before an upload.

Runs on its own with the system's Python:  box.py open | seal | verify   (see main)
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import os
import re
import secrets
import stat
import struct
import sys
import tarfile
import tempfile
from pathlib import Path

MAGIC = b"PPBOX2\n"
CHUNK = 16 << 20
HEAD = len(MAGIC) + 16 + 8       # magic, salt, nonce base
KEY_LEN = 32                     # characters STATE_KEY must have at least
FILE_MAX, TOTAL_MAX, COUNT_MAX = 64 << 20, 3 << 30, 6000     # what a job may give back


class BadBox(Exception):
    """The box was changed, cut short, sealed for something else, or holds something it may not hold."""


def state_key() -> str:
    k = os.environ.get("STATE_KEY", "").strip()
    if len(k) < KEY_LEN:
        raise BadBox(f"STATE_KEY is missing or shorter than {KEY_LEN} characters")
    return k


def _derive(key, salt: bytes) -> bytes:
    """A text key (STATE_KEY) is stretched with scrypt; a random one-time key is only mixed with the salt."""
    if isinstance(key, str):
        return hashlib.scrypt(key.encode(), salt=b"studio-box-v2" + salt, n=1 << 15, r=8, p=1, maxmem=64 << 20, dklen=32)
    return hmac.new(key, b"studio-box-v2" + salt, hashlib.sha256).digest()


def seal(data: bytes, key, label: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, base = secrets.token_bytes(16), secrets.token_bytes(8)
    c, out, n = AESGCM(_derive(key, salt)), io.BytesIO(), max(1, -(-len(data) // CHUNK))
    out.write(MAGIC + salt + base)
    for i in range(n):
        aad = f"{label}|{i}|{int(i == n - 1)}".encode()
        ct = c.encrypt(base + struct.pack(">I", i), data[i * CHUNK:(i + 1) * CHUNK], aad)
        out.write(struct.pack(">I", len(ct)) + ct)
    return out.getvalue()


def unseal(blob: bytes, key, label: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(MAGIC) or len(blob) < HEAD:
        raise BadBox("not a sealed box")
    salt, base = blob[len(MAGIC):HEAD - 8], blob[HEAD - 8:HEAD]
    pos, c, parts, i = HEAD, AESGCM(_derive(key, salt)), [], 0
    while pos < len(blob):
        if pos + 4 > len(blob):
            raise BadBox("the box is cut short")
        n = struct.unpack(">I", blob[pos:pos + 4])[0]
        ct = blob[pos + 4:pos + 4 + n]
        pos += 4 + n
        try:
            parts.append(c.decrypt(base + struct.pack(">I", i), ct, f"{label}|{i}|{int(pos >= len(blob))}".encode()))
        except (InvalidTag, ValueError):
            raise BadBox("the box was changed, cut short or sealed for something else") from None
        i += 1
    if not parts:
        raise BadBox("the box is empty")
    return b"".join(parts)


def pack(root, only=None) -> bytes:
    """Every regular file under root (never links, never special files)."""
    root, buf = Path(root), io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for p in sorted(root.rglob("*")):
            name = p.relative_to(root).as_posix()
            st = p.lstat()
            if not stat.S_ISREG(st.st_mode) or (only and not only(name)):
                continue
            ti = tarfile.TarInfo(name)
            data = p.read_bytes()
            ti.size, ti.mtime, ti.mode = len(data), 0, 0o644
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")


def unpack(data: bytes, dest, allow=None, max_files=6000, max_bytes=3 << 30, skip_unknown=False) -> list[str]:
    """Write a tar's files under dest. Refuses links, special files, odd names and anything over the limits. With
    `allow` (a function of the name) other names are refused, or left out when skip_unknown is set."""
    dest, seen, total = Path(dest), [], 0
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
            for m in tf:
                if m.isdir():
                    continue
                if not m.isfile() or not NAME.fullmatch(m.name) or ".." in m.name:
                    raise BadBox("the bundle holds something that is not a plain file")
                if allow and not allow(m.name):
                    if skip_unknown:
                        continue
                    raise BadBox("the bundle holds an unexpected file")
                total += m.size
                if m.name in seen or len(seen) >= max_files or total > max_bytes:
                    raise BadBox("the bundle is over its limits or names a file twice")
                p = dest / m.name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(tf.extractfile(m).read())
                seen.append(m.name)
    except tarfile.TarError:
        raise BadBox("the bundle is not readable") from None
    return seen


# ------------------------------------------------------------------ between jobs
def run_label(stage: str) -> str:
    return f"{stage}|{os.environ.get('GITHUB_RUN_ID', 'local')}"


def send(root, out, stage: str):
    """Trusted job: hand a folder to the next job."""
    move_in(out, "in.box", seal(pack(root), state_key(), "in|" + run_label(stage)))


def receive(box, dest, stage: str, keyfile, out, part=""):
    """First step of an AI or render job: unpack the bundle, make the one-time key for the results."""
    names = unpack(unseal((Path(box) / "in.box").read_bytes(), state_key(), "in|" + run_label(stage)), dest)
    os.chmod(dest, 0o700)               # shut until the sandbox is lent the folder
    key = secrets.token_bytes(32)
    move_in(out, "key.box", seal(key, state_key(), "key|" + run_label(stage + part)))
    kf = Path(keyfile)
    kf.parent.mkdir(parents=True, exist_ok=True)
    kf.write_bytes(key)
    os.chmod(kf, 0o600)
    return names


def move_in(out, name, blob: bytes):
    """Only a finished box ever enters the upload folder."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".sealing-", dir=out.resolve().parent)
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    os.replace(tmp, out / name)


def _read(p: Path) -> bytes | None:
    """A plain file's bytes; None for a link, a device, a pipe, a file with a second name, or one that is too large."""
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > FILE_MAX:
            return None
        b = f.read(FILE_MAX + 1)
    return b if len(b) <= FILE_MAX else None


def collect(work, take) -> bytes:
    """A tar of the named files of a work folder (`src=name`). The folder was written by untrusted code: anything that is not a
    plain file with a plain name is left out, and links are never followed."""
    work, buf = Path(work).resolve(), io.BytesIO()
    total = count = 0
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for spec in take:
            src, dst = spec.split("=", 1)
            base = work / src
            if not os.path.lexists(base) or base.resolve() != base:       # missing, or a link somewhere on the way
                continue
            found = [base] if not base.is_dir() else [Path(d) / n for d, _, names in os.walk(base) for n in names]
            for p in sorted(found):
                rel = dst if p == base else p.relative_to(base).as_posix()
                rel = rel if p == base or dst == "." else f"{dst}/{rel}"
                if not NAME.fullmatch(rel):
                    continue
                b = _read(p)
                if b is None:
                    continue
                total, count = total + len(b), count + 1
                if total > TOTAL_MAX or count > COUNT_MAX:
                    raise BadBox("the job gave back too much")
                ti = tarfile.TarInfo(rel)
                ti.size, ti.mtime, ti.mode = len(b), 0, 0o644
                tf.addfile(ti, io.BytesIO(b))
    return buf.getvalue()


def give_back(work, take, out, stage: str, keyfile):
    """Last step of an AI or render job: needs no secret, only the one-time key, which is deleted here."""
    kf = Path(keyfile)
    key = kf.read_bytes()
    kf.unlink()
    move_in(out, "out.box", seal(collect(work, take), key, "out|" + run_label(stage)))


def sealed(p) -> bool:
    """Has this file the shape of a finished box, from its first to its last byte?"""
    p = Path(p)
    if p.is_symlink() or not p.is_file() or p.suffix != ".box":
        return False
    size = p.stat().st_size
    with open(p, "rb") as f:
        head, pos, n = f.read(HEAD), HEAD, 0
        if len(head) != HEAD or not head.startswith(MAGIC):
            return False
        while pos < size:
            x = f.read(4)
            if len(x) != 4:
                return False
            k = struct.unpack(">I", x)[0]
            if not 16 <= k <= CHUNK + 16 or pos + 4 + k > size:
                return False
            pos, n = pos + 4 + k, n + 1
            f.seek(pos)
    return n > 0


def verify(out) -> bool:
    """The last look before an upload: only finished boxes may be there, or nothing goes up."""
    names = [Path(d) / x for d, ds, fs in os.walk(out) for x in fs + [y for y in ds if (Path(d) / y).is_symlink()]]
    return bool(names) and all(sealed(p) for p in names)


def take_back(box, dest, stage: str, **limits) -> list[str]:
    """Trusted job: open what an AI or render job gave back. The contents stay untrusted data."""
    b = Path(box)
    if not (b / "key.box").is_file() or not (b / "out.box").is_file():
        raise BadBox("the job gave nothing back")
    key = unseal((b / "key.box").read_bytes(), state_key(), "key|" + run_label(stage))
    return unpack(unseal((b / "out.box").read_bytes(), key, "out|" + run_label(stage)), dest, **limits)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=("open", "seal", "verify"))
    for n in ("stage", "part", "box", "work", "out", "key"):
        p.add_argument("--" + n, default="")
    p.add_argument("--take", nargs="*", default=[])
    a = p.parse_args(argv)
    try:
        if a.cmd == "open":
            receive(a.box, a.work, a.stage, a.key, a.out, a.part)
        elif a.cmd == "seal":
            give_back(a.work, a.take, a.out, a.stage + a.part, a.key)
        elif not verify(a.out):
            print("::error::the upload folder holds something that is not sealed; nothing is uploaded")
            return 1
    except Exception as e:                  # never a path or a content in the public log
        print(f"::error::{a.cmd} failed ({type(e).__name__}{': ' + str(e) if isinstance(e, BadBox) else ''})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
