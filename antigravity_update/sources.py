"""Where the newest versions live, and pure parsers for what they return.

Two sources, because the two products behave differently on Linux:

  IDE  -- the update service the IDE itself calls. Machine-readable JSON with a
          tarball URL and a sha256. HTTP 204 means "you are current".
  app  -- no feed exists for Linux (electron-updater only knows AppImage), so
          the version has to come from the download page HTML.

Parsers are separate functions on plain text so unit tests never touch the
network; the ``fetch_*`` helpers are thin and inject the HTTP getter.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass

IDE_FEED_BASE = "https://antigravity-ide-auto-updater-974169037036.us-central1.run.app/api/update"
DOWNLOAD_PAGE = "https://antigravity.google/download"
USER_AGENT = "antigravity-updater/0.1 (Linux; tarball install)"

_APP_URL = re.compile(
    r"https://storage\.googleapis\.com/antigravity-public/antigravity-hub/"
    r"(?P<version>\d[\d.]*)-(?P<build>\d+)/linux-x64/Antigravity\.tar\.gz"
)
_IDE_URL = re.compile(
    r"https://edgedl\.me\.gvt1\.com/edgedl/release2/[^\"'\s]*/stable/"
    r"(?P<version>\d[\d.]*)-(?P<build>\d+)/linux-x64/Antigravity%20IDE\.tar\.gz"
)
_STABLE_BUILD = re.compile(r"/stable/(?P<build>\d[\d.]*-\d+)/")


class SourceError(Exception):
    """A source answered, but not with something we understand."""


@dataclass(frozen=True)
class Latest:
    product: str
    version: str
    url: str
    build: str | None = None      # "<marketing version>-<build id>" when known
    commit: str | None = None     # IDE only
    sha256: str | None = None     # IDE only
    display_name: str | None = None


def http_get(url: str, *, timeout: float = 30.0) -> tuple[int, str]:
    """GET a URL. Returns (status, body); 204 yields '' as the body."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            body = response.read()
    except urllib.error.HTTPError as error:  # 4xx/5xx still carry a status
        return error.code, error.read().decode("utf-8", "replace")
    return status, body.decode("utf-8", "replace")


def ide_feed_url(
    commit: str,
    *,
    host: str | None = None,
    base: str = IDE_FEED_BASE,
    platform: str = "linux-x64",
    quality: str = "stable",
) -> str:
    """Rebuild the exact URL the IDE's update service asks for.

    The trailing segment is sha256(hostname); it is a cache-buster the vendor
    uses, not a secret, so any stable hostname works.
    """
    name = host or socket.gethostname() or "no_hostname"
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return f"{base}/{platform}/{quality}/{commit}/{digest}"


def parse_ide_feed(status: int, body: str) -> Latest | None:
    """204 -> None (current). 200 -> Latest. Anything else -> SourceError."""
    if status == 204 or not body.strip():
        return None
    if status != 200:
        raise SourceError(f"IDE update feed returned HTTP {status}")
    try:
        data = json.loads(body)
    except json.JSONDecodeError as error:
        raise SourceError(f"IDE update feed is not JSON: {error}") from None
    url = data.get("url")
    if not url:
        raise SourceError("IDE update feed has no url")
    match = _STABLE_BUILD.search(url)
    return Latest(
        product="ide",
        version=str(data.get("productVersion") or data.get("name") or ""),
        url=url,
        build=match.group("build") if match else None,
        commit=data.get("version"),
        sha256=data.get("sha256hash"),
        display_name=data.get("displayName"),
    )


def parse_download_page(html: str) -> dict[str, Latest]:
    """Pull the Linux x64 tarballs out of https://antigravity.google/download."""
    found: dict[str, Latest] = {}
    if match := _APP_URL.search(html):
        found["app"] = Latest(
            product="app",
            version=match.group("version"),
            build=f"{match.group('version')}-{match.group('build')}",
            url=match.group(0),
        )
    if match := _IDE_URL.search(html):
        found["ide"] = Latest(
            product="ide",
            version=match.group("version"),
            build=f"{match.group('version')}-{match.group('build')}",
            url=match.group(0),
        )
    if not found:
        raise SourceError("no Linux x64 tarball links on the download page")
    return found


def fetch_ide_latest(installed_commit: str, *, get=http_get, host: str | None = None) -> Latest | None:
    status, body = get(ide_feed_url(installed_commit, host=host))
    return parse_ide_feed(status, body)


def fetch_download_page(*, get=http_get) -> dict[str, Latest]:
    status, body = get(DOWNLOAD_PAGE)
    if status != 200:
        raise SourceError(f"download page returned HTTP {status}")
    return parse_download_page(body)
