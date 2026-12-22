#!/bin/sh
# Install biff — UNIX-style team communication for Claude Code.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/<SHA>/install.sh | sh
#   curl -fsSL .../install.sh | sh -s -- --no-plugin   # CLI only, skip the plugin
set -eu

usage() {
  cat <<'EOF'
install.sh — install Biff and selected local integrations

Usage:
  curl -fsSL .../install.sh | sh                    # install for every detected host
  curl -fsSL .../install.sh | sh -s -- --no-plugin  # install CLI only
  curl -fsSL .../install.sh | BIFF_NO_PLUGIN=1 sh   # install CLI only (env)

Options:
  --plugins LIST      Comma-separated claude,devin,pi,opencode or none.
                      Omit to detect all eligible hosts on each run.
  --no-plugin         Legacy spelling for --plugins none.
  --devin-scope NAME  Local by default. Cloud requires explicit policy approval.
  --dry-run           Show the bootstrap plan without installing anything.
  --non-interactive   Do not prompt during installation.
  -h, --help    Show this help and exit.

Environment:
  BIFF_PLUGINS       Plugin list when --plugins is absent.
  BIFF_NO_PLUGIN=1   Same effect as --no-plugin (only the literal 1 is honored).
EOF
}

# --- Argument parsing (before any work) ---

invalid() { printf 'install.sh: %s\n' "$1" >&2; exit 2; }
PLUGINS=''
DEVIN_SCOPE=''
LEGACY=0
DRY_RUN=0
NONINTERACTIVE=0
if [ "${BIFF_PLUGINS+x}" = x ]; then
  use_env=1
  for option in "$@"; do
    case "$option" in --plugins|--plugins=*|--no-plugin) use_env=0 ;; esac
  done
  if [ "$use_env" = 1 ]; then set -- "$@" --plugins "$BIFF_PLUGINS"; fi
fi
while [ "$#" -gt 0 ]; do
  arg=$1
  shift
  case "$arg" in
    --devin-scope|--devin-scope=*)
      [ -z "$DEVIN_SCOPE" ] || invalid 'Specify --devin-scope only once'
      if [ "$arg" = --devin-scope ]; then
        [ "$#" -gt 0 ] || invalid 'Expected a Devin scope'
        DEVIN_SCOPE=$1
        shift
      else
        DEVIN_SCOPE=${arg#--devin-scope=}
      fi
      case "$DEVIN_SCOPE" in local|cloud) ;; *) invalid 'Expected local or cloud' ;; esac ;;
    --plugins|--plugins=*)
      [ -z "$PLUGINS" ] || invalid 'Specify --plugins only once'
      if [ "$arg" = --plugins ]; then
        [ "$#" -gt 0 ] || invalid 'Expected a plugin list'
        PLUGINS=$1
        shift
      else
        PLUGINS=${arg#--plugins=}
      fi
      case "$PLUGINS" in
        none) ;;
        ''|,*|*,|*,,*) invalid 'Expected a nonempty plugin list' ;;
        *)
          remaining=$PLUGINS,
          seen=,
          while [ -n "$remaining" ]; do
            name=${remaining%%,*}
            remaining=${remaining#*,}
            case "$name" in
              claude|devin|pi|opencode) ;;
              *) invalid "Unknown plugin: $name" ;;
            esac
            case "$seen" in *",$name,"*) invalid "Duplicate plugin: $name" ;; esac
            seen=$seen$name,
          done ;;
      esac ;;
    --no-plugin) LEGACY=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --non-interactive) NONINTERACTIVE=1 ;;
    -h|--help)   usage; exit 0 ;;
    *)           printf 'install.sh: unknown option: %s\n' "$arg" >&2; usage >&2; exit 2 ;;
  esac
done

