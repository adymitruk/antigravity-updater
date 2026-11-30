"""Test fixture builders: synthetic asar archives, tarballs and /proc trees."""

from __future__ import annotations

import io
import json
import os
import struct
import tarfile
from pathlib import Path


def make_asar(path: Path, files: dict[str, bytes]) -> Path:
    """Write a minimal but format-correct Electron asar containing ``files``."""
    index: dict = {"files": {}}
    body = bytearray()
    for name, data in files.items():
        if "/" in name:
            head, _, tail = name.partition("/")
            index["files"].setdefault(head, {"files": {}})["files"][tail] = {
                "size": len(data),
                "offset": str(len(body)),
            }
        else:
            index["files"][name] = {"size": len(data), "offset": str(len(body))}
        body += data
    header = json.dumps(index).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(struct.pack("<4I", 4, len(header), len(header) + 4, len(header)))
        handle.write(header)
        handle.write(bytes(body))
    return path


def make_install(root: Path, product: str, *, version: str, commit: str = "0" * 40, ide_version: str = "2.9.0") -> Path:
    """Create a fake installed tree for one product."""
    if product == "ide":
        manifest = root / "resources" / "app" / "product.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps({"version": version, "commit": commit, "ideVersion": ide_version, "quality": "stable"}))
        (root / "antigravity-ide").write_text("#!/bin/sh\necho fake\n")
    else:
        make_asar(root / "resources" / "app.asar", {"package.json": json.dumps({"name": "antigravity", "productName": "Antigravity", "version": version}).encode()})
        (root / "antigravity").write_text("#!/bin/sh\necho fake\n")
    return root


def make_tarball(path: Path, top: str, *, executable: str = "antigravity", marker: bytes = b"new build") -> Path:
    """Write a tarball shaped like the vendor's: one top-level dir with a binary."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as tar:
        def add(name: str, data: bytes, mode: int = 0o644) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))

        def add_dir(name: str) -> None:
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            tar.addfile(info)

        add_dir(top)
        add(f"{top}/{executable}", b"#!/bin/sh\nexit 0\n", 0o755)
        add(f"{top}/VERSION", marker)
    return path


def make_proc(root: Path, mapping: dict[int, str]) -> Path:
    """Fake /proc: one dir per pid with an ``exe`` symlink target."""
    root.mkdir(parents=True, exist_ok=True)
    for pid, target in mapping.items():
        entry = root / str(pid)
        entry.mkdir()
        try:
            os.symlink(target, entry / "exe")
        except FileExistsError:
            pass
    return root
