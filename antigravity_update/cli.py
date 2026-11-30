"""Command line wiring: check / update / notify-test.

Nothing here makes decisions; it composes the other modules so each of them
stays independently testable.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, notify, paths, sources, update, versions

PRODUCTS = ("ide", "app")
LABELS = {"ide": "Antigravity IDE", "app": "Antigravity"}

EXIT_OK = 0
EXIT_UPDATE = 1
EXIT_PROBLEM = 2


def product_arg(value: str) -> str:
    """argparse type for the product positional (nicer than `choices`)."""
    if value not in PRODUCTS:
        raise argparse.ArgumentTypeError(f"unknown product {value!r} (choose from {', '.join(PRODUCTS)})")
    return value


def selected(args: argparse.Namespace) -> tuple[str, ...]:
    return tuple(args.products or PRODUCTS)


def _label(product: str) -> str:
    return LABELS.get(product, product)


def _short_build(build: str | None) -> str:
    return build.rsplit("-", 1)[0] if build else ""


def _installed_text(installed: paths.Installed | None) -> str:
    if installed is None:
        return "-"
    text = installed.version
    extras = []
    if installed.product == "ide" and installed.ide_version:
        extras.append(installed.ide_version)
    if installed.commit:
        extras.append(installed.commit[:7])
    return f"{text} ({', '.join(extras)})" if extras else text


def _latest_text(latest: sources.Latest | None) -> str:
    if latest is None:
        return "-"
    build = _short_build(latest.build)
    if build and build != latest.version:
        return f"{latest.version} ({build})"
    return latest.version


def collect(product_list: tuple[str, ...], *, get=sources.http_get) -> list[update.Plan]:
    """Read local state and ask each product's source what is current."""
    page: dict[str, sources.Latest] | None = None
    plans: list[update.Plan] = []

    for product in product_list:
        installed: paths.Installed | None
        try:
            installed = paths.read_installed(product)
        except (paths.InstallMissing, OSError, ValueError) as error:
            installed = None
            missing_detail = str(error)
        else:
            missing_detail = ""

        try:
            latest: sources.Latest | None
            if product == "ide" and installed is not None and not installed.commit:
                plans.append(update.Plan(product, installed, None, update.UNKNOWN, "no commit in product.json; cannot query the IDE feed"))
                continue
            if product == "ide" and installed is not None:
                # The feed speaks in commits; the download page only advertises
                # the marketing version, which is not comparable to the bundled
                # VS Code version, so it is never used to decide the IDE.
                latest = sources.fetch_ide_latest(installed.commit, get=get)
            else:
                if page is None:
                    page = sources.fetch_download_page(get=get)
                latest = page.get(product)
        except (sources.SourceError, OSError, ValueError) as error:
            plans.append(update.Plan(product, installed, None, update.UNKNOWN, f"could not query source: {error}"))
            continue

        if installed is None:
            plans.append(update.Plan(product, None, latest, update.NOT_INSTALLED, missing_detail))
            continue
        plans.append(update.decide(product, installed, latest))
    return plans


def _print_table(plans: list[update.Plan]) -> None:
    rows = [("PRODUCT", "INSTALLED", "LATEST", "STATE")]
    for plan in plans:
        latest = _latest_text(plan.latest)
        if plan.latest is None and plan.installed is not None:
            latest = f"{plan.installed.version} (current)"
        rows.append((_label(plan.product), _installed_text(plan.installed), latest, plan.state))
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    for index, row in enumerate(rows):
        line = "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()
        print(line)
        if index == 0:
            print("  ".join("-" * width for width in widths).rstrip())


def _exit_code(plans: list[update.Plan]) -> int:
    states = {plan.state for plan in plans}
    if update.UPDATE_AVAILABLE in states:
        return EXIT_UPDATE
    if states & {update.UNKNOWN, update.NOT_INSTALLED}:
        return EXIT_PROBLEM
    return EXIT_OK


def _notification(plans: list[update.Plan]) -> tuple[str, str]:
    lines = []
    for plan in plans:
        if plan.state == update.UPDATE_AVAILABLE and plan.installed is not None and plan.latest is not None:
            lines.append(f"{_label(plan.product)}: {plan.installed.version} -> {plan.latest.version}")
        elif plan.state == update.NOT_INSTALLED:
            lines.append(f"{_label(plan.product)}: not installed")
    title = "Antigravity update available" if any(plan.needs_update for plan in plans) else "Antigravity check needs attention"
    return title, "\n".join(lines) or "nothing to report"