if [ "${BIFF_NO_PLUGIN:-}" = 1 ] || [ "$LEGACY" = 1 ]; then
  case "$PLUGINS" in ''|none) PLUGINS=none ;; *) invalid 'Conflicting plugin selections' ;; esac
  printf '%s\n' 'Use --plugins none for a CLI-only install.' >&2
fi

# --- Colors (disabled when not a terminal) ---
if [ -n "$DEVIN_SCOPE" ]; then
  case ",$PLUGINS," in *,devin,*) ;; *) invalid 'Select devin explicitly to set its scope' ;; esac
fi
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  BOLD='\033[1m' GREEN='\033[32m' YELLOW='\033[33m' NC='\033[0m'
else
  BOLD='' GREEN='' YELLOW='' NC=''
fi

info() { printf '%b▶%b %s\n' "$BOLD" "$NC" "$1"; }
ok()   { printf '  %b✓%b %s\n' "$GREEN" "$NC" "$1"; }
warn() { printf '  %b!%b %s\n' "$YELLOW" "$NC" "$1"; }
fail() { printf '  %b✗%b %s\n' "$YELLOW" "$NC" "$1"; exit 1; }

VERSION="1.29.0"
MARKETPLACE_REPO="https://github.com/punt-labs/claude-plugins.git"
MARKETPLACE_NAME="punt-labs"
PLUGIN_NAME="biff"
PACKAGE="punt-biff"
BINARY="biff"

set --
if [ -n "$PLUGINS" ]; then set -- "$@" --plugins "$PLUGINS"; fi
if [ -n "$DEVIN_SCOPE" ]; then set -- "$@" --devin-scope "$DEVIN_SCOPE"; fi
if [ "$NONINTERACTIVE" = 1 ]; then set -- "$@" --non-interactive; fi
if [ "$DRY_RUN" = 1 ]; then
  if [ -n "$PLUGINS" ]; then info "Requested plugins: $PLUGINS"; fi
  if command -v biff >/dev/null 2>&1 && HELP=$(NO_COLOR=1 biff install --help </dev/null); then
    case "$HELP" in *--plugins*)
      case "$DEVIN_SCOPE:$HELP" in
        :*|*:*--devin-scope*) exec biff install "$@" --dry-run </dev/null ;;
      esac ;;
    esac
  fi
  info "Biff $VERSION · plugins: ${PLUGINS:-all detected}"
  info 'Dry run: no changes. Host eligibility requires a compatible installed CLI.'
  exit 0
fi
if [ "$NONINTERACTIVE" = 1 ]; then
  export GIT_TERMINAL_PROMPT=0 UV_NO_PROGRESS=1
fi

# --- Step 2: uv ---

info "Biff $VERSION · CLI and daemon"

if command -v uv >/dev/null 2>&1; then
  ok "uv already installed"
else
  info "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  if [ -f "$HOME/.local/bin/env" ]; then
    # shellcheck source=/dev/null
    . "$HOME/.local/bin/env"
  elif [ -f "$HOME/.cargo/env" ]; then
    # shellcheck source=/dev/null
    . "$HOME/.cargo/env"
  fi
  export PATH="$HOME/.local/bin:$PATH"
  if ! command -v uv >/dev/null 2>&1; then
    fail "uv install succeeded but 'uv' not found on PATH. Restart your shell and re-run."
  fi
  ok "uv installed"
fi

# --- Step 3: Python 3.13+ ---

info "Checking Python..."

PYTHON_FLAG=""
HAVE_PYTHON=0
if command -v python3 >/dev/null 2>&1; then
  PY_MAJOR=$(python3 -c 'import sys; print(sys.version_info.major)')
  PY_MINOR=$(python3 -c 'import sys; print(sys.version_info.minor)')
  if [ "$PY_MAJOR" -gt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -ge 13 ]; }; then
    ok "Python ${PY_MAJOR}.${PY_MINOR}"
    HAVE_PYTHON=1
  fi
fi

