# Project Context: antigravity-cli-termux

## Overview
- **Repository:** `CodexofLost/antigravity-cli-termux` (Standalone Root Repository)
- **Upstream Engine:** Google Antigravity CLI (official manifest pipeline)
- **Target Environment:** Native Android Termux (`android-aarch64` / Bionic)
- **Core Goal:** Provide a streamlined, zero-`glibc` Termux enhancement wrapper around Google's official `android_arm64` Antigravity CLI binary—adding Termux storage Git ownership fixes, PTY `Ctrl+Z` / subreaper MCP supervision, shebang bridging, DNS/CA setup, and transactional updates.

## Upstream Synchronization Architecture
- **Direct Google Manifest Tracking:**
  - Google distributes new native Android Bionic releases via an authenticated Cloud Run JSON manifest (`android_arm64.json`).
  - `.github/scripts/check-version.sh` detects new upstream versions directly from Google's manifest and triggers automated build and release publishing on GitHub Actions.
- **Autonomous Inlined Build Pipeline:**
  - `.github/workflows/auto-sync-release.yml` builds directly from `CodexofLost/dev` with fully inlined containerized Termux testing (`termux-run.yml`).
  - 100% self-contained: zero external repository dependencies.

## Architecture & Components

### 1. Native Packaging Builder (`build.sh`)
- Downloads the official `android_arm64` Bionic binary from `android_arm64.json` (no `glibc`, VA39 opcode patching, or `patchelf` needed) and stages it as `bin/agy.bin`.
- Compiles `lib/agy_helper.c` -> `bin/agy` (passing `-DAGY_GITHUB_REPO="CodexofLost/antigravity-cli-termux"`).
- Compiles `lib/termux_stat_fix.c` -> `bin/libtermux-stat-fix.so`.

### 2. Native Termux C Bootstrapper (`lib/agy_helper.c`)
- Compiles via `$PREFIX/bin/clang` (or Android NDK clang) to `bin/agy`.
- **Runtime Environment Isolation & Direct Execution:**
  - Unsets inherited `LD_PRELOAD` and `LD_LIBRARY_PATH` before launching `agy.bin` directly via `execv` with `argv[0] = "agy"` (preserving `/proc/self/exe` = `agy.bin` for Go daemonization and `plugin-cli` shims).
  - Sets `SSL_CERT_FILE=$PREFIX/etc/tls/cert.pem` and `GODEBUG=netdns=cgo`.
  - Configures `NODE_EXTRA_CA_CERTS=$PREFIX/etc/tls/cert.pem` for Node.js MCP server TLS verification.
  - Ensures `TMPDIR=$PREFIX/tmp` and `XDG_RUNTIME_DIR=$PREFIX/tmp` exist with permissions `0700` (avoiding Android system `/tmp` 0771 permission denials, FUSE socket bind failures, and 108-byte sockaddr_un path overflows).
  - Explicitly injects `ANTIGRAVITY_AGENTAPI_EXE=$PREFIX/bin/agy`.
  - Automatically installs and maintains `$PREFIX/bin/agentapi`, self-heals corrupted `~/.gemini/antigravity-cli/bin/agentapi` shims, sets `ANTIGRAVITY_DISABLE_EMBEDDED_RIPGREP=true` (if unset) to disable extracting the embedded GRTE `ripgrep` binary, and relies on native Termux `ripgrep` (`$PREFIX/bin/rg`) via `$PATH` for NEON-accelerated Bionic code search.
  - Automatically builds, installs, and injects `libtermux-stat-fix.so` into `termux-shell` and `termux-shell-env`, intercepting `fstatat`/`stat`/`lstat`/`statx` for `/storage/emulated` (including trailing slash paths) with strict POSIX compliance to completely eliminate Git 2.35+ `fatal: detected dubious ownership` failures across Android shared storage (`/storage/emulated/0`).
  - Sets `GIT_DISCOVERY_ACROSS_FILESYSTEM=1` to allow git discovery across Android shared storage (`/storage/emulated/0`) FUSE mount boundaries.
  - Sets `BROWSER=termux-open-url` (if unset) for native Android browser launch in OAuth authentication.
  - Guarantees UTF-8 locale (`LANG=en_US.UTF-8` fallback).
  - Automatically bootstraps Termux storage symlink hierarchy (`$HOME/storage/shared -> /storage/emulated/0`) on startup if accessible, or emits a friendly one-line permission notice if ungranted.
  - Dynamically synchronizes active Android system DNS properties (`net.dns1`, `net.dns2`) into `$PREFIX/etc/resolv.conf`, falling back to public nameservers (`1.1.1.1`, `8.8.8.8`) when properties are absent or on captive portals.
  - Verifies presence of `$PREFIX/etc/hosts`, automatically writing `localhost` and `ip6-localhost` mappings if missing.
  - Validates native Termux environment across interactive GUI, subshell, `tmux`, and OpenSSH (`sshd`) sessions without crashing.
