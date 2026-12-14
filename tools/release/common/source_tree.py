"""Fingerprint the exact tracked and unignored source files used by a local build."""

import hashlib
import os
from pathlib import Path
import subprocess


def file_digest(path: Path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest


def source_tree_digest(repo: Path) -> str:
    """Include uncommitted source edits without changing the checkout."""
    repo = Path(repo).resolve()
    digest = hashlib.sha256()
    listed = subprocess.check_output(("git", "-C", str(repo), "ls-files", "-z",
                                      "--cached", "--others", "--exclude-standard"))
    for raw in sorted(set(listed.split(b"\0")) - {b""}):
        path = repo / os.fsdecode(raw)
        if path.is_symlink():
            item = b"symlink\0" + os.fsencode(os.readlink(path))
        elif path.is_file():
            item = b"file\0" + file_digest(path).digest()
        else:
            item = b"absent"
        digest.update(raw + b"\0" + item + b"\0")
    return "sha256:" + digest.hexdigest()
