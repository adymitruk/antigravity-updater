"""Locate installed Antigravity products and read their versions.

No network access. Every function takes the directory it inspects, so tests can
point it at a temporary tree.

Two products, two layouts:

  Antigravity IDE  (~/Tools/Antigravity IDE)   VS Code fork -> resources/app/product.json
  Antigravity app  (~/Tools/Antigravity-x64)   plain Electron -> resources/app.asar
"""

from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass
from pathlib import Path

DEFAULT_IDE_DIR = Path.home() / "Tools" / "Antigravity IDE"
DEFAULT_APP_DIR = Path.home() / "Tools" / "Antigravity-x64"

IDES = ("ide", "app")


class InstallMissing(Exception):
    """The install directory or its manifest is not there."""


@dataclass(frozen=True)
class Installed:
    product: str          # "ide" | "app"
    path: Path
    version: str          # product version as the bundle reports it
    ide_version: str | None = None
    commit: str | None = None
    build: str | None = None


def ide_dir() -> Path:
    return Path(os.environ.get("ANTIGRAVITY_IDE_DIR", DEFAULT_IDE_DIR)).expanduser()


def app_dir() -> Path:
    return Path(os.environ.get("ANTIGRAVITY_APP_DIR", DEFAULT_APP_DIR)).expanduser()


def install_dir(product: str) -> Path:
    if product == "ide":
        return ide_dir()
    if product == "app":
        return app_dir()
    raise ValueError(f"unknown product {product!r}")


def _asar_index(asar: Path) -> dict:
    """Read the JSON index out of an asar archive."""
    with open(asar, "rb") as handle:
        head = handle.read(16)
        if len(head) < 16:
            raise ValueError(f"{asar}: truncated asar header")
        _pickle_size, _header_size, _header_pickle, json_len = struct.unpack("<4I", head)
        index = json.loads(handle.read(json_len))
    index["_base"] = 16 + json_len
    return index


def asar_member(asar: Path, member: str) -> bytes:
    """Return the bytes of one file inside an asar archive."""
    with open(asar, "rb") as handle:
        head = handle.read(16)
        if len(head) < 16:
            raise ValueError(f"{asar}: truncated asar header")
        _pickle_size, _header_size, _header_pickle, json_len = struct.unpack("<4I", head)
        index = json.loads(handle.read(json_len))
        node: dict | None = index
        for part in member.strip("/").split("/"):
            if not isinstance(node, dict) or "files" not in node:
                raise KeyError(member)
            node = node["files"].get(part)
        if not isinstance(node, dict) or "offset" not in node:
            raise KeyError(member)
        base = 16 + json_len
        handle.seek(base + int(node["offset"]))
        return handle.read(int(node["size"]))


def read_ide(directory: Path | None = None) -> Installed:
    root = Path(directory) if directory else ide_dir()
    manifest = root / "resources" / "app" / "product.json"
    if not manifest.is_file():
        raise InstallMissing(f"no product.json at {manifest}")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    return Installed(
        product="ide",
        path=root,
        version=str(data.get("version", "")),
        ide_version=data.get("ideVersion"),
        commit=data.get("commit"),
    )


def read_app(directory: Path | None = None) -> Installed:
    root = Path(directory) if directory else app_dir()
    asar = root / "resources" / "app.asar"
    if not asar.is_file():
        raise InstallMissing(f"no app.asar at {asar}")
    package = json.loads(asar_member(asar, "package.json").decode("utf-8"))
    return Installed(
        product="app",
        path=root,
        version=str(package.get("version", "")),
        ide_version=package.get("productName"),
    )


READERS = {"ide": read_ide, "app": read_app}


def read_installed(product: str, directory: Path | None = None) -> Installed:
    try:
        reader = READERS[product]
    except KeyError:
        raise ValueError(f"unknown product {product!r}") from None
    return reader(directory)


def executable_name(product: str) -> str:
    """The binary that must exist in a freshly extracted tree."""
    return "antigravity-ide" if product == "ide" else "antigravity"


def archive_member_hint(product: str) -> str:
    """Filename suffix of the vendor tarball, used to sanity-check downloads."""
    return "Antigravity IDE.tar.gz" if product == "ide" else "Antigravity.tar.gz"