def cmd_check(args: argparse.Namespace) -> int:
    plans = collect(selected(args))
    if args.json:
        print(json.dumps([plan.__dict__ | {"installed": _installed_text(plan.installed), "latest": _latest_text(plan.latest)} for plan in plans], default=str, indent=2))
    else:
        _print_table(plans)
    if args.notify and any(plan.state != update.UP_TO_DATE for plan in plans):
        title, body = _notification(plans)
        result = notify.send(title, body, timeout_ms=args.notify_timeout, icon="antigravity")
        print(f"notification: {'sent' if result.ok else 'FAILED'} {result.detail}".rstrip())
    return _exit_code(plans)


def _confirm(question: str, *, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    try:
        return input(f"{question} [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def cmd_update(args: argparse.Namespace) -> int:
    plans = [plan for plan in collect(selected(args)) if plan.needs_update]
    if not plans:
        print("Everything is up to date.")
        return EXIT_OK
    code = EXIT_OK
    for plan in plans:
        install = plan.installed.path if plan.installed else paths.install_dir(plan.product)
        print(f"{_label(plan.product)}: {plan.installed.version} -> {plan.latest.version} in {install}")
        if not args.dry_run and not _confirm(f"Replace {install} (a copy is kept as {install.name}.previous)?", assume_yes=args.yes):
            print("  skipped")
            code = EXIT_UPDATE
            continue
        try:
            result = update.apply_update(plan, install=install, force=args.force, dry_run=args.dry_run)
        except update.ProductRunning as error:
            print(f"  not updated: {error}")
            code = EXIT_UPDATE
            continue
        except update.UpdateError as error:
            print(f"  FAILED: {error}")
            code = EXIT_PROBLEM
            continue
        for note in result.notes:
            print(f"  {note}")
        if result.archive:
            print(f"  downloaded {result.archive}")
        if result.backup:
            print(f"  previous tree kept at {result.backup}")
        print(f"  installed {plan.latest.version}")
    return code


def cmd_notify_test(args: argparse.Namespace) -> int:
    body = args.message or "Test notification. If you can see this, Antigravity update alerts will work."
    result = notify.send(args.title, body, timeout_ms=args.timeout_ms, urgency=args.urgency, icon="antigravity")
    print(f"{'sent' if result.ok else 'FAILED'}: {result.detail}")
    if result.argv:
        print("argv: " + " ".join(result.argv))
    return EXIT_OK if result.ok else EXIT_PROBLEM


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Check and update Google Antigravity tarball installs on Linux.",
        epilog="exit codes: 0 current, 1 update available, 2 could not determine / not installed",
    )
    parser.add_argument("--version", action="version", version=f"antigravity-updater {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="compare installed builds with the vendor sources")
    check.add_argument("products", nargs="*", type=product_arg, default=None, metavar="product",
                       help="default: both products")
    check.add_argument("--json", action="store_true", help="machine readable output")
    check.add_argument("--notify", action="store_true", help="pop up a desktop notification when anything is behind")
    check.add_argument("--notify-timeout", type=int, default=15000, help="popup lifetime in ms")
    check.set_defaults(func=cmd_check)

    upd = sub.add_parser("update", help="download, verify and swap in newer builds")
    upd.add_argument("products", nargs="*", type=product_arg, default=None, metavar="product",
                     help="default: both products")
    upd.add_argument("--dry-run", action="store_true", help="show what would happen")
    upd.add_argument("--yes", action="store_true", help="do not ask for confirmation (cron friendly)")
    upd.add_argument("--force", action="store_true", help="replace even if the product is running")
    upd.set_defaults(func=cmd_update)

    test = sub.add_parser("notify-test", help="send one test popup")
    test.add_argument("message", nargs="?", default="")
    test.add_argument("--title", default="Antigravity Updater")
    test.add_argument("--urgency", default="normal", choices=("low", "normal", "critical"))
    test.add_argument("--timeout-ms", type=int, default=20000)
    test.set_defaults(func=cmd_notify_test)

    # The bin/ wrappers prepend the subcommand, so `antigravity-check --version`
    # arrives as `check --version`; every subparser needs the flag too.
    for subparser in (check, upd, test):
        subparser.add_argument("--version", action="version", version=f"antigravity-updater {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
