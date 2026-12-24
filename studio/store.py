"""Private store: the channel's own private B2 bucket, under cloud/ (cloud/dry/ for no-post test runs, so a rehearsal can
never be booked). PP_STORE=dir:<path> uses a local folder instead (tests). B2_KEY_ID, B2_APP_KEY and B2_BUCKET name a
key limited to that bucket. Nothing secret is printed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

KIT_PREFIX = "cloud/"
PREFIX = "cloud/dry/" if os.environ.get("PP_DRY") == "1" else "cloud/"


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe(key: str) -> str:
    if not key or key.startswith("/") or ".." in key.split("/") or "\\" in key:
        raise ValueError("unsafe store key")
    return key


class DirStore:
    def __init__(self, root):
        self.root = Path(root)

    def _p(self, key, raw=False):
        return self.root / (_safe(key) if raw else PREFIX + _safe(key))

    def get(self, key, raw=False) -> bytes | None:
        p = self._p(key, raw)
        return p.read_bytes() if p.exists() else None

    def put(self, key, data: bytes, raw=False):
        p = self._p(key, raw)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(p)

    def download(self, key, dest, raw=False) -> bool:
        p = self._p(key, raw)
        if not p.exists():
            return False
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
        return True

    def upload(self, path, key, raw=False):
        p = self._p(key, raw)
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, p.with_name(p.name + ".part"))
        p.with_name(p.name + ".part").replace(p)

    def list(self, prefix, raw=False) -> list[str]:
        base = self.root / (prefix if raw else PREFIX + prefix)
        root = self.root if raw else self.root / PREFIX
        if not base.parent.exists():
            return []
        out = []
        for p in root.rglob("*"):
            if p.is_file() and not p.name.endswith(".part"):
                k = p.relative_to(root).as_posix()
                if k.startswith(prefix):
                    out.append(k)
        return sorted(out)

    def delete(self, key):
        self._p(key).unlink(missing_ok=True)

    def copy(self, key, raw_dest):
        dst = self.root / _safe(raw_dest)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._p(key), dst)


class B2Store:
    def __init__(self):
        from b2sdk.v2 import B2Api, InMemoryAccountInfo
        api = B2Api(InMemoryAccountInfo())
        api.authorize_account("production", os.environ["B2_KEY_ID"], os.environ["B2_APP_KEY"])
        self.bucket = api.get_bucket_by_name(os.environ["B2_BUCKET"])

    def _k(self, key, raw=False):
        return _safe(key) if raw else PREFIX + _safe(key)

    def get(self, key, raw=False):
        import io
        try:
            buf = io.BytesIO()
            self.bucket.download_file_by_name(self._k(key, raw)).save(buf)
            return buf.getvalue()
        except Exception as e:  # b2sdk raises FileNotPresent for a missing file
            if type(e).__name__ in ("FileNotPresent", "FileNotFound"):
                return None
            raise

    def put(self, key, data: bytes, raw=False):
        self.bucket.upload_bytes(data, self._k(key, raw))

    def download(self, key, dest, raw=False) -> bool:
        try:
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            self.bucket.download_file_by_name(self._k(key, raw)).save_to(str(dest))
            return True
        except Exception as e:
            if type(e).__name__ in ("FileNotPresent", "FileNotFound"):
                return False
            raise

    def upload(self, path, key, raw=False):
        self.bucket.upload_local_file(local_file=str(path), file_name=self._k(key, raw))

    def list(self, prefix, raw=False):
        full = self._k(prefix, raw) if prefix else ("" if raw else PREFIX)
        base = "" if raw else PREFIX
        return sorted(fv.file_name[len(base):] for fv, _ in self.bucket.ls(full, recursive=True))

    def delete(self, key):
        fv = self.bucket.get_file_info_by_name(self._k(key))
        self.bucket.api.delete_file_version(fv.id_, fv.file_name)

    def copy(self, key, raw_dest):
        fv = self.bucket.get_file_info_by_name(self._k(key))
        self.bucket.copy(fv.id_, _safe(raw_dest))


def open_store():
    spec = os.environ.get("PP_STORE", "")
    if spec.startswith("dir:"):
        return DirStore(spec[4:])
    return B2Store()


def get_json(store, key, default=None):
    b = store.get(key)
    return default if b is None else json.loads(b.decode("utf-8"))


def put_json(store, key, obj):
    store.put(key, (json.dumps(obj, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))
