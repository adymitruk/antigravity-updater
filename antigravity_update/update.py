"""Decide whether an update is needed, then download, verify and swap it in.

Every side effect takes an injectable dependency (stream, proc_root), so the
whole module is testable with a fake 10-byte tarball and a temp directory.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import paths, versions
from .sources import Latest, USER_AGENT

UP_TO_DATE = "up to date"
UPDATE_AVAILABLE = "update available"
NOT_INSTALLED = "not installed"
UNKNOWN = "unknown"


class UpdateError(Exception):
    """A download or install step refused to continue."""


class ChecksumError(UpdateError):
    pass


class UnsafeArchive(UpdateError):
    pass


class ProductRunning(UpdateError):
    pass


@dataclass
class Plan:
    product: str
    installed: paths.Installed | None
    latest: Latest | None
    state: str
    detail: str = ""

    @property
    def needs_update(self) -> bool:
        return self.state == UPDATE_AVAILABLE


def decide(product: str, installed: paths.Installed | None, latest: Latest | None) -> Plan:
    """Pure decision. ``latest is None`` means the source reported 'current'."""
    if installed is None:
        return Plan(product, None, latest, NOT_INSTALLED, "install directory or manifest missing")
    if latest is None:
        return Plan(product, installed, None, UP_TO_DATE, "source reports current build")

    if product == "ide":
        if versions.same_commit(latest.commit, installed.commit):
            return Plan(product, installed, latest, UP_TO_DATE, "same commit")
        newer = versions.is_newer(latest.version, installed.version)
        if newer:
            return Plan(product, installed, latest, UPDATE_AVAILABLE, "newer build")
        if newer is False:
            return Plan(product, installed, latest, UP_TO_DATE, "installed is as new or newer")
        return Plan(product, installed, latest, UNKNOWN, "could not compare versions")

    newer = versions.is_newer(latest.version, installed.version)
    if newer:
        return Plan(product, installed, latest, UPDATE_AVAILABLE, "newer version")
    if newer is False:
        return Plan(product, installed, latest, UP_TO_DATE, "installed is as new or newer")
    return Plan(product, installed, latest, UNKNOWN, "could not compare versions")


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "antigravity-updater"


def http_stream(url: str, *, timeout: float = 300.0):
    """Context manager yielding a readable body for ``url``."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(request, timeout=timeout)


def download(url: str, destination: Path, *, sha256: str | None = None, stream=http_stream, chunk: int = 1 << 20) -> Path:
    """Stream a URL to disk, verify the sha256 when one is known, then commit."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    part = destination.with_name(destination.name + ".part")
    digest = hashlib.sha256()
    with stream(url) as response, open(part, "wb") as out:
        while True:
            block = response.read(chunk)
            if not block:
                break
            out.write(block)
            digest.update(block)
    if sha256 and digest.hexdigest().lower() != sha256.strip().lower():
        part.unlink(missing_ok=True)
        raise ChecksumError(f"sha256 mismatch for {url}: got {digest.hexdigest()}, expected {sha256}")
    part.replace(destination)
    return destination


def extract_tarball(archive: Path, destination: Path, *, expected_executable: str) -> Path:
    """Extract into ``destination`` and return the single top-level directory."""
    destination = Path(destination)
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    with tarfile.open(archive, "r:*") as tar:
        members = tar.getmembers()
        if not members:
            raise UnsafeArchive(f"{archive} is empty")
        for member in members:
            parts = Path(member.name).parts
            if member.name.startswith("/") or ".." in parts:
                raise UnsafeArchive(f"refusing path in archive: {member.name}")
        tar.extractall(destination, filter="data")
    tops = {Path(member.name).parts[0] for member in members if Path(member.name).parts}
    if len(tops) != 1:
        raise UnsafeArchive(f"expected one top-level directory, found {sorted(tops)}")
    root = destination / tops.pop()
    if not (root / expected_executable).is_file():
        raise UpdateError(f"archive has no {expected_executable} in {root}")
    return root


def swap_install(new_tree: Path, install: Path, *, backup_suffix: str = ".previous") -> Path | None:
    """Replace ``install`` with ``new_tree``, keeping the old tree as a backup."""
    install = Path(install)
    backup = install.with_name(install.name + backup_suffix)
    if backup.exists():
        shutil.rmtree(backup)
    moved_backup = False
    if install.exists():
        install.rename(backup)
        moved_backup = True
    try:
        shutil.move(str(new_tree), str(install))
    except Exception:
        if moved_backup and not install.exists():
            backup.rename(install)
        raise
    return backup if moved_backup else None


def running_pids(install: Path, *, proc_root: str | os.PathLike = "/proc") -> list[int]:
    """PIDs whose executable lives under ``install`` (the app must be closed)."""
    root = Path(proc_root)
    prefix = str(Path(install)) + os.sep
    found: list[int] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            target = str(Path(os.readlink(entry / "exe")))
        except OSError:
            continue
        if target.startswith(prefix):
            found.append(int(entry.name))
    return sorted(found)


@dataclass
class Result:
    product: str
    version: str
    install: Path
    backup: Path | None = None
    archive: Path | None = None
    dry_run: bool = False
    notes: list[str] = field(default_factory=list)


def apply_update(
    plan: Plan,
    *,
    install: Path | None = None,
    cache: Path | None = None,
    force: bool = False,
    dry_run: bool = False,
    stream=http_stream,
    proc_root: str | os.PathLike = "/proc",
) -> Result:
    """Download, verify, extract and swap in the plan's target version."""
    if plan.latest is None:
        raise UpdateError("no target version to install")
    install = Path(install) if install else (plan.installed.path if plan.installed else paths.install_dir(plan.product))
    cache = Path(cache) if cache else cache_dir()
    result = Result(plan.product, plan.latest.version, install, dry_run=dry_run)

    pids = running_pids(install, proc_root=proc_root)
    if dry_run:
        result.notes.append(f"would download {plan.latest.url}")
        result.notes.append(f"would swap {install} and keep a {install.name}.previous backup")
        if pids:
            result.notes.append(f"currently running (pid {', '.join(map(str, pids))}) -- close it first")
        return result
    if pids and not force:
        raise ProductRunning(f"{install.name} is running (pid {', '.join(map(str, pids))}); close it or pass --force")

    name = urllib.parse.unquote(plan.latest.url.rsplit("/", 1)[-1]) or f"{plan.product}.tar.gz"
    archive = download(plan.latest.url, cache / name, sha256=plan.latest.sha256, stream=stream)
    staging = cache / f"extract-{plan.product}"
    tree = extract_tarball(archive, staging, expected_executable=paths.executable_name(plan.product))
    result.backup = swap_install(tree, install)
    result.archive = archive
    shutil.rmtree(staging, ignore_errors=True)  # emptied by the swap
    return result
