# antigravity-updater

Check and update the two Google Antigravity products that ship as Linux
tarballs, installed under `~/Tools`:

| product | install root | how updates work upstream |
| --- | --- | --- |
| Antigravity IDE | `~/Tools/Antigravity IDE` | checks a real feed (30 s after start, then hourly) and shows an "Update Available" notice; the tarball user still downloads it by hand |
| Antigravity app | `~/Tools/Antigravity-x64` | no Linux feed at all (`electron-updater` is AppImage-only here), silent |

So this tool does the two things the vendor leaves undone: it asks the same
sources for the newest build, and it can download, checksum-verify, extract and
swap that build into place.

## Install

```
git clone git@github.com:adymitruk/antigravity-updater.git ~/repos/oss/antigravity-updater
for name in check update notify-test selftest; do
  ln -sfn ~/repos/oss/antigravity-updater/bin/antigravity-$name ~/.local/bin/antigravity-$name
done
```

Requirements: Linux, Python 3.12+ (standard library only, nothing to pip
install). Popups need `notify-send` from libnotify; `kdialog` is used as a
fallback. Install roots default to `~/Tools/Antigravity IDE` and
`~/Tools/Antigravity-x64` and can be overridden with `ANTIGRAVITY_IDE_DIR` and
`ANTIGRAVITY_APP_DIR`.

## Commands

```
antigravity-check                  # table: installed vs latest vs state
antigravity-check --json           # same, machine readable
antigravity-check --notify         # popup, only when something is behind
antigravity-update --dry-run       # show what an update would do
antigravity-update --yes           # actually do it (no prompt)
antigravity-notify-test            # one test popup, to prove the plumbing
antigravity-selftest               # the unit test suite
```

Exit codes for `check`: `0` everything current, `1` update available,
`2` could not determine or not installed.

`update` keeps the previous tree as `<install>.previous` and never touches
`~/.local/bin` symlinks. It refuses to run while the product is running unless
`--force` is given.

## Modules (each independently testable)

| module | responsibility | test |
| --- | --- | --- |
| `antigravity_update/versions.py` | pure version/commit comparison | `tests/test_versions.py` |
| `antigravity_update/paths.py` | find installs, read versions (`product.json`, `app.asar`) | `tests/test_paths.py` |
| `antigravity_update/sources.py` | feed URLs, HTTP, pure payload parsers | `tests/test_sources.py` |
| `antigravity_update/update.py` | plan, download, sha256, extract, atomic swap, running-PID check | `tests/test_update.py` |
| `antigravity_update/notify.py` | notify-send / kdialog argv + delivery | `tests/test_notify.py` |
| `antigravity_update/cli.py` | argparse wiring, table, exit codes | `tests/test_cli.py` |

No module reads a global path or opens a socket without an injectable seam:

- `sources.fetch_ide_latest(commit, get=...)` — `get` defaults to `http_get`
- `update.download(url, dest, stream=...)` — `stream` defaults to `http_stream`
- `update.running_pids(install, proc_root=...)` — `proc_root` defaults to `/proc`
- `notify.send(title, body, runner=..., which=...)`
- `paths.read_installed(product, directory)` / env overrides
  `ANTIGRAVITY_IDE_DIR`, `ANTIGRAVITY_APP_DIR`

Run everything: `antigravity-selftest` (85 tests, no network, no GUI).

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
Installed copies live in `~/.config/systemd/user/`:

```
systemctl --user list-timers antigravity-check.timer
systemctl --user disable --now antigravity-check.timer   # to turn it off
```

The unit runs `antigravity-check --notify`, so a popup appears only when a
product is behind — never on a quiet day.

## Install / update of this tool itself

Nothing to install beyond the clone and the symlinks above: it is a plain
package with `bin/` wrappers. Updating a product replaces the product tree only;
this tool never rewrites itself.

## Disclaimer

Unofficial. Not affiliated with, endorsed by, or supported by Google. It talks
to the same public endpoints the Antigravity IDE uses for its own update check
and to the public download page; it does not mirror, modify, or redistribute
vendor binaries. Antigravity is a trademark of Google LLC.

If it breaks after a vendor change, the parsers in `sources.py` are the place to
look — they are the only code that assumes anything about the payloads.

## License

MIT, see [LICENSE](LICENSE).
