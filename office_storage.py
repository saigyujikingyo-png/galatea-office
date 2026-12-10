"""Local immutable objects. All paths below the private service root are generated."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from central import Rejected

DIGEST = re.compile(r"[a-f0-9]{64}")
MAX_FILE = 2 << 20
MAX_STORE = 128 << 20


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private_dir(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Unsafe service path")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir() or path.stat().st_mode & 0o077:
        raise ValueError("Service directory must be private (0700)")
    return path


@contextmanager
def regular(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("Expected regular file")
        yield f


def filehash(path):
    with regular(path) as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
        return h.hexdigest()


class Objects:
    def __init__(self, root, fault=lambda point: None):
        self.root = private_dir(root)
        self.objects = private_dir(self.root / "objects")
        self.staging = private_dir(self.root / "staging")
        fsync_dir(self.root)
        self.lock = threading.RLock()
        self.fault = fault

    def path(self, digest):
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise ValueError("Bad stored object identity")
        return self.objects / digest

    def install(self, stream):
        # Caller holds the object lock until the metadata commit. GC has the same lock.
        name = self.staging / uuid.uuid4().hex
        digest, size = hashlib.sha256(), 0
        try:
            with open(name, "xb") as out:
                self.fault("stage")
                while chunk := stream.read(65536):
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise Rejected(413, "File limit exceeded")
                    digest.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
                self.fault("fsync")
            key = digest.hexdigest()
            target = self.path(key)
            if os.path.lexists(target):
                if not stat.S_ISREG(target.lstat().st_mode):
                    raise Rejected(503, "Unsafe object entry")
                if filehash(target) != key:
                    raise Rejected(503, "Object integrity unavailable")
            else:
                if (
                    size + sum(p.lstat().st_size for p in self.objects.iterdir())
                    > MAX_STORE
                ):
                    raise Rejected(507, "Service capacity reached")
                os.replace(name, target)
                fsync_dir(self.objects)
            self.fault("install")
            return key, size
        finally:
            name.unlink(missing_ok=True)

    def read(self, key):
        try:
            with regular(self.path(key)) as f:
                data = f.read(MAX_FILE + 1)
            if len(data) > MAX_FILE or hashlib.sha256(data).hexdigest() != key:
                raise ValueError("integrity")
            return data
        except (ValueError, OSError) as exc:
            raise Rejected(503, "Object unavailable or damaged") from exc


def snapshot(db, dest):
    if Path(dest).exists():
        raise ValueError("Backup destination exists")
    other = sqlite3.connect(dest)
    try:
        db.backup(other)
    finally:
        other.close()
    with regular(dest) as f:
        os.fsync(f.fileno())
    fsync_dir(Path(dest).parent)


def backup(office, destination):
    dest = Path(destination).absolute()
    if dest.is_relative_to(office.store.root) or dest.exists():
        raise ValueError("Choose a fresh independent destination")
    private_dir(dest)
    objects = private_dir(dest / "objects")
    with office.store.lock:
        with office.cv:
            snapshot(office.db, dest / "ledger.sqlite")
            keys = sorted(
                r[0] for r in office.db.execute("SELECT DISTINCT blob FROM versions")
            )
            checkpoint = office.checkpoint()
        for key in keys:
            with open(objects / key, "xb") as out:
                out.write(office.store.read(key))
                out.flush()
                os.fsync(out.fileno())
        fsync_dir(objects)
        manifest = {
            "format": 1,
            "checkpoint": checkpoint,
            "sqlite": filehash(dest / "ledger.sqlite"),
            "objects": keys,
        }
        with open(dest / "manifest.json", "x") as f:
            json.dump(manifest, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        fsync_dir(dest)
        return filehash(dest / "manifest.json")


def restore(source, dest, expected_manifest):
    """Always restore fenced; no identities or grants are usable until offline reconciliation."""
    source, dest = Path(source), Path(dest)
    if dest.exists() or filehash(source / "manifest.json") != expected_manifest:
        raise ValueError("Restore pin mismatch or destination exists")
    with regular(source / "manifest.json") as f:
        manifest = json.load(f)
    if (
        manifest["format"] != 1
        or filehash(source / "ledger.sqlite") != manifest["sqlite"]
    ):
        raise ValueError("Invalid backup database")
    root = private_dir(dest)
    # Write fence BEFORE copying anything. Failures never leave a startable service directory.
    with open(root / "RESTORE-FENCED", "x") as f:
        f.write(expected_manifest)
        f.flush()
        os.fsync(f.fileno())
    fsync_dir(root)
    store = Objects(root)
    for key in manifest["objects"]:
        target = store.path(key)
        if filehash(source / "objects" / key) != key:
            raise ValueError("Invalid backup object")
        with regular(source / "objects" / key) as f:
            if store.install(f)[0] != key:
                raise ValueError("Object changed during restore")
    with (
        regular(source / "ledger.sqlite") as f,
        open(root / "ledger.sqlite", "xb") as out,
    ):
        shutil.copyfileobj(f, out)
        out.flush()
        os.fsync(out.fileno())
    if filehash(root / "ledger.sqlite") != manifest["sqlite"]:
        raise ValueError("Database changed during restore")
    db = sqlite3.connect(root / "ledger.sqlite")
    try:
        keys = sorted(r[0] for r in db.execute("SELECT DISTINCT blob FROM versions"))
        row = db.execute("SELECT coalesce(max(id),0) FROM changes").fetchone()[0]
        if (
            keys != manifest["objects"]
            or row != manifest["checkpoint"]
            or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        ):
            raise ValueError("Snapshot and manifest disagree")
    finally:
        db.close()
    fsync_dir(root)
    return manifest["checkpoint"]


def release_restore(dest, current_backup, trusted_current_pin):
    """Offline operator explicitly supplies a separately trusted *current* backup pin."""
    dest, current = Path(dest), Path(current_backup)
    fence = dest / "RESTORE-FENCED"
    if (
        not fence.is_file()
        or filehash(current / "manifest.json") != trusted_current_pin
    ):
        raise ValueError("Current authority checkpoint unavailable")
    with regular(current / "manifest.json") as f:
        m = json.load(f)
    if (
        filehash(current / "ledger.sqlite") != m["sqlite"]
        or filehash(dest / "ledger.sqlite") != m["sqlite"]
    ):
        raise ValueError("Older/different authority snapshot remains fenced")
    for obj in m["objects"]:
        if filehash(dest / "objects" / obj) != obj:
            raise ValueError("Damaged restore")
    fence.unlink()
    fsync_dir(dest)
