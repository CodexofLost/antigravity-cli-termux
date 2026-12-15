#!/usr/bin/env bash
# Antigravity CLI Termux Standalone Binary Builder
# Fetches the official android_arm64 binary and compiles the Termux wrapper + stat fix.
set -Eeuo pipefail

# Enforce execution from the script's directory root
cd "$(dirname "$0")"

# Configuration and defaults
MANIFEST_URL="https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/android_arm64.json"

# Color definitions
if [[ -t 1 ]]; then
  DIM="\033[2m"
  GREEN="\033[32m"
  RED="\033[31m"
  CYAN="\033[36m"
  RESET="\033[0m"
else
  DIM="" GREEN="" RED="" CYAN="" RESET=""
fi

# Logging helpers
info()    { printf '%b\n' " ${CYAN}[..]${RESET} ${DIM}$*${RESET}"; }
ok()      { printf '%b\n' " ${GREEN}[OK]${RESET} $*"; }
error()   { printf '%b\n' " ${RED}[ERR]${RESET} $*" >&2; }
die()     { error "$*"; exit 1; }

# Help and usage
show_help() {
  cat <<EOF
Usage: $(basename "$0") [path_to_upstream_antigravity]

Compiles the native C bootstrapper and packages the official android_arm64 binary.

Arguments:
  [path_to_upstream_antigravity]   Optional. Path to a local raw arm64 binary.
                                   If omitted, fetches the latest upstream binary automatically.

Environment:
  AGY_VERSION                      Version to embed when building from a local binary.
                                   Required if that binary cannot run on this host.

Requirements:
  - curl, jq, tar
  - native aarch64 Termux clang, or \$ANDROID_NDK_HOME with an aarch64 Android clang
EOF
}

# Check for help flag
if [[ "${1:-}" = "-h" || "${1:-}" = "--help" ]]; then
  show_help
  exit 0
fi

# Cleanup Hook
cleanup() {
  if [[ -d "staging" ]]; then
    info "Cleaning up staging directory..."
    rm -rf staging
  fi
}
trap cleanup EXIT

