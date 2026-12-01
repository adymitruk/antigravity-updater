#!/usr/bin/env bash
# Lightweight pure-Bash check & update utility for Google Antigravity Linux tarballs.
# Requires: bash, curl, jq, tar, GNU coreutils (sha256sum, od, head, tail, readlink, mktemp).
# Optional: notify-send (libnotify) or kdialog for desktop popups.

set -euo pipefail

AGY_VERSION="0.2.0"

AGY_IDE_FEED_BASE="${AGY_IDE_FEED_BASE:-https://antigravity-ide-auto-updater-974169037036.us-central1.run.app/api/update}"
AGY_DOWNLOAD_PAGE="${AGY_DOWNLOAD_PAGE:-https://antigravity.google/download}"
AGY_USER_AGENT="antigravity-updater/${AGY_VERSION} (Linux; tarball install)"

AGY_EXIT_OK=0
AGY_EXIT_UPDATE=1
AGY_EXIT_PROBLEM=2

# Injectable seams for unit testing (no network, no GUI, fake /proc).
AGY_HAVE_CMD="${AGY_HAVE_CMD:-agy_default_have_cmd}"
AGY_HTTP_GET="${AGY_HTTP_GET:-agy_default_http_get}"
AGY_HTTP_DOWNLOAD="${AGY_HTTP_DOWNLOAD:-agy_default_http_download}"
AGY_NOTIFY_RUNNER="${AGY_NOTIFY_RUNNER:-agy_default_notify_runner}"
AGY_PROC_ROOT="${AGY_PROC_ROOT:-/proc}"
AGY_HOSTNAME="${AGY_HOSTNAME:-}"

# ---------------------------------------------------------------------------
# Dependency checks & distro install hints (Debian, Arch, Omarchy)
# ---------------------------------------------------------------------------

agy_default_have_cmd() {
  command -v "$1" >/dev/null 2>&1
}

agy_pkg_for_distro() {
  local distro="$1" cmd="$2"
  case "$distro:$cmd" in
    debian:notify-send) printf 'libnotify-bin' ;;
    arch:notify-send|omarchy:notify-send) printf 'libnotify' ;;
    *:curl) printf 'curl' ;;
    *:jq) printf 'jq' ;;
    *:tar) printf 'tar' ;;
    *:grep) printf 'grep' ;;
    *:sha256sum|*:od|*:dd|*:head|*:tail|*:readlink|*:mktemp) printf 'coreutils' ;;
    *) printf '%s' "$cmd" ;;
  esac
}

agy_join_unique_pkgs() {
  local distro="$1"
  shift
  local seen=" " out=() pkg
  for cmd in "$@"; do
    pkg=$(agy_pkg_for_distro "$distro" "$cmd")
    if [[ "$seen" != *" $pkg "* ]]; then
      seen+="$pkg "
      out+=("$pkg")
    fi
  done
  printf '%s' "${out[*]}"
}

agy_format_missing_deps() {
  local missing=("$@")
  local deb_pkgs arch_pkgs
  deb_pkgs=$(agy_join_unique_pkgs debian "${missing[@]}")
  arch_pkgs=$(agy_join_unique_pkgs arch "${missing[@]}")

  local list="" item
  for item in "${missing[@]}"; do
    list="${list:+$list, }$item"
  done

  printf 'Missing required tools: %s\n\n' "$list"
  printf 'Debian/Ubuntu:\n'
  printf 'sudo apt install %s\n\n' "$deb_pkgs"
  printf 'Arch:\n'
  printf 'sudo pacman -S %s\n\n' "$arch_pkgs"
  printf 'Omarchy:\n'
  printf 'omarchy pkg add %s\n' "$arch_pkgs"
}

agy_check_deps() {
  local notify_on_fail=0
  if [[ "${1:-}" == "--notify" ]]; then
    notify_on_fail=1
    shift
  fi
  local missing=() cmd
  for cmd in "$@"; do
    if ! "$AGY_HAVE_CMD" "$cmd"; then
      missing+=("$cmd")
    fi
  done
  if (( ${#missing[@]} == 0 )); then
    return 0
  fi

  local msg
  msg=$(agy_format_missing_deps "${missing[@]}")
  printf '%s\n' "$msg" >&2

  if (( notify_on_fail )) && { "$AGY_HAVE_CMD" notify-send || "$AGY_HAVE_CMD" kdialog; }; then
    agy_notify_send "Antigravity Updater: missing packages" "$msg" "critical" 30000 "dialog-error" >/dev/null 2>&1 || true
  fi
  return 1
}

# ---------------------------------------------------------------------------
# Paths & local version discovery (product.json / app.asar)
# ---------------------------------------------------------------------------

agy_expand_tilde() {
  local p="$1"
  if [[ "$p" == "~" ]]; then
    printf '%s' "$HOME"
  elif [[ "$p" == "~/"* ]]; then
    printf '%s/%s' "$HOME" "${p#~/}"
  else
    printf '%s' "$p"
  fi
}

agy_ide_dir() {
  local val="${ANTIGRAVITY_IDE_DIR:-}"
  if [[ -n "$val" ]]; then
    agy_expand_tilde "$val"
  else
    printf '%s/Tools/Antigravity IDE' "$HOME"
  fi
}

agy_app_dir() {
  local val="${ANTIGRAVITY_APP_DIR:-}"
  if [[ -n "$val" ]]; then
    agy_expand_tilde "$val"
  else
    printf '%s/Tools/Antigravity-x64' "$HOME"
  fi
}

agy_install_dir() {
  case "$1" in
    ide) agy_ide_dir ;;
    app) agy_app_dir ;;
    *) printf 'unknown product: %s\n' "$1" >&2; return 1 ;;
  esac
}

