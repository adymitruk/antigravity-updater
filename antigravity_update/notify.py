"""Desktop popups. One place that knows notify-send (and its kdialog fallback)."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

APP_NAME = "Antigravity Updater"


@dataclass(frozen=True)
class NotifyResult:
    ok: bool
    detail: str
    argv: tuple[str, ...] = ()


def notify_argv(
    title: str,
    body: str,
    *,
    urgency: str = "normal",
    timeout_ms: int = 15000,
    icon: str | None = None,
    app_name: str = APP_NAME,
) -> list[str]:
    argv = ["notify-send", "--app-name", app_name, "--urgency", urgency, "--expire-time", str(int(timeout_ms))]
    if icon:
        argv += ["--icon", icon]
    return argv + [title, body]


def kdialog_argv(title: str, body: str, *, timeout_ms: int = 15000) -> list[str]:
    return ["kdialog", "--title", title, "--passivepopup", body, str(max(1, int(timeout_ms) // 1000))]


def send(
    title: str,
    body: str,
    *,
    urgency: str = "normal",
    timeout_ms: int = 15000,
    icon: str | None = None,
    runner=subprocess.run,
    which=shutil.which,
) -> NotifyResult:
    """Send one popup. Returns ok=False with a reason instead of raising."""
    if which("notify-send"):
        argv = notify_argv(title, body, urgency=urgency, timeout_ms=timeout_ms, icon=icon)
    elif which("kdialog"):
        argv = kdialog_argv(title, body, timeout_ms=timeout_ms)
    else:
        return NotifyResult(False, "neither notify-send nor kdialog is installed")
    try:
        proc = runner(argv, capture_output=True, text=True, timeout=max(10, timeout_ms / 1000 + 10))
    except OSError as error:
        return NotifyResult(False, f"could not run {argv[0]}: {error}", tuple(argv))
    except subprocess.SubprocessError as error:
        return NotifyResult(False, f"{argv[0]} failed: {error}", tuple(argv))
    output = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    return NotifyResult(proc.returncode == 0, output or f"{argv[0]} exited {proc.returncode}", tuple(argv))