# Prerequisite checks
check_prereqs() {
  info "Checking build prerequisites..."
  local missing=()
  for cmd in curl jq tar; do
    if ! command -v "$cmd" &>/dev/null; then
      missing+=("$cmd")
    fi
  done
  if [[ ${#missing[@]} -gt 0 ]]; then
    die "Missing required command-line utilities: ${missing[*]}"
  fi
}

# Compiler detection
detect_compiler() {
  if [[ -n "${CC:-}" ]] && command -v "$CC" &>/dev/null; then
    echo "$CC"
    return 0
  fi

  if [[ -n "${ANDROID_NDK_HOME:-}" && -d "$ANDROID_NDK_HOME/toolchains/llvm/prebuilt" ]]; then
    local ndk_clang="" best_api=999999 candidate base api
    while IFS= read -r -d '' candidate; do
      [[ -x "$candidate" ]] || continue
      base="${candidate##*/}"
      if [[ "$base" =~ ^aarch64-linux-android([0-9]+)-clang$ ]]; then
        api=$((10#${BASH_REMATCH[1]}))
        if (( api >= 24 && api < best_api )); then
          best_api="$api"
          ndk_clang="$candidate"
        fi
      fi
    done < <(find "$ANDROID_NDK_HOME/toolchains/llvm/prebuilt" -name "aarch64-linux-android*-clang" -print0 2>/dev/null)
    if [[ -n "$ndk_clang" ]]; then
      echo "$ndk_clang"
      return 0
    fi
  fi

  local machine_arch
  local termux_prefix
  machine_arch="$(uname -m)"
  termux_prefix="${PREFIX:-/data/data/com.termux/files/usr}"

  if [[ "$machine_arch" == "aarch64" && -x "$termux_prefix/bin/clang" ]]; then
    echo "$termux_prefix/bin/clang"
    return 0
  fi

  return 1
}

# Main builder logic
check_prereqs

# Detect C compiler
local_cc=""
if ! local_cc=$(detect_compiler); then
  die "No supported aarch64 C compiler found. Install Termux clang on aarch64, or set ANDROID_NDK_HOME with an aarch64 Android clang."
fi
info "Selected C compiler: $local_cc"

# Create directories
mkdir -p staging bin

UPSTREAM_BIN=""
using_local_upstream=0

if [[ $# -gt 0 ]]; then
  using_local_upstream=1
  UPSTREAM_BIN="$1"
  if [[ ! -f "$UPSTREAM_BIN" ]]; then
    die "Specified upstream binary not found: $UPSTREAM_BIN"
  fi
  info "Using local upstream binary: $UPSTREAM_BIN"
else
  info "Querying latest official version..."
  manifest=$(curl -fsSL "$MANIFEST_URL")
  if [[ -z "$manifest" ]]; then
    die "Failed to query manifest from $MANIFEST_URL"
  fi
  
  latest_version=$(echo "$manifest" | jq -r .version)
  download_url=$(echo "$manifest" | jq -r .url)
  if [[ -z "$latest_version" || "$latest_version" == "null" ]]; then
    die "Manifest did not include a valid version."
  fi
  if [[ -z "$download_url" || "$download_url" == "null" ]]; then
    die "Manifest did not include a valid download URL."
  fi
  
  info "Latest official version found: v$latest_version"
  info "Downloading upstream dynamic binary..."
  if ! curl -fsSL -o staging/agy.tar.gz "$download_url"; then
    die "Failed to download upstream binary from $download_url"
  fi
  
  info "Extracting upstream dynamic binary..."
  if ! tar -xzf staging/agy.tar.gz -C staging/; then
    die "Failed to extract upstream binary."
  fi
  
  if [[ -f "staging/antigravity" ]]; then
    UPSTREAM_BIN="staging/antigravity"
  elif [[ -f "staging/agy" ]]; then
    UPSTREAM_BIN="staging/agy"
  else
    die "Could not find extracted binary in staging/"
  fi
fi

# Determine build version for compilation macro
latest_version="${latest_version:-}"

# Prefer an explicit version supplied by the caller.
if [[ -n "${AGY_VERSION:-}" ]]; then
  latest_version="${AGY_VERSION#v}"
fi

# For local binaries, try executing the artifact itself to read the version.
if [[ -z "$latest_version" && "$using_local_upstream" -eq 1 ]]; then
  if [[ -f "$UPSTREAM_BIN" && -x "$UPSTREAM_BIN" ]]; then
    if bin_version=$("$UPSTREAM_BIN" --version 2>/dev/null); then
      if [[ "$bin_version" =~ v?([0-9]+\.[0-9]+\.[0-9]+([-.+_A-Za-z0-9]*)?) ]]; then
        latest_version="${BASH_REMATCH[1]}"
      fi
    fi
  fi
fi

# Local builds must not be stamped with an unrelated live release version.
if [[ -z "$latest_version" && "$using_local_upstream" -eq 1 ]]; then
  die "Could not determine version for local upstream binary. Set AGY_VERSION to the supplied binary's release version."
fi

# Ensure leading 'v' is stripped if present
latest_version="${latest_version#v}"

info "Resolved build version: v$latest_version"

# Install the official native android_arm64 payload as bin/agy.bin.
info "Staging native android_arm64 binary as bin/agy.bin..."
cp "$UPSTREAM_BIN" bin/agy.bin
chmod 0755 bin/agy.bin
ok "Native binary staged: bin/agy.bin"

# Compile the native Termux C bootstrapper.
info "Compiling native Termux C bootstrapper..."
REPO_NAME="${AGY_REPO:-CodexofLost/antigravity-cli-termux}"
if ! "$local_cc" -std=gnu11 -O2 -Wall -Wextra -DAGY_TERMUX_VERSION="\"$latest_version\"" -DAGY_GITHUB_REPO="\"$REPO_NAME\"" -o bin/agy lib/agy_helper.c; then
  die "Compilation of lib/agy_helper.c failed."
fi

chmod +x bin/agy
ok "Native Termux bootstrapper compiled successfully."

# Compile the native Termux stat fix preload library.
info "Compiling native Termux stat fix preload library..."
if ! "$local_cc" -std=gnu11 -O2 -Wall -Wextra -fPIC -shared -o bin/libtermux-stat-fix.so lib/termux_stat_fix.c -ldl; then
  die "Compilation of lib/termux_stat_fix.c failed."
fi
ok "Native Termux stat fix preload library compiled successfully: bin/libtermux-stat-fix.so"

if [[ -n "${TERMUX_VERSION:-}" ]]; then
  info "Validating built Termux binary with --help..."
  if ! bin/agy --help >/dev/null; then
    die "Built Termux binary failed to execute with --help."
  fi
  ok "Built Termux binary executed successfully."
fi