agy_cache_dir() {
  local base="${XDG_CACHE_HOME:-}"
  if [[ -n "$base" ]]; then
    base=$(agy_expand_tilde "$base")
  else
    base="$HOME/.cache"
  fi
  printf '%s/antigravity-updater' "$base"
}

agy_executable_name() {
  if [[ "$1" == "ide" ]]; then
    printf 'antigravity-ide'
  else
    printf 'antigravity'
  fi
}

agy_label() {
  case "$1" in
    ide) printf 'Antigravity IDE' ;;
    app) printf 'Antigravity' ;;
    *) printf '%s' "$1" ;;
  esac
}

# Read a single file out of an Electron .asar archive using od + tail/head + jq.
# Layout: <4I header: pickle_size, header_size, header_pickle, json_len>, then JSON index, then raw files.
agy_asar_read_member() {
  local asar="$1" member="$2"
  if [[ ! -f "$asar" ]]; then
    return 1
  fi
  local file_size
  file_size=$(wc -c < "$asar")
  if (( file_size < 16 )); then
    printf '%s: truncated asar header\n' "$asar" >&2
    return 1
  fi

  local header_size json_len
  header_size=$(od -An -tu4 -j4 -N4 "$asar" | tr -d '[:space:]')
  json_len=$(od -An -tu4 -j12 -N4 "$asar" | tr -d '[:space:]')
  if [[ -z "$json_len" ]] || (( json_len == 0 || 16 + json_len > file_size )); then
    printf '%s: invalid asar header\n' "$asar" >&2
    return 1
  fi

  local base=$((16 + json_len))
  if [[ -n "$header_size" ]] && (( header_size >= json_len + 8 && 8 + header_size <= file_size )); then
    base=$((8 + header_size))
  fi

  local entry offset size
  entry=$(dd if="$asar" bs=65536 skip=16 count="$json_len" iflag=skip_bytes,count_bytes status=none | jq -r --arg member "$member" '
    ($member | ltrimstr("/") | rtrimstr("/") | split("/")) as $parts |
    reduce $parts[] as $p (.; if type == "object" and has("files") then .files[$p] else null end) |
    if type == "object" and has("offset") and has("size") then "\(.offset) \(.size)" else empty end
  ') || return 1

  if [[ -z "$entry" ]]; then
    return 1
  fi
  read -r offset size <<< "$entry"
  dd if="$asar" bs=65536 skip="$((base + offset))" count="$size" iflag=skip_bytes,count_bytes status=none
}

# Sets global AGY_INST_* variables for the given product. Returns 1 if missing.
agy_read_installed() {
  local product="$1"
  local root="${2:-$(agy_install_dir "$product")}"
  AGY_INST_PRODUCT="$product"
  AGY_INST_PATH="$root"
  AGY_INST_VERSION=""
  AGY_INST_IDE_VERSION=""
  AGY_INST_COMMIT=""
  AGY_INST_ERR=""

  if [[ "$product" == "ide" ]]; then
    local manifest="$root/resources/app/product.json"
    if [[ ! -f "$manifest" ]]; then
      AGY_INST_ERR="no product.json at $manifest"
      return 1
    fi
    local parsed
    if ! parsed=$(jq -r '[(.version // ""), (.ideVersion // ""), (.commit // "")] | @tsv' "$manifest" 2>/dev/null); then
      AGY_INST_ERR="invalid product.json at $manifest"
      return 1
    fi
    IFS=$'\t' read -r AGY_INST_VERSION AGY_INST_IDE_VERSION AGY_INST_COMMIT <<< "$parsed"
    return 0
  fi

  if [[ "$product" == "app" ]]; then
    local asar="$root/resources/app.asar"
    if [[ ! -f "$asar" ]]; then
      AGY_INST_ERR="no app.asar at $asar"
      return 1
    fi
    local pkg parsed
    if ! pkg=$(agy_asar_read_member "$asar" "package.json" 2>/dev/null); then
      AGY_INST_ERR="could not read package.json from $asar"
      return 1
    fi
    if ! parsed=$(printf '%s' "$pkg" | jq -r '[(.version // ""), (.productName // "")] | @tsv' 2>/dev/null); then
      AGY_INST_ERR="invalid package.json in $asar"
      return 1
    fi
    IFS=$'\t' read -r AGY_INST_VERSION AGY_INST_IDE_VERSION <<< "$parsed"
    return 0
  fi

  AGY_INST_ERR="unknown product $product"
  return 1
}

# ---------------------------------------------------------------------------
# Pure version & commit comparison
# ---------------------------------------------------------------------------

agy_parse_version() {
  local raw="${1:-}"
  raw="${raw#"${raw%%[![:space:]]*}"}"
  raw="${raw%"${raw##*[![:space:]]}"}"
  if [[ "$raw" =~ ^[vV]?([0-9]+(\.[0-9]+)*) ]]; then
    printf '%s' "${BASH_REMATCH[1]}"
    return 0
  fi
  return 1
}

# Prints -1, 0, or 1; returns 1 if either side is unparsable.
agy_ver_compare() {
  local left right
  left=$(agy_parse_version "${1:-}") || return 1
  right=$(agy_parse_version "${2:-}") || return 1

  local IFS='.'
  local -a a b
  read -r -a a <<< "$left"
  read -r -a b <<< "$right"

  local len=${#a[@]}
  if (( ${#b[@]} > len )); then len=${#b[@]}; fi

  local i av bv
  for (( i = 0; i < len; i++ )); do
    av=$(( 10#${a[i]:-0} ))
    bv=$(( 10#${b[i]:-0} ))
    if (( av < bv )); then printf '%s' "-1"; return 0; fi
    if (( av > bv )); then printf '%s' "1"; return 0; fi
  done
  printf '%s' "0"
}

# Prints "yes", "no", or "unknown".
agy_ver_is_newer() {
  local cmp
  if ! cmp=$(agy_ver_compare "${1:-}" "${2:-}"); then
    printf 'unknown'
    return 0
  fi
  if [[ "$cmp" == "1" ]]; then
    printf 'yes'
  else
    printf 'no'
  fi
}

agy_same_commit() {
  local a="${1:-}" b="${2:-}"
  a="${a#"${a%%[![:space:]]*}"}"; a="${a%"${a##*[![:space:]]}"}"; a="${a,,}"
  b="${b#"${b%%[![:space:]]*}"}"; b="${b%"${b##*[![:space:]]}"}"; b="${b,,}"
  [[ -n "$a" && -n "$b" ]] || return 1
  [[ "$a" == "$b"* || "$b" == "$a"* ]]
}

# ---------------------------------------------------------------------------
# Vendor sources (HTTP + pure parsers)
# ---------------------------------------------------------------------------

# Default HTTP GET: writes status on line 1, body on remaining lines.
agy_default_http_get() {
  local url="$1"
  local tmp status
  tmp=$(mktemp)
  status=$(curl -sS -L -A "$AGY_USER_AGENT" --max-time 30 -o "$tmp" -w '%{http_code}' "$url") || {
    rm -f "$tmp"
    return 1
  }
  printf '%s\n' "$status"
  cat "$tmp"
  rm -f "$tmp"
}

agy_default_http_download() {
  local url="$1" dest="$2"
  curl -fsSL -A "$AGY_USER_AGENT" --max-time 300 -o "$dest" "$url"
}

agy_ide_feed_url() {
  local commit="$1"
  local host="${2:-${AGY_HOSTNAME:-}}"
  if [[ -z "$host" ]]; then
    host=$(hostname 2>/dev/null || printf 'no_hostname')
  fi
  [[ -n "$host" ]] || host="no_hostname"
  local digest
  digest=$(printf '%s' "$host" | sha256sum | awk '{print $1}')
  printf '%s/linux-x64/stable/%s/%s' "$AGY_IDE_FEED_BASE" "$commit" "$digest"
}

# Sets AGY_LATEST_* globals. Returns:
#   0 = parsed Latest (AGY_LATEST_PRESENT=1) or 204 current (AGY_LATEST_PRESENT=0)
#   1 = error (AGY_SOURCE_ERR set)
agy_parse_ide_feed() {
  local status="$1" body="$2"
  AGY_LATEST_PRESENT=0
  AGY_LATEST_PRODUCT="ide"
  AGY_LATEST_VERSION=""
  AGY_LATEST_URL=""
  AGY_LATEST_BUILD=""
  AGY_LATEST_COMMIT=""
  AGY_LATEST_SHA256=""
  AGY_SOURCE_ERR=""

  local trimmed="${body//[[:space:]]/}"
  if [[ "$status" == "204" || -z "$trimmed" ]]; then
    return 0
  fi
  if [[ "$status" != "200" ]]; then
    AGY_SOURCE_ERR="IDE update feed returned HTTP $status"
    return 1
  fi
  local parsed
  if ! parsed=$(printf '%s' "$body" | jq -r '[
    (.url // ""),
    (.productVersion // .name // ""),
    (.version // ""),
    (.sha256hash // "")
  ] | @tsv' 2>/dev/null); then
    AGY_SOURCE_ERR="IDE update feed is not valid JSON"
    return 1
  fi
  IFS=$'\t' read -r AGY_LATEST_URL AGY_LATEST_VERSION AGY_LATEST_COMMIT AGY_LATEST_SHA256 <<< "$parsed"
  if [[ -z "$AGY_LATEST_URL" ]]; then
    AGY_SOURCE_ERR="IDE update feed has no url"
    return 1
  fi
  if [[ "$AGY_LATEST_URL" =~ /stable/([0-9][0-9.]*-[0-9]+)/ ]]; then
    AGY_LATEST_BUILD="${BASH_REMATCH[1]}"
  fi
  AGY_LATEST_PRESENT=1
  return 0
}

# Parses download page HTML for product ("app" or "ide"). Sets AGY_LATEST_*.
agy_parse_download_page() {
  local product="$1" html="$2"
  AGY_LATEST_PRESENT=0
  AGY_LATEST_PRODUCT="$product"
  AGY_LATEST_VERSION=""
  AGY_LATEST_URL=""
  AGY_LATEST_BUILD=""
  AGY_LATEST_COMMIT=""
  AGY_LATEST_SHA256=""
  AGY_SOURCE_ERR=""

  local url=""
  if [[ "$product" == "app" ]]; then
    url=$(printf '%s' "$html" | grep -oE 'https://storage\.googleapis\.com/antigravity-public/antigravity-hub/[0-9][0-9.]*-[0-9]+/linux-x64/Antigravity\.tar\.gz' | head -n1 || true)
    if [[ -n "$url" && "$url" =~ /antigravity-hub/([0-9][0-9.]*)-([0-9]+)/linux-x64/ ]]; then
      AGY_LATEST_URL="$url"
      AGY_LATEST_VERSION="${BASH_REMATCH[1]}"
      AGY_LATEST_BUILD="${BASH_REMATCH[1]}-${BASH_REMATCH[2]}"
      AGY_LATEST_PRESENT=1
      return 0
    fi
  elif [[ "$product" == "ide" ]]; then
    url=$(printf '%s' "$html" | grep -oE 'https://edgedl\.me\.gvt1\.com/edgedl/release2/[^"'"'"'[:space:]]*/stable/[0-9][0-9.]*-[0-9]+/linux-x64/Antigravity%20IDE\.tar\.gz' | head -n1 || true)
    if [[ -n "$url" && "$url" =~ /stable/([0-9][0-9.]*)-([0-9]+)/linux-x64/ ]]; then
      AGY_LATEST_URL="$url"
      AGY_LATEST_VERSION="${BASH_REMATCH[1]}"
      AGY_LATEST_BUILD="${BASH_REMATCH[1]}-${BASH_REMATCH[2]}"
      AGY_LATEST_PRESENT=1
      return 0
    fi
  fi

  AGY_SOURCE_ERR="no Linux x64 tarball link for $product on download page"
  return 1
}

agy_fetch_ide_latest() {
  local commit="$1"
  local url resp status body
  url=$(agy_ide_feed_url "$commit")
  if ! resp=$("$AGY_HTTP_GET" "$url"); then
    AGY_SOURCE_ERR="HTTP request failed for $url"
    return 1
  fi
  status="${resp%%$'\n'*}"
  if [[ "$resp" == *$'\n'* ]]; then
    body="${resp#*$'\n'}"
  else
    body=""
  fi
  agy_parse_ide_feed "$status" "$body"
}

agy_fetch_download_page_html() {
  AGY_PAGE_HTML=""
  AGY_SOURCE_ERR=""
  local resp status body
  if ! resp=$("$AGY_HTTP_GET" "$AGY_DOWNLOAD_PAGE"); then
    AGY_SOURCE_ERR="HTTP request failed for $AGY_DOWNLOAD_PAGE"
    return 1
  fi
  status="${resp%%$'\n'*}"
  if [[ "$resp" == *$'\n'* ]]; then
    body="${resp#*$'\n'}"
  else
    body=""
  fi
  if [[ "$status" != "200" ]]; then
    AGY_SOURCE_ERR="download page returned HTTP $status"
    return 1
  fi
  AGY_PAGE_HTML="$body"
  return 0
}

# ---------------------------------------------------------------------------
# Decision, download, safe extract, running PID check, atomic swap
# ---------------------------------------------------------------------------

# Pure decision. Outputs "state<TAB>detail".
agy_decide() {
  local product="$1" inst_present="$2" inst_ver="$3" inst_commit="$4"
  local lat_present="$5" lat_ver="$6" lat_commit="$7"

  if [[ "$inst_present" != "1" ]]; then
    printf 'not installed\tinstall directory or manifest missing'
    return 0
  fi
  if [[ "$lat_present" != "1" ]]; then
    printf 'up to date\tsource reports current build'
    return 0
  fi

  if [[ "$product" == "ide" ]]; then
    if agy_same_commit "$lat_commit" "$inst_commit"; then
      printf 'up to date\tsame commit'
      return 0
    fi
  fi

  local newer
  newer=$(agy_ver_is_newer "$lat_ver" "$inst_ver")
  case "$newer" in
    yes) printf 'update available\tnewer version' ;;
    no)  printf 'up to date\tinstalled is as new or newer' ;;
    *)   printf 'unknown\tcould not compare versions' ;;
  esac
}

agy_url_decode() {
  local s="${1//+/ }"
  printf '%b' "${s//%/\\x}"
}

agy_download() {
  local url="$1" dest="$2" expected_sha="${3:-}"
  mkdir -p "$(dirname "$dest")"
  local part="${dest}.part"
  rm -f "$part"
  if ! "$AGY_HTTP_DOWNLOAD" "$url" "$part"; then
    rm -f "$part"
    printf 'download failed: %s\n' "$url" >&2
    return 1
  fi
  if [[ -n "$expected_sha" ]]; then
    local actual_sha
    actual_sha=$(sha256sum "$part" | awk '{print $1}')
    if [[ "${actual_sha,,}" != "${expected_sha,,}" ]]; then
      rm -f "$part"
      printf 'sha256 mismatch for %s: got %s, expected %s\n' "$url" "$actual_sha" "$expected_sha" >&2
      return 2
    fi
  fi
  mv -f "$part" "$dest"
}

agy_extract_tarball() {
  local archive="$1" dest="$2" expected_exe="$3"
  local listing
  if ! listing=$(tar -tzf "$archive" 2>/dev/null); then
    printf 'failed to read archive: %s\n' "$archive" >&2
    return 1
  fi
  if [[ -z "$listing" ]]; then
    printf '%s is empty\n' "$archive" >&2
    return 1
  fi

  local line top="" candidate
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    if [[ "$line" == /* || "$line" == ".." || "$line" == "../"* || "$line" == *"/.." || "$line" == *"/../"* ]]; then
      printf 'refusing unsafe path in archive: %s\n' "$line" >&2
      return 1
    fi
    candidate="${line#./}"
    candidate="${candidate%%/*}"
    [[ -n "$candidate" ]] || continue
    if [[ -z "$top" ]]; then
      top="$candidate"
    elif [[ "$candidate" != "$top" ]]; then
      printf 'expected one top-level directory, found %s and %s\n' "$top" "$candidate" >&2
      return 1
    fi
  done <<< "$listing"

  if [[ -z "$top" ]]; then
    printf 'no top-level directory in %s\n' "$archive" >&2
    return 1
  fi

  rm -rf "$dest"
  mkdir -p "$dest"
  tar -xzf "$archive" -C "$dest" --no-same-owner

  local root="$dest/$top"
  if [[ ! -f "$root/$expected_exe" ]]; then
    printf 'archive has no %s in %s\n' "$expected_exe" "$root" >&2
    return 1
  fi
  printf '%s' "$root"
}

agy_swap_install() {
  local new_tree="$1" install="$2" suffix="${3:-.previous}"
  local backup="${install}${suffix}"
  local moved_backup=0

  if [[ -e "$backup" ]]; then
    rm -rf "$backup"
  fi
  if [[ -e "$install" ]]; then
    mv "$install" "$backup"
    moved_backup=1
  else
    mkdir -p "$(dirname "$install")"
  fi

  if ! mv "$new_tree" "$install"; then
    if (( moved_backup )) && [[ ! -e "$install" ]]; then
      mv "$backup" "$install" || true
    fi
    return 1
  fi

  if (( moved_backup )); then
    printf '%s' "$backup"
  fi
}

agy_running_pids() {
  local install="$1"
  local proc_root="${2:-$AGY_PROC_ROOT}"
  [[ -d "$proc_root" ]] || return 0

  local resolved prefix
  resolved=$(readlink -f "$install" 2>/dev/null || printf '%s' "$install")
  prefix="${resolved%/}/"

  local entry pid target
  local -a pids=()
  for entry in "$proc_root"/[0-9]*; do
    [[ -d "$entry" ]] || continue
    pid="${entry##*/}"
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    target=$(readlink "$entry/exe" 2>/dev/null) || continue
    if [[ "$target" == "$prefix"* ]]; then
      pids+=("$pid")
    fi
  done

  if (( ${#pids[@]} > 0 )); then
    printf '%s\n' "${pids[@]}" | sort -n | paste -sd ' ' -
  fi
}

# ---------------------------------------------------------------------------
# Desktop notifications (notify-send with kdialog fallback)
# ---------------------------------------------------------------------------

agy_default_notify_runner() {
  "$@"
}

agy_notify_send() {
  local title="$1" body="$2" urgency="${3:-normal}" timeout_ms="${4:-15000}" icon="${5:-antigravity}"
  local -a argv=()
  if "$AGY_HAVE_CMD" notify-send; then
    argv=(notify-send --app-name "Antigravity Updater" --urgency "$urgency" --expire-time "$timeout_ms")
    if [[ -n "$icon" ]]; then argv+=(--icon "$icon"); fi
    argv+=("$title" "$body")
  elif "$AGY_HAVE_CMD" kdialog; then
    local secs=$(( timeout_ms / 1000 ))
    if (( secs < 1 )); then secs=1; fi
    argv=(kdialog --title "$title" --passivepopup "$body" "$secs")
  else
    local hint
    hint=$(agy_format_missing_deps notify-send)
    printf 'neither notify-send nor kdialog is installed\n%s\n' "$hint" >&2
    return 1
  fi

  AGY_LAST_NOTIFY_ARGV="${argv[*]}"
  "$AGY_NOTIFY_RUNNER" "${argv[@]}"
}

# ---------------------------------------------------------------------------
# CLI wiring: check / update / notify-test
# ---------------------------------------------------------------------------

agy_short_build() {
  local b="${1:-}"
  if [[ "$b" == *-* ]]; then
    printf '%s' "${b%-*}"
  fi
}

agy_installed_text() {
  local product="$1" present="$2" ver="$3" ide_ver="$4" commit="$5"
  if [[ "$present" != "1" ]]; then
    printf '-'
    return
  fi
  local extras=""
  if [[ "$product" == "ide" && -n "$ide_ver" ]]; then
    extras="$ide_ver"
  fi
  if [[ -n "$commit" ]]; then
    extras="${extras:+$extras, }${commit:0:7}"
  fi
  if [[ -n "$extras" ]]; then
    printf '%s (%s)' "$ver" "$extras"
  else
    printf '%s' "$ver"
  fi
}

agy_latest_text() {
  local present="$1" ver="$2" build="$3"
  if [[ "$present" != "1" ]]; then
    printf '-'
    return
  fi
  local short
  short=$(agy_short_build "$build")
  if [[ -n "$short" && "$short" != "$ver" ]]; then
    printf '%s (%s)' "$ver" "$short"
  else
    printf '%s' "$ver"
  fi
}

# Collects plans into indexed arrays AGY_PLAN_*
agy_collect() {
  AGY_PLAN_PRODUCT=()
  AGY_PLAN_STATE=()
  AGY_PLAN_DETAIL=()
  AGY_PLAN_INST_PRESENT=()
  AGY_PLAN_INST_PATH=()
  AGY_PLAN_INST_VER=()
  AGY_PLAN_INST_IDE_VER=()
  AGY_PLAN_INST_COMMIT=()
  AGY_PLAN_LAT_PRESENT=()
  AGY_PLAN_LAT_VER=()
  AGY_PLAN_LAT_URL=()
  AGY_PLAN_LAT_BUILD=()
  AGY_PLAN_LAT_COMMIT=()
  AGY_PLAN_LAT_SHA256=()

  local page_fetched=0 page_html="" page_err=""
  local product
  for product in "$@"; do
    local inst_present=0 inst_path="" inst_ver="" inst_ide_ver="" inst_commit="" inst_err=""
    if agy_read_installed "$product"; then
      inst_present=1
      inst_path="$AGY_INST_PATH"
      inst_ver="$AGY_INST_VERSION"
      inst_ide_ver="$AGY_INST_IDE_VERSION"
      inst_commit="$AGY_INST_COMMIT"
    else
      inst_path="$AGY_INST_PATH"
      inst_err="$AGY_INST_ERR"
    fi

    local state="" detail=""
    local lat_present=0 lat_ver="" lat_url="" lat_build="" lat_commit="" lat_sha=""

    if [[ "$product" == "ide" && "$inst_present" == "1" && -z "$inst_commit" ]]; then
      state="unknown"
      detail="no commit in product.json; cannot query the IDE feed"
    elif [[ "$product" == "ide" && "$inst_present" == "1" ]]; then
      if agy_fetch_ide_latest "$inst_commit"; then
        lat_present="$AGY_LATEST_PRESENT"
        lat_ver="$AGY_LATEST_VERSION"
        lat_url="$AGY_LATEST_URL"
        lat_build="$AGY_LATEST_BUILD"
        lat_commit="$AGY_LATEST_COMMIT"
        lat_sha="$AGY_LATEST_SHA256"
      else
        state="unknown"
        detail="could not query source: $AGY_SOURCE_ERR"
      fi
    else
      if (( ! page_fetched )); then
        page_fetched=1
        if agy_fetch_download_page_html; then
          page_html="$AGY_PAGE_HTML"
        else
          page_err="${AGY_SOURCE_ERR:-failed to fetch download page}"
        fi
      fi
      if [[ -n "$page_err" ]]; then
        state="unknown"
        detail="could not query source: $page_err"
      elif agy_parse_download_page "$product" "$page_html"; then
        lat_present="$AGY_LATEST_PRESENT"
        lat_ver="$AGY_LATEST_VERSION"
        lat_url="$AGY_LATEST_URL"
        lat_build="$AGY_LATEST_BUILD"
        lat_commit="$AGY_LATEST_COMMIT"
        lat_sha="$AGY_LATEST_SHA256"
      else
        state="unknown"
        detail="could not query source: $AGY_SOURCE_ERR"
      fi
    fi

    if [[ -z "$state" ]]; then
      if [[ "$inst_present" != "1" ]]; then
        state="not installed"
        detail="$inst_err"
      else
        local decided
        decided=$(agy_decide "$product" "$inst_present" "$inst_ver" "$inst_commit" "$lat_present" "$lat_ver" "$lat_commit")
        state="${decided%%$'\t'*}"
        detail="${decided#*$'\t'}"
      fi
    fi

    AGY_PLAN_PRODUCT+=("$product")
    AGY_PLAN_STATE+=("$state")
    AGY_PLAN_DETAIL+=("$detail")
    AGY_PLAN_INST_PRESENT+=("$inst_present")
    AGY_PLAN_INST_PATH+=("$inst_path")
    AGY_PLAN_INST_VER+=("$inst_ver")
    AGY_PLAN_INST_IDE_VER+=("$inst_ide_ver")
    AGY_PLAN_INST_COMMIT+=("$inst_commit")
    AGY_PLAN_LAT_PRESENT+=("$lat_present")
    AGY_PLAN_LAT_VER+=("$lat_ver")
    AGY_PLAN_LAT_URL+=("$lat_url")
    AGY_PLAN_LAT_BUILD+=("$lat_build")
    AGY_PLAN_LAT_COMMIT+=("$lat_commit")
    AGY_PLAN_LAT_SHA256+=("$lat_sha")
  done
}

agy_print_table() {
  local -a c0=("PRODUCT") c1=("INSTALLED") c2=("LATEST") c3=("STATE")
  local i n=${#AGY_PLAN_PRODUCT[@]}
  for (( i = 0; i < n; i++ )); do
    local inst_t lat_t
    inst_t=$(agy_installed_text "${AGY_PLAN_PRODUCT[i]}" "${AGY_PLAN_INST_PRESENT[i]}" "${AGY_PLAN_INST_VER[i]}" "${AGY_PLAN_INST_IDE_VER[i]}" "${AGY_PLAN_INST_COMMIT[i]}")
    if [[ "${AGY_PLAN_LAT_PRESENT[i]}" != "1" && "${AGY_PLAN_INST_PRESENT[i]}" == "1" ]]; then
      lat_t="${AGY_PLAN_INST_VER[i]} (current)"
    else
      lat_t=$(agy_latest_text "${AGY_PLAN_LAT_PRESENT[i]}" "${AGY_PLAN_LAT_VER[i]}" "${AGY_PLAN_LAT_BUILD[i]}")
    fi
    c0+=("$(agy_label "${AGY_PLAN_PRODUCT[i]}")")
    c1+=("$inst_t")
    c2+=("$lat_t")
    c3+=("${AGY_PLAN_STATE[i]}")
  done

  local w0=0 w1=0 w2=0 w3=0
  for (( i = 0; i <= n; i++ )); do
    if (( ${#c0[i]} > w0 )); then w0=${#c0[i]}; fi
    if (( ${#c1[i]} > w1 )); then w1=${#c1[i]}; fi
    if (( ${#c2[i]} > w2 )); then w2=${#c2[i]}; fi
    if (( ${#c3[i]} > w3 )); then w3=${#c3[i]}; fi
  done

  local d0 d1 d2 d3
  printf -v d0 '%*s' "$w0" ''; d0="${d0// /-}"
  printf -v d1 '%*s' "$w1" ''; d1="${d1// /-}"
  printf -v d2 '%*s' "$w2" ''; d2="${d2// /-}"
  printf -v d3 '%*s' "$w3" ''; d3="${d3// /-}"

  printf "%-${w0}s  %-${w1}s  %-${w2}s  %s\n" "${c0[0]}" "${c1[0]}" "${c2[0]}" "${c3[0]}"
  printf "%s  %s  %s  %s\n" "$d0" "$d1" "$d2" "$d3"
  for (( i = 1; i <= n; i++ )); do
    printf "%-${w0}s  %-${w1}s  %-${w2}s  %s\n" "${c0[i]}" "${c1[i]}" "${c2[i]}" "${c3[i]}"
  done
}

agy_print_json() {
  local i n=${#AGY_PLAN_PRODUCT[@]}
  local items="[]"
  for (( i = 0; i < n; i++ )); do
    local inst_t lat_t
    inst_t=$(agy_installed_text "${AGY_PLAN_PRODUCT[i]}" "${AGY_PLAN_INST_PRESENT[i]}" "${AGY_PLAN_INST_VER[i]}" "${AGY_PLAN_INST_IDE_VER[i]}" "${AGY_PLAN_INST_COMMIT[i]}")
    lat_t=$(agy_latest_text "${AGY_PLAN_LAT_PRESENT[i]}" "${AGY_PLAN_LAT_VER[i]}" "${AGY_PLAN_LAT_BUILD[i]}")
    items=$(jq -n \
      --argjson acc "$items" \
      --arg product "${AGY_PLAN_PRODUCT[i]}" \
      --arg installed "$inst_t" \
      --arg latest "$lat_t" \
      --arg state "${AGY_PLAN_STATE[i]}" \
      --arg detail "${AGY_PLAN_DETAIL[i]}" \
      '$acc + [{product: $product, installed: $installed, latest: $latest, state: $state, detail: $detail}]')
  done
  printf '%s\n' "$items"
}

agy_exit_code_for_plans() {
  local has_update=0 has_problem=0 i n=${#AGY_PLAN_STATE[@]}
  for (( i = 0; i < n; i++ )); do
    case "${AGY_PLAN_STATE[i]}" in
      "update available") has_update=1 ;;
      "unknown"|"not installed") has_problem=1 ;;
    esac
  done
  if (( has_update )); then return "$AGY_EXIT_UPDATE"; fi
  if (( has_problem )); then return "$AGY_EXIT_PROBLEM"; fi
  return "$AGY_EXIT_OK"
}

agy_cmd_check() {
  local as_json=0 do_notify=0 notify_timeout=15000
  local -a products=()

  while (( $# > 0 )); do
    case "$1" in
      --json) as_json=1 ;;
      --notify) do_notify=1 ;;
      --notify-timeout) shift; notify_timeout="${1:?missing timeout}" ;;
      --version) printf 'antigravity-updater %s\n' "$AGY_VERSION"; return 0 ;;
      -h|--help)
        cat <<'EOF'
Usage: antigravity-check [ide|app ...] [--json] [--notify] [--notify-timeout MS]
Exit codes: 0 current, 1 update available, 2 problem / not installed
EOF
        return 0 ;;
      ide|app) products+=("$1") ;;
      *) printf 'unknown option or product: %s\n' "$1" >&2; return 2 ;;
    esac
    shift
  done

  agy_check_deps --notify curl jq grep sha256sum od dd head || return "$AGY_EXIT_PROBLEM"

  (( ${#products[@]} > 0 )) || products=(ide app)
  agy_collect "${products[@]}"

  if (( as_json )); then
    agy_print_json
  else
    agy_print_table
  fi

  if (( do_notify )); then
    local i n=${#AGY_PLAN_PRODUCT[@]} has_any=0 has_update=0
    local lines=""
    for (( i = 0; i < n; i++ )); do
      if [[ "${AGY_PLAN_STATE[i]}" != "up to date" ]]; then
        has_any=1
      fi
      if [[ "${AGY_PLAN_STATE[i]}" == "update available" ]]; then
        has_update=1
        lines+="${lines:+$'\n'}$(agy_label "${AGY_PLAN_PRODUCT[i]}"): ${AGY_PLAN_INST_VER[i]} -> ${AGY_PLAN_LAT_VER[i]}"
      elif [[ "${AGY_PLAN_STATE[i]}" == "not installed" ]]; then
        lines+="${lines:+$'\n'}$(agy_label "${AGY_PLAN_PRODUCT[i]}"): not installed"
      elif [[ "${AGY_PLAN_STATE[i]}" == "unknown" ]]; then
        lines+="${lines:+$'\n'}$(agy_label "${AGY_PLAN_PRODUCT[i]}"): ${AGY_PLAN_DETAIL[i]}"
      fi
    done
    if (( has_any )); then
      local title="Antigravity check needs attention"
      if (( has_update )); then title="Antigravity update available"; fi
      if agy_notify_send "$title" "${lines:-nothing to report}" "normal" "$notify_timeout" "antigravity"; then
        printf 'notification: sent\n'
      else
        printf 'notification: FAILED\n'
      fi
    fi
  fi

  agy_exit_code_for_plans
}

agy_confirm() {
  local question="$1" assume_yes="$2"
  (( assume_yes )) && return 0
  local reply=""
  printf '%s [y/N] ' "$question"
  read -r reply || return 1
  [[ "${reply,,}" == "y" || "${reply,,}" == "yes" ]]
}

agy_cmd_update() {
  local dry_run=0 assume_yes=0 force=0
  local -a products=()

  while (( $# > 0 )); do
    case "$1" in
      --dry-run) dry_run=1 ;;
      --yes|-y) assume_yes=1 ;;
      --force) force=1 ;;
      --version) printf 'antigravity-updater %s\n' "$AGY_VERSION"; return 0 ;;
      -h|--help)
        cat <<'EOF'
Usage: antigravity-update [ide|app ...] [--dry-run] [--yes] [--force]
EOF
        return 0 ;;
      ide|app) products+=("$1") ;;
      *) printf 'unknown option or product: %s\n' "$1" >&2; return 2 ;;
    esac
    shift
  done

  agy_check_deps --notify curl jq tar grep sha256sum od dd head readlink mktemp || return "$AGY_EXIT_PROBLEM"

  (( ${#products[@]} > 0 )) || products=(ide app)
  agy_collect "${products[@]}"

  local i n=${#AGY_PLAN_PRODUCT[@]} updated_any=0 code="$AGY_EXIT_OK"
  local cache
  cache=$(agy_cache_dir)

  for (( i = 0; i < n; i++ )); do
    [[ "${AGY_PLAN_STATE[i]}" == "update available" ]] || continue
    updated_any=1

    local product="${AGY_PLAN_PRODUCT[i]}"
    local install="${AGY_PLAN_INST_PATH[i]}"
    local url="${AGY_PLAN_LAT_URL[i]}"
    local sha="${AGY_PLAN_LAT_SHA256[i]}"
    local lat_ver="${AGY_PLAN_LAT_VER[i]}"
    local inst_ver="${AGY_PLAN_INST_VER[i]}"

    printf '%s: %s -> %s in %s\n' "$(agy_label "$product")" "$inst_ver" "$lat_ver" "$install"

    local pids
    pids=$(agy_running_pids "$install")

    if (( dry_run )); then
      printf '  would download %s\n' "$url"
      printf '  would swap %s and keep a %s.previous backup\n' "$install" "$(basename "$install")"
      if [[ -n "$pids" ]]; then
        printf '  currently running (pid %s) -- close it first\n' "${pids// /, }"
      fi
      continue
    fi

    if ! agy_confirm "Replace $install (a copy is kept as $(basename "$install").previous)?" "$assume_yes"; then
      printf '  skipped\n'
      code="$AGY_EXIT_UPDATE"
      continue
    fi

    if [[ -n "$pids" ]] && (( ! force )); then
      printf '  not updated: %s is running (pid %s); close it or pass --force\n' "$(basename "$install")" "${pids// /, }"
      code="$AGY_EXIT_UPDATE"
      continue
    fi

    local raw_name name archive staging tree backup
    raw_name="${url##*/}"
    name=$(agy_url_decode "$raw_name")
    [[ -n "$name" ]] || name="${product}.tar.gz"
    archive="$cache/$name"
    staging="$cache/extract-$product"

    if ! agy_download "$url" "$archive" "$sha"; then
      printf '  FAILED: download or checksum verification failed\n'
      code="$AGY_EXIT_PROBLEM"
      continue
    fi

    if ! tree=$(agy_extract_tarball "$archive" "$staging" "$(agy_executable_name "$product")"); then
      rm -rf "$staging"
      printf '  FAILED: tarball extraction failed\n'
      code="$AGY_EXIT_PROBLEM"
      continue
    fi

    if ! backup=$(agy_swap_install "$tree" "$install"); then
      rm -rf "$staging"
      printf '  FAILED: could not swap %s\n' "$install"
      code="$AGY_EXIT_PROBLEM"
      continue
    fi

    rm -rf "$staging"
    printf '  downloaded %s\n' "$archive"
    if [[ -n "$backup" ]]; then printf '  previous tree kept at %s\n' "$backup"; fi
    printf '  installed %s\n' "$lat_ver"
  done

  if (( ! updated_any )); then
    printf 'Everything is up to date.\n'
  fi
  return "$code"
}

agy_cmd_notify_test() {
  local title="Antigravity Updater" urgency="normal" timeout_ms=20000 message=""
  while (( $# > 0 )); do
    case "$1" in
      --title) shift; title="${1:?missing title}" ;;
      --urgency) shift; urgency="${1:?missing urgency}" ;;
      --timeout-ms) shift; timeout_ms="${1:?missing timeout}" ;;
      --version) printf 'antigravity-updater %s\n' "$AGY_VERSION"; return 0 ;;
      -h|--help)
        cat <<'EOF'
Usage: antigravity-notify-test [MESSAGE] [--title TITLE] [--urgency low|normal|critical] [--timeout-ms MS]
EOF
        return 0 ;;
      -*) printf 'unknown option: %s\n' "$1" >&2; return 2 ;;
      *) message="$1" ;;
    esac
    shift
  done

  [[ -n "$message" ]] || message="Test notification. If you can see this, Antigravity update alerts will work."
  if agy_notify_send "$title" "$message" "$urgency" "$timeout_ms" "antigravity"; then
    printf 'sent\n'
    [[ -n "${AGY_LAST_NOTIFY_ARGV:-}" ]] && printf 'argv: %s\n' "$AGY_LAST_NOTIFY_ARGV"
    return "$AGY_EXIT_OK"
  else
    printf 'FAILED\n'
    return "$AGY_EXIT_PROBLEM"
  fi
}

agy_main() {
  local cmd="${1:-}"
  case "$cmd" in
    check) shift; agy_cmd_check "$@" ;;
    update) shift; agy_cmd_update "$@" ;;
    notify-test) shift; agy_cmd_notify_test "$@" ;;
    --version) printf 'antigravity-updater %s\n' "$AGY_VERSION" ;;
    -h|--help|"")
      cat <<'EOF'
Usage: antigravity-update.sh <check|update|notify-test> [args...]
EOF
      [[ -n "$cmd" ]] && return 0 || return 2 ;;
    *) printf 'unknown command: %s\n' "$cmd" >&2; return 2 ;;
  esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  agy_main "$@"
fi
