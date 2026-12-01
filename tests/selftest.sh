#!/usr/bin/env bash
# Pure-Bash unit test suite for antigravity-updater (no network, no GUI, no Python).

set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FIXTURES="$ROOT/tests/fixtures"

# shellcheck source=../lib/antigravity-update.sh
source "$ROOT/lib/antigravity-update.sh"

PASS=0
FAIL=0
VERBOSE=0
if [[ "${1:-}" == "-v" ]]; then VERBOSE=1; fi

# ---------------------------------------------------------------------------
# Minimal assertion & fixture helpers
# ---------------------------------------------------------------------------

fail() {
  printf '  FAIL: %s\n' "$*" >&2
  return 1
}

assert_eq() {
  local actual="$1" expected="$2"
  local msg="${3:-expected '$expected', got '$actual'}"
  [[ "$actual" == "$expected" ]] || fail "$msg"
}

assert_contains() {
  local haystack="$1" needle="$2"
  local msg="${3:-expected output to contain '$needle'}"
  [[ "$haystack" == *"$needle"* ]] || fail "$msg (got: $haystack)"
}

assert_not_contains() {
  local haystack="$1" needle="$2"
  local msg="${3:-did not expect output to contain '$needle'}"
  [[ "$haystack" != *"$needle"* ]] || fail "$msg (got: $haystack)"
}

run_test() {
  local name="$1"
  if ( "$name" ); then
    PASS=$((PASS + 1))
    if (( VERBOSE )); then printf '%s ... ok\n' "$name"; fi
  else
    FAIL=$((FAIL + 1))
    printf '%s ... FAIL\n' "$name" >&2
  fi
}

write_u32_le() {
  local n="$1"
  printf "\\x$(printf '%02x' $((n & 255)))\\x$(printf '%02x' $(((n >> 8) & 255)))\\x$(printf '%02x' $(((n >> 16) & 255)))\\x$(printf '%02x' $(((n >> 24) & 255)))"
}

