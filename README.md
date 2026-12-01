# antigravity-updater

Lightweight pure-Bash utility to check and update the two Google Antigravity
products that ship as Linux x64 tarballs:

| product | default install root | how updates work upstream |
| --- | --- | --- |
| Antigravity IDE | `~/Tools/Antigravity IDE` | checks a real feed (30 s after start, then hourly) and shows an "Update Available" notice; the tarball user still downloads it by hand |
| Antigravity app | `~/Tools/Antigravity-x64` | no Linux feed at all (`electron-updater` is AppImage-only here), silent |

So this tool does the two things the vendor leaves undone: it asks the same
sources for the newest build, and it can download, checksum-verify, extract and
swap that build into place.

## Install

```sh
git clone https://github.com/adymitruk/antigravity-updater.git
cd antigravity-updater
mkdir -p ~/.local/bin
for name in check update notify-test selftest; do
  ln -sfn "$PWD/bin/antigravity-$name" "$HOME/.local/bin/antigravity-$name"
done
```

### Requirements

Linux x64, Bash, `curl`, `jq`, `tar`, and standard GNU coreutils (no Python or
Perl). Desktop popups use `notify-send` (`libnotify`) with `kdialog` as a
fallback.

If any required tool is missing, the command prints (and, when a notifier is
available, pops up) copy-pasteable install commands for:

- **Debian/Ubuntu:** `sudo apt install curl jq libnotify-bin`
- **Arch:** `sudo pacman -S curl jq libnotify`
- **Omarchy:** `omarchy pkg add curl jq libnotify`

Make sure `~/.local/bin` is on your `PATH`. Install roots default to
`~/Tools/Antigravity IDE` and `~/Tools/Antigravity-x64` and can be overridden
with `ANTIGRAVITY_IDE_DIR` and `ANTIGRAVITY_APP_DIR`.

## Commands

```sh
antigravity-check                  # table: installed vs latest vs state
antigravity-check --json           # same, machine readable
antigravity-check --notify         # popup, only when something is behind
antigravity-update --dry-run       # show what an update would do
antigravity-update --yes           # actually do it (no prompt)
antigravity-notify-test            # one test popup, to prove the plumbing
antigravity-selftest               # pure-Bash unit test suite
```

Exit codes for `check`: `0` everything current, `1` update available,
`2` could not determine or not installed.

`update` keeps the previous tree as `<install>.previous` and never touches
`~/.local/bin` symlinks. It refuses to run while the product is running unless
`--force` is given.

## Structure

- `lib/antigravity-update.sh` — single lightweight, sourceable Bash library
  (version comparison, `product.json` & binary `app.asar` reading via `od`/`jq`,
  feed/page parsing, download + SHA-256 verification, safe tarball extract,
  `/proc` running-PID check, atomic swap, desktop popups, and CLI wiring).
- `bin/antigravity-{check,update,notify-test,selftest}` — POSIX wrappers that
  resolve symlinks and invoke the library or test suite.
- `tests/selftest.sh` — pure-Bash unit test suite (no network, no GUI, no Python).

## Where the versions come from

- IDE: `https://antigravity-ide-auto-updater-<id>.run.app/api/update/linux-x64/stable/<commit>/<sha256(hostname)>`
  — the exact URL the IDE itself calls. `204` means current; `200` carries
  `productVersion`, the `.tar.gz` URL and `sha256hash`.
- app: the Linux x64 tarball link embedded in `https://antigravity.google/download`
  (the page advertises the marketing version; the URL carries it too).

The download page's IDE version is deliberately never used for the IDE: it is a
marketing number (e.g. `2.8.0`) while `product.json` reports the bundled VS Code
version (e.g. `1.107.0`), so the two are not comparable. Commit comparison is.

## Daily check

`systemd/` holds a user service + timer (daily, randomized delay, persistent).
Install and enable it from the repository root:

```sh
mkdir -p ~/.config/systemd/user
cp systemd/antigravity-check.service systemd/antigravity-check.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now antigravity-check.timer
```

Check or disable it later:

```sh
systemctl --user list-timers antigravity-check.timer
systemctl --user disable --now antigravity-check.timer   # to turn it off
```

The unit runs `antigravity-check --notify`, so a popup appears only when a
product is behind (or missing) — never on a quiet day. If you only install one
of the two products, or use custom `ANTIGRAVITY_IDE_DIR` / `ANTIGRAVITY_APP_DIR`
paths, customize the service with `systemctl --user edit antigravity-check.service`
(e.g. pass `ide` or `app` to `ExecStart`, or add `Environment=...` lines, since
`systemd --user` does not source `.bashrc`/`.zshrc`).

## Disclaimer

Unofficial. Not affiliated with, endorsed by, or supported by Google. It talks
to the same public endpoints the Antigravity IDE uses for its own update check
and to the public download page; it does not mirror, modify, or redistribute
vendor binaries. Antigravity is a trademark of Google LLC.

If it breaks after a vendor change, `agy_parse_ide_feed` and
`agy_parse_download_page` in `lib/antigravity-update.sh` are the place to look.

## License

MIT, see [LICENSE](LICENSE).