if [ "$HAVE_PYTHON" = "0" ]; then
  info "Installing Python 3.13 via uv..."
  uv python install 3.13 || fail "Failed to install Python 3.13"
  ok "Python 3.13 (uv-managed)"
  PYTHON_FLAG="--python 3.13"
fi

# --- Step 4: Install biff CLI ---

BIN_DIR=$(uv tool dir --bin) || fail 'Cannot locate uv tool executables'
case "$BIN_DIR" in /*) ;; *) fail 'Expected an absolute uv tool directory' ;; esac
BINARY=$BIN_DIR/biff
if [ -x "$BINARY" ] && uv tool list </dev/null | grep -Fxq "$PACKAGE v$VERSION"; then
  ok "$PACKAGE==$VERSION already installed"
else
  info "Installing $PACKAGE..."
  # shellcheck disable=SC2086
  uv tool install --force $PYTHON_FLAG "$PACKAGE==$VERSION" || fail "Failed to install $PACKAGE==$VERSION"
  ok "$PACKAGE installed"
fi
[ -x "$BINARY" ] || fail "No executable at $BINARY"
info "Using $BINARY"
HELP=$(NO_COLOR=1 "$BINARY" install --help </dev/null) || fail 'The installed CLI could not start'
case "$HELP" in
  *--plugins*)
    # The CLI runs doctor inside the transaction, before it commits. A second
    # invocation would test the caller's repository and already excluded hosts.
    "$BINARY" install "$@" </dev/null || fail 'Biff installation failed; see the preceding diagnostic.'
    ok 'Biff installation verified.'
    exit 0 ;;
esac

# Older published wheels have only the original CLI and Claude integration.
case "$PLUGINS" in
  none) SKIP_PLUGIN=1 ;;
  ''|claude) SKIP_PLUGIN=0 ;;
  *) fail "Biff $VERSION does not support selecting these integrations" ;;
esac
if ! command -v claude >/dev/null 2>&1 || ! command -v git >/dev/null 2>&1; then
  [ "$PLUGINS" != claude ] || fail 'Claude Code and git are required'
  SKIP_PLUGIN=1
fi

# --- Home directories (FS-8; biff install creates the same set) ---

for dir in "" active current logs sessions unread; do
  path="$HOME/.punt-labs/biff${dir:+/$dir}"
  [ -L "$path" ] && fail "Refusing symlinked biff home entry $path"
  mkdir -p "$path"
  chmod 700 "$path"
done

# --- biffd service (biff install does the same) ---

# >>> biffd service
# Exit 3 means this host has no usable service manager (a container): a note.
# Exit 4 means the service is installed and biffd is still starting: also a note.
# Any other failure is real, so it fails the script after the plugin step ran.
# A pinned release without the command is skipped, not failed.
SERVICE_STATUS=0
PROBE_STATUS=0
PROBE_ERR=$("$BINARY" daemon install --help < /dev/null 2>&1 > /dev/null) || PROBE_STATUS=$?
if [ "$PROBE_STATUS" = "0" ]; then
  info "Installing the biffd service..."
  "$BINARY" daemon install < /dev/null || SERVICE_STATUS=$?
  case "$SERVICE_STATUS" in
    0) ok "biffd service installed" ;;
    3) warn "no service manager here; biffd is not supervised (start it: biff daemon serve)" ;;
    4) warn "biffd service installed and still starting; see: biff daemon status" ;;
    *) warn "biffd service not installed (see: biff daemon status, biff doctor)" ;;
  esac
else
  case "$PROBE_ERR" in
    *"No such command"*)
      warn "this biff release has no 'daemon install'; the biffd service is skipped" ;;
    *)
      # The CLI itself failed to start: that is not an old release.
      SERVICE_STATUS=$PROBE_STATUS
      warn "biff failed to start, so the biffd service was not installed: $PROBE_ERR" ;;
  esac
fi
# <<< biffd service

# --- Steps 4-6: Claude Code plugin (skipped in CLI-only mode) ---

if [ "$SKIP_PLUGIN" = "0" ]; then
  if "$BINARY" proxy-profile --help </dev/null >/dev/null 2>&1; then
    "$BINARY" proxy-profile install </dev/null || fail 'Biff profile registration failed'
  fi
  # --- Step 4: Register marketplace ---

  info "Registering Punt Labs marketplace..."

  if claude plugin marketplace list < /dev/null 2>/dev/null | grep -q "$MARKETPLACE_NAME"; then
    ok "marketplace already registered"
    claude plugin marketplace update "$MARKETPLACE_NAME" < /dev/null 2>/dev/null || true
  else
    claude plugin marketplace add "$MARKETPLACE_REPO" < /dev/null || fail "Failed to register marketplace"
    ok "marketplace registered"
  fi

  # --- Step 6: Install plugin ---

  info "Installing $PLUGIN_NAME plugin..."

  if ! claude plugin install "${PLUGIN_NAME}@${MARKETPLACE_NAME}" < /dev/null; then
    fail "Failed to install $PLUGIN_NAME"
  fi
  if ! claude plugin list < /dev/null 2>/dev/null | grep -q "$PLUGIN_NAME@$MARKETPLACE_NAME"; then
    fail "$PLUGIN_NAME install reported success but plugin not found"
  fi
  ok "$PLUGIN_NAME plugin installed"

fi

# --- Step 7: Verify ---

info "Verifying installation..."
printf '\n'
doctor_status=0
report=$("$BINARY" doctor </dev/null) || doctor_status=$?
printf '%s\n' "$report"
# The 1.28.1 doctor always requires the plugin, even on a CLI-only machine.
# Accept exactly its single missing-plugin failure, never a second error.
if [ "$doctor_status" != 0 ]; then
  if [ "$SKIP_PLUGIN:$doctor_status" = 1:1 ] &&
     printf '%s\n' "$report" | grep -Fxq '  ✗ Plugin: not installed (run: biff install)' &&
     [ "$(printf '%s\n' "$report" | tail -n 1)" = '1 required check(s) failed.' ]; then
    warn 'The legacy doctor requires Claude even though CLI-only was selected.'
  else
    fail 'Biff doctor failed; run biff doctor for recovery.'
  fi
fi
printf '\n'

# >>> service verdict
# A real service failure fails the script, after the plugin and doctor ran.
case "$SERVICE_STATUS" in
  0|3|4) ;;
  *) fail "The biffd service was not installed; fix it with: biff daemon install" ;;
esac
# <<< service verdict

# --- Done ---

if [ "$SKIP_PLUGIN" = "1" ]; then
  printf '%b%bbiff CLI is ready!%b\n\n' "$GREEN" "$BOLD" "$NC"
  printf 'The biff CLI and MCP server are installed. Next steps:\n'
  printf '  biff doctor   # re-check installation health\n'
  printf '  biff install  # register the Claude Code plugin (machine scope)\n'
  printf '  biff enable   # enable biff in this checkout only\n'
  printf '  biff enable --scope project   # enable biff for the team: shared marker, CI workflow, and this clone'\''s git hooks\n'
  printf '  biff daemon status  # check the local MCP and command service\n\n'
  printf 'To add the Claude Code plugin later:\n'
  printf '  claude plugin marketplace add %s\n' "$MARKETPLACE_REPO"
  printf '  claude plugin install %s@%s\n\n' "$PLUGIN_NAME" "$MARKETPLACE_NAME"
else
  printf '%b%b%s is ready!%b\n\n' "$GREEN" "$BOLD" "$PLUGIN_NAME" "$NC"
  printf 'Restart Claude Code twice to activate:\n'
  printf '  First restart  → SessionStart hook runs setup\n'
  printf '  Second restart → slash commands active (/who, /write, etc.)\n\n'
fi