- **Process Group, Subreaper & Zombie Supervision:**
  - Designates bootstrapper as subreaper via `prctl(PR_SET_CHILD_SUBREAPER, 1)` to adopt and reap orphaned grandchildren (such as JVM `maven-tools-mcp.jar` or background Node.js processes).
  - Establishes a dedicated process group (`setpgid(0, 0)`) and safely preserves interactive foreground terminal ownership (`tcsetpgrp`).
  - Sets `prctl(PR_SET_PDEATHSIG, SIGTERM)` on child engine to ensure clean teardown if parent terminates.
  - In interactive TTY sessions, utilizes a transparent `forkpty` proxy to intercept `Ctrl+Z` (`0x1A` and Kitty `\x1b[122;5u` / `\x1b[26u`) and drive Antigravity's native double-`Ctrl+C` (`\x03`) exit flow via non-blocking `50ms`-spaced `\x03` pulses (up to 4 total) while the child PTY slave remains out of canonical mode (`(slave_t.c_lflag & ICANON) == 0`). Guarding by `ICANON` prevents leaking `\x03` into a parent shell after shutdown and avoids `/exit` colliding with existing draft text, mid-line cursors, multi-line prompts, Vim modes, or active UI modals, while preserving graceful `0` exits. Includes a `2s` `SIGTERM` / `2.5s` `SIGKILL` fallback watchdog to guarantee exit responsiveness.
  - Non-blocking `waitpid(-1, &status, WNOHANG)` and subreaper supervision harvest any orphaned MCP processes, while transparently synchronizing terminal resize (`SIGWINCH` / `TIOCSWINSZ`) and restoring canonical terminal attributes (`TCSAFLUSH`, `\r\033[2K\033[J`, Kitty keyboard protocol reset). Non-interactive invocations automatically bypass the PTY proxy.
- **Subshell Shebang Execution Bridge & Non-Interactive Environment:**
  - Automatically manages `$PREFIX/libexec/agy/termux-shell` (executable `0755`) and `$PREFIX/libexec/agy/termux-shell-env`.
  - Sets `SHELL=$PREFIX/libexec/agy/termux-shell`, `BASH_ENV=$PREFIX/libexec/agy/termux-shell-env`, `ENV=$PREFIX/libexec/agy/termux-shell-env`, and `AGY_REAL_SHELL` to the user's real shell (bash/zsh).
  - Ensures all child shells (interactive and non-interactive `bash -c` / `sh -c`), subagents, and MCP background processes inherit Bionic's `libtermux-exec.so` and `libtermux-stat-fix.so`, `ANTIGRAVITY_AGENTAPI_EXE`, `TMPDIR`, and `XDG_RUNTIME_DIR`, preventing `bad interpreter` errors on shebangs, non-terminating `agentapi` function calls, and ensuring seamless Git execution across shared storage.
- **Resilient Transactional Self-Update & Semantic Versioning:**
  - Configurable repository targeting: uses `CodexofLost/antigravity-cli-termux` by default, with dynamic runtime override via `AGY_UPDATE_REPO` (validated against shell metacharacters to prevent injection).
  - Resilient network fetching: bounded curl downloads with `--connect-timeout 15 --max-time 300 --retry 3 --retry-delay 2`.
  - Pre-extraction archive integrity validation via `tar -tzf` and optional SHA256 checksum verification (`.sha256`).
  - Guaranteed ext4 staging (`$install_dir/../tmp`) preventing Android shared storage `noexec` execution check failures.
  - In-place atomic zero-copy `mv` replacements saving 400MB of flash writes per update.
  - Startup update check automatically re-execs `execv(exec_path, argv)` so newly installed bootstrapper features activate immediately.
  - Intercepts `agy update` (and startup checks) to stage and replace `agy`, `agy.bin`, and `libtermux-stat-fix.so` with rollback safety.

### 3. Self-Healing Installer (`install.sh`)
- Enforces native Termux validation (rejects PRoot).
- `ensure_dependencies()` automatically checks and installs required Termux packages: `curl`, `tar`, `coreutils`, `ca-certificates`, `resolv-conf`, `termux-exec`, `termux-tools`, `ripgrep`, `git` via `pkg` (zero `glibc` packages required).
- Auto-generates fallback `resolv.conf` and `hosts` if not present.
- Ensures `$PREFIX/tmp` exists with secure `0700` permissions.
- Installs twin binaries (`agy`, `agy.bin`), `libtermux-stat-fix.so`, and `agentapi` CLI bridge to `$PREFIX/bin/`, and cleans up legacy `agy.va39` after verification.

### 4. CI/CD & Automation (`.github/workflows/`)
- `auto-sync-release.yml`: 6-hour cron check directly against Google Cloud Run release manifest (`android_arm64.json`).
- Autonomous pipeline builds directly from `CodexofLost/dev` without auto-merging upstream port.
- Cross-compilation & automated building.
- Containerized Termux smoke testing (`termux-run.yml`, including `repair_pacman_local_db` deduplication for broken upstream base-image local DB entries) and native fixture testing (`.github/scripts/launcher-test.py` in `pr-check.yml`).
- Attested GitHub Release creation via Sigstore.
