"""Pure version comparison. No IO, no globals, trivially testable."""

from __future__ import annotations

import re

_NUMBERS = re.compile(r"^[vV]?(\d+(?:\.\d+)*)")


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """'2.36.0' -> (2, 36, 0); anything unparsable -> None.

    Drops pre-release/build tails ('2.9.0-beta.1' -> (2, 9, 0)) because the
    vendor only ever publishes stable builds to the channels we query.
    """
    if not text:
        return None
    match = _NUMBERS.match(str(text).strip())
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def compare(left: str | None, right: str | None) -> int | None:
    """Return -1, 0, 1, or None when either side is unparsable."""
    a, b = parse_version(left), parse_version(right)
    if a is None or b is None:
        return None
    width = max(len(a), len(b))
    a += (0,) * (width - len(a))
    b += (0,) * (width - len(b))
    return (a > b) - (a < b)


def is_newer(latest: str | None, installed: str | None) -> bool | None:
    """True when `latest` is strictly newer than `installed`; None if unknown."""
    result = compare(latest, installed)
    return None if result is None else result > 0


def same_commit(left: str | None, right: str | None) -> bool:
    """Git hashes compared as the vendor feed does: any non-empty difference."""
    if not left or not right:
        return False
    return left.strip().lower().startswith(right.strip().lower()) or right.strip().lower().startswith(left.strip().lower())