# Build a valid Electron .asar containing package.json (and optional nested dist/main.js).
make_asar() {
  local dest="$1" pkg_json="$2" nested="${3:-}"
  mkdir -p "$(dirname "$dest")"
  local pkg_len=${#pkg_json}
  local header body
  if [[ -n "$nested" ]]; then
    local nested_len=${#nested}
    header=$(printf '{"files":{"package.json":{"size":%d,"offset":"0"},"dist":{"files":{"main.js":{"size":%d,"offset":"%d"}}}}}' "$pkg_len" "$nested_len" "$pkg_len")
    body="${pkg_json}${nested}"
  else
    header=$(printf '{"files":{"package.json":{"size":%d,"offset":"0"}}}' "$pkg_len")
    body="$pkg_json"
  fi
  local hlen=${#header}
  {
    write_u32_le 4
    write_u32_le "$hlen"
    write_u32_le $((hlen + 4))
    write_u32_le "$hlen"
    printf '%s' "$header"
    printf '%s' "$body"
  } > "$dest"
}

make_install() {
  local root="$1" product="$2" version="$3" commit="${4:-0000000000000000000000000000000000000000}" ide_ver="${5:-2.9.0}"
  if [[ "$product" == "ide" ]]; then
    mkdir -p "$root/resources/app"
    jq -n --arg v "$version" --arg c "$commit" --arg iv "$ide_ver" \
      '{version: $v, commit: $c, ideVersion: $iv, quality: "stable"}' > "$root/resources/app/product.json"
    printf '#!/bin/sh\necho fake\n' > "$root/antigravity-ide"
    chmod +x "$root/antigravity-ide"
  else
    local pkg
    pkg=$(jq -nc --arg v "$version" '{name: "antigravity", productName: "Antigravity", version: $v}')
    make_asar "$root/resources/app.asar" "$pkg"
    printf '#!/bin/sh\necho fake\n' > "$root/antigravity"
    chmod +x "$root/antigravity"
  fi
}

make_tarball() {
  local archive="$1" top="$2" exe="${3:-antigravity}" marker="${4:-new build}"
  local work
  work=$(mktemp -d)
  mkdir -p "$work/$top"
  printf '#!/bin/sh\nexit 0\n' > "$work/$top/$exe"
  chmod +x "$work/$top/$exe"
  printf '%s' "$marker" > "$work/$top/VERSION"
  tar -czf "$archive" -C "$work" "$top"
  rm -rf "$work"
}

# ---------------------------------------------------------------------------
# 1. Version & commit tests
# ---------------------------------------------------------------------------

test_ver_compare_numeric() {
  assert_eq "$(agy_ver_compare 1.10.0 1.9.0)" "1"
  assert_eq "$(agy_ver_compare 1.2 1.2.0)" "0"
  assert_eq "$(agy_ver_compare v2.36.0-beta.1 2.36.0)" "0"
  assert_eq "$(agy_ver_compare 2.36.0 2.37.0)" "-1"
  assert_eq "$(agy_ver_is_newer 2.37.0 2.36.0)" "yes"
  assert_eq "$(agy_ver_is_newer 2.36.0 2.36.0)" "no"
  assert_eq "$(agy_ver_is_newer '' 2.36.0)" "unknown"
}

test_same_commit() {
  agy_same_commit "AbC1234567" "abc1234" || fail "prefix commit should match"
  ! agy_same_commit "abc" "def" || fail "different commits should not match"
  ! agy_same_commit "" "abc" || fail "empty commit should not match"
}

# ---------------------------------------------------------------------------
# 2. Dependency check & Debian / Arch / Omarchy popup tests
# ---------------------------------------------------------------------------

test_missing_deps_formats_all_distros() {
  local msg
  msg=$(agy_format_missing_deps jq curl notify-send)
  assert_contains "$msg" "Missing required tools: jq, curl, notify-send"
  assert_contains "$msg" "Debian/Ubuntu:"
  assert_contains "$msg" "sudo apt install jq curl libnotify-bin"
  assert_contains "$msg" "Arch:"
  assert_contains "$msg" "sudo pacman -S jq curl libnotify"
  assert_contains "$msg" "Omarchy:"
  assert_contains "$msg" "omarchy pkg add jq curl libnotify"
}

test_check_deps_triggers_popup_with_copyable_commands() {
  local tmp captured
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  fake_have() { [[ "$1" != "jq" && "$1" != "curl" ]]; }
  fake_notify() { printf '%s\n' "$@" > "$tmp/popup.txt"; }

  AGY_HAVE_CMD=fake_have
  AGY_NOTIFY_RUNNER=fake_notify

  local stderr_out=""
  if stderr_out=$(agy_check_deps --notify curl jq 2>&1); then
    fail "expected agy_check_deps to fail when curl and jq are missing"
  fi
  assert_contains "$stderr_out" "sudo apt install curl jq"
  assert_contains "$stderr_out" "sudo pacman -S curl jq"
  assert_contains "$stderr_out" "omarchy pkg add curl jq"

  [[ -f "$tmp/popup.txt" ]] || fail "expected popup to be sent"
  captured=$(cat "$tmp/popup.txt")
  assert_contains "$captured" "Antigravity Updater: missing packages"
  assert_contains "$captured" "sudo apt install curl jq"
  assert_contains "$captured" "sudo pacman -S curl jq"
  assert_contains "$captured" "omarchy pkg add curl jq"
}

# ---------------------------------------------------------------------------
# 3. ASAR & local install discovery tests
# ---------------------------------------------------------------------------

test_asar_read_member() {
  local tmp
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  make_asar "$tmp/app.asar" '{"version":"2.36.0"}' 'console.log(1)'
  # Pad past pipe buffer size (~64KB) to ensure no SIGPIPE under pipefail on large archives.
  dd if=/dev/zero bs=65536 count=4 status=none >> "$tmp/app.asar"
  assert_eq "$(agy_asar_read_member "$tmp/app.asar" "package.json")" '{"version":"2.36.0"}'
  assert_eq "$(agy_asar_read_member "$tmp/app.asar" "dist/main.js")" 'console.log(1)'
  if agy_asar_read_member "$tmp/app.asar" "missing.txt" >/dev/null 2>&1; then
    fail "expected missing member to fail"
  fi
}

test_read_installed_and_env_overrides() {
  local tmp
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  make_install "$tmp/Antigravity IDE" ide "1.107.0" "abc1234" "2.9.0"
  make_install "$tmp/Antigravity-x64" app "2.36.0"

  agy_read_installed ide "$tmp/Antigravity IDE"
  assert_eq "$AGY_INST_VERSION" "1.107.0"
  assert_eq "$AGY_INST_COMMIT" "abc1234"
  assert_eq "$AGY_INST_IDE_VERSION" "2.9.0"

  agy_read_installed app "$tmp/Antigravity-x64"
  assert_eq "$AGY_INST_VERSION" "2.36.0"
  assert_eq "$AGY_INST_IDE_VERSION" "Antigravity"

  ANTIGRAVITY_IDE_DIR="" ANTIGRAVITY_APP_DIR=""
  assert_eq "$(agy_ide_dir)" "$HOME/Tools/Antigravity IDE"
  assert_eq "$(agy_app_dir)" "$HOME/Tools/Antigravity-x64"

  ANTIGRAVITY_APP_DIR="/tmp/custom-app"
  assert_eq "$(agy_app_dir)" "/tmp/custom-app"
}

# ---------------------------------------------------------------------------
# 4. Source parsers tests (using existing fixtures)
# ---------------------------------------------------------------------------

test_parse_ide_feed() {
  local body
  body=$(cat "$FIXTURES/ide_feed_200.json")
  agy_parse_ide_feed 200 "$body"
  assert_eq "$AGY_LATEST_PRESENT" "1"
  assert_eq "$AGY_LATEST_VERSION" "1.108.0"
  assert_eq "$AGY_LATEST_BUILD" "2.10.0-4671306730438656"
  assert_eq "$AGY_LATEST_SHA256" "f0193df2558e35ff98fafe829a5c318a1ae0957942343597eb9f97098e276b23"

  agy_parse_ide_feed 204 ""
  assert_eq "$AGY_LATEST_PRESENT" "0"

  if agy_parse_ide_feed 500 "oops"; then
    fail "expected HTTP 500 to fail"
  fi
}

test_parse_download_page() {
  local html
  html=$(cat "$FIXTURES/download_page.html")
  agy_parse_download_page app "$html"
  assert_eq "$AGY_LATEST_PRESENT" "1"
  assert_eq "$AGY_LATEST_VERSION" "2.36.0"
  assert_contains "$AGY_LATEST_URL" "Antigravity.tar.gz"

  agy_parse_download_page ide "$html"
  assert_eq "$AGY_LATEST_PRESENT" "1"
  assert_contains "$AGY_LATEST_URL" "Antigravity%20IDE.tar.gz"

  if agy_parse_download_page app "<html>nothing here</html>"; then
    fail "expected missing link to fail"
  fi
}

# ---------------------------------------------------------------------------
# 5. Decide, download, extract, swap, running PIDs tests
# ---------------------------------------------------------------------------

test_decide_logic() {
  assert_eq "$(agy_decide ide 1 1.107.0 abc 1 1.107.0 abc)" $'up to date\tsame commit'
  assert_eq "$(agy_decide ide 1 1.107.0 abc 1 1.108.0 def)" $'update available\tnewer version'
  assert_eq "$(agy_decide ide 1 1.107.0 abc 0 '' '')" $'up to date\tsource reports current build'
  assert_eq "$(agy_decide app 1 2.36.0 '' 1 2.37.0 '')" $'update available\tnewer version'
  assert_eq "$(agy_decide app 0 '' '' 1 2.37.0 '')" $'not installed\tinstall directory or manifest missing'
}

test_download_and_sha256() {
  local tmp payload sha
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  payload="some build bytes"
  sha=$(printf '%s' "$payload" | sha256sum | awk '{print $1}')

  fake_dl() { printf '%s' "$payload" > "$2"; }
  AGY_HTTP_DOWNLOAD=fake_dl

  agy_download "https://example.invalid/a.tar.gz" "$tmp/sub/a.tar.gz" "$sha"
  assert_eq "$(cat "$tmp/sub/a.tar.gz")" "$payload"
  [[ ! -e "$tmp/sub/a.tar.gz.part" ]] || fail ".part file should not remain"

  if agy_download "https://example.invalid/a.tar.gz" "$tmp/bad.tar.gz" "0000000000000000000000000000000000000000000000000000000000000000" 2>/dev/null; then
    fail "expected checksum mismatch to fail"
  fi
  [[ ! -e "$tmp/bad.tar.gz" ]] || fail "bad download should not be committed"
}

test_extract_tarball_safety() {
  local tmp root
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  make_tarball "$tmp/ok.tar.gz" "Antigravity-x64" "antigravity" "2.37.0"
  root=$(agy_extract_tarball "$tmp/ok.tar.gz" "$tmp/out" "antigravity")
  assert_eq "$(basename "$root")" "Antigravity-x64"
  [[ -f "$root/antigravity" ]] || fail "expected executable inside extracted dir"

  make_tarball "$tmp/wrong.tar.gz" "Antigravity-x64" "other-bin" "2.37.0"
  if agy_extract_tarball "$tmp/wrong.tar.gz" "$tmp/out2" "antigravity" 2>/dev/null; then
    fail "expected missing executable to be rejected"
  fi
}

test_swap_install_and_nested_fresh() {
  local tmp backup
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  mkdir -p "$tmp/Antigravity-x64" "$tmp/new"
  printf 'old' > "$tmp/Antigravity-x64/VERSION"
  printf 'new' > "$tmp/new/VERSION"

  backup=$(agy_swap_install "$tmp/new" "$tmp/Antigravity-x64")
  assert_eq "$backup" "$tmp/Antigravity-x64.previous"
  assert_eq "$(cat "$tmp/Antigravity-x64/VERSION")" "new"
  assert_eq "$(cat "$backup/VERSION")" "old"

  mkdir -p "$tmp/fresh_new"
  printf 'fresh' > "$tmp/fresh_new/VERSION"
  backup=$(agy_swap_install "$tmp/fresh_new" "$tmp/nested/dir/Antigravity-x64")
  assert_eq "$backup" ""
  assert_eq "$(cat "$tmp/nested/dir/Antigravity-x64/VERSION")" "fresh"
}

test_running_pids_including_symlinks() {
  local tmp real_tools install link_tools proc
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  real_tools="$tmp/real_tools"
  install="$real_tools/Antigravity-x64"
  mkdir -p "$install"
  link_tools="$tmp/Tools"
  ln -s "$real_tools" "$link_tools"

  proc="$tmp/proc"
  mkdir -p "$proc/101" "$proc/202" "$proc/303"
  ln -s "$(readlink -f "$install")/antigravity" "$proc/101/exe"
  ln -s "$(readlink -f "$install")-other/antigravity" "$proc/202/exe"
  ln -s "/usr/bin/bash" "$proc/303/exe"

  assert_eq "$(agy_running_pids "$link_tools/Antigravity-x64" "$proc")" "101"
  assert_eq "$(agy_running_pids "/nonexistent" "/nonexistent/proc")" ""
}

# ---------------------------------------------------------------------------
# 6. Notifications & end-to-end CLI tests
# ---------------------------------------------------------------------------

test_notify_fallback_to_kdialog_and_missing_hint() {
  local tmp
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  fake_have_kdialog() { [[ "$1" == "kdialog" ]]; }
  fake_runner() { printf '%s\n' "$@" > "$tmp/argv.txt"; }
  AGY_HAVE_CMD=fake_have_kdialog
  AGY_NOTIFY_RUNNER=fake_runner

  agy_notify_send "Title" "Body" "normal" 15000 "antigravity"
  assert_contains "$(cat "$tmp/argv.txt")" "kdialog"

  fake_have_none() { return 1; }
  AGY_HAVE_CMD=fake_have_none
  local err=""
  if err=$(agy_notify_send "Title" "Body" 2>&1); then
    fail "expected missing notifier to fail"
  fi
  assert_contains "$err" "sudo apt install libnotify-bin"
  assert_contains "$err" "sudo pacman -S libnotify"
  assert_contains "$err" "omarchy pkg add libnotify"
}

test_cli_check_and_update_end_to_end() {
  local tmp
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN

  make_install "$tmp/Antigravity IDE" ide "1.107.0" "abc1234" "2.9.0"
  make_install "$tmp/Antigravity-x64" app "2.36.0"
  make_tarball "$tmp/new-app.tar.gz" "Antigravity-x64" "antigravity" "2.99.0"
  mkdir -p "$tmp/proc"

  export ANTIGRAVITY_IDE_DIR="$tmp/Antigravity IDE"
  export ANTIGRAVITY_APP_DIR="$tmp/Antigravity-x64"
  export XDG_CACHE_HOME="$tmp/cache"
  AGY_PROC_ROOT="$tmp/proc"

  fake_get() {
    if [[ "$1" == *"/api/update/"* ]]; then
      printf '204\n'
    else
      printf '200\n'
      sed 's/2\.36\.0-5596661662220288/2.99.0-5596661662220288/g' "$FIXTURES/download_page.html"
    fi
  }
  fake_dl() { cp "$tmp/new-app.tar.gz" "$2"; }
  AGY_HTTP_GET=fake_get
  AGY_HTTP_DOWNLOAD=fake_dl

  local out="" code=0
  out=$(agy_cmd_check) || code=$?
  assert_eq "$code" "1" "expected exit code 1 when app update available"
  assert_contains "$out" "Antigravity IDE"
  assert_contains "$out" "up to date"
  assert_contains "$out" "update available"

  local jout=""
  jout=$(agy_cmd_check --json) || true
  assert_eq "$(printf '%s' "$jout" | jq -r '.[1].state')" "update available"

  out=$(agy_cmd_update app --yes)
  assert_contains "$out" "installed 2.99.0"
  assert_eq "$(cat "$tmp/Antigravity-x64/VERSION")" "2.99.0"
  [[ -d "$tmp/Antigravity-x64.previous" ]] || fail "expected .previous backup"
}

# ---------------------------------------------------------------------------
# Run all tests
# ---------------------------------------------------------------------------

run_test test_ver_compare_numeric
run_test test_same_commit
run_test test_missing_deps_formats_all_distros
run_test test_check_deps_triggers_popup_with_copyable_commands
run_test test_asar_read_member
run_test test_read_installed_and_env_overrides
run_test test_parse_ide_feed
run_test test_parse_download_page
run_test test_decide_logic
run_test test_download_and_sha256
run_test test_extract_tarball_safety
run_test test_swap_install_and_nested_fresh
run_test test_running_pids_including_symlinks
run_test test_notify_fallback_to_kdialog_and_missing_hint
run_test test_cli_check_and_update_end_to_end

printf 'Ran %d tests (%d passed, %d failed)\n' $((PASS + FAIL)) "$PASS" "$FAIL"
(( FAIL == 0 ))
