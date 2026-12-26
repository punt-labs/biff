#!/bin/sh
# Install biff — UNIX-style team communication for Claude Code.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/punt-labs/biff/<SHA>/install.sh | sh
#   curl -fsSL .../install.sh | sh -s -- --no-plugin   # CLI only, skip the plugin
set -eu
# Prevent a group-writable bin directory without relaxing a stricter user mask.
umask go-w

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
  --non-interactive   Disable Git prompts.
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

VERSION="1.32.1"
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
if [ "$NONINTERACTIVE" = 1 ]; then export GIT_TERMINAL_PROMPT=0; fi
export UV_NO_PROGRESS=1

# --- Step 2: uv ---

info "Biff $VERSION · CLI and daemon"

quiet() {
  log=$("$@" </dev/null 2>&1) || {
    printf '%s\n' "$log" | tail -n 8 >&2
    return 1
  }
}

check_dir() {
  case "$1" in
    *:*|*/../*|*/..|*[[:cntrl:]]*) fail 'Unsafe executable directory' ;;
    /*) ;;
    *) fail 'Expected an absolute directory' ;;
  esac
}

# Never evaluate a downloaded fragment or source a user bin directory's env file.
check_dir "${HOME:-}"
UV=$(command -v uv || :)
if [ -z "$UV" ]; then
  for dir in "${UV_INSTALL_DIR:-}" "${XDG_BIN_HOME:-}" "$HOME/.local/bin" "$HOME/.cargo/bin"; do
    case "$dir" in /*) ;; *) continue ;; esac
    if [ -f "$dir/uv" ] && [ -x "$dir/uv" ]; then UV=$dir/uv; break; fi
  done
fi
if [ -z "$UV" ]; then
  info 'Installing uv...'
  installer=$(curl --disable --proto '=https' --tlsv1.2 --proto-redir '=https' -fsSL https://astral.sh/uv/install.sh </dev/null) || fail 'Cannot download uv installer'
  UV=$HOME/.local/bin/uv
  UV_UNMANAGED_INSTALL=${UV%/*} UV_NO_MODIFY_PATH=1 quiet sh -c "$installer" || fail 'Failed to install uv'
  unset installer
fi
check_dir "${UV%/*}"
[ -x "$UV" ] || fail "No executable at $UV"

uv() { "$UV" "$@" </dev/null; }

# --- Step 4: Install biff CLI ---

BIN_DIR=$(uv tool dir --bin) || fail 'Cannot locate uv tool executables'
check_dir "$BIN_DIR"
BINARY=$BIN_DIR/biff
# A tool linked to a source checkout reports the same version as the release,
# but lacks the plugin files that only the published package contains.
released() {
  uv tool list --show-version-specifiers </dev/null 2>/dev/null |
    grep -Fxq "$PACKAGE v$VERSION [required: ==$VERSION]"
}
if [ -x "$BINARY" ] && released; then
  ok "$PACKAGE==$VERSION already installed"
else
  # uv finds or downloads the requested interpreter, even without system Python.
  PYTHON_FLAG=''
  if ! python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 13))' </dev/null 2>/dev/null; then
    PYTHON_FLAG='--python 3.13'
  fi
  info "Installing $PACKAGE..."
  # shellcheck disable=SC2086
  quiet uv tool install --force $PYTHON_FLAG "$PACKAGE==$VERSION" || fail "Failed to install $PACKAGE==$VERSION"
  ok "$PACKAGE installed"
fi
[ -x "$BINARY" ] || fail "No executable at $BINARY"
# Append only: never replace the caller's git, shell or plugin hosts. Keep the
# same ordering in future shells, including when this script runs twice.
add_profile() {
  if [ -L "$1" ] || { [ -e "$1" ] && [ ! -f "$1" ]; }; then
    warn "Skipping non-regular shell profile: $1"
  elif ! grep -Fqx "$2" "$1" 2>/dev/null; then
    printf '\n%s\n' "$2" >> "$1" || fail "Cannot update $1"
  fi
}

persist_bin() {
  # Only persist user-local directories. Quote the literal path in startup files.
  case "$1" in "$HOME"/*) ;; *) warn "Outside home; leaving shell profiles unchanged for $1"; return ;; esac
  case "$1" in *"'"*|*\\*) warn "Cannot quote $1 in shell profiles"; return ;; esac
  line="case \":\$PATH:\" in *':$1:'*) ;; *) export PATH=\"\${PATH:+\$PATH:}\"'$1' ;; esac"
  case "${SHELL##*/}" in
    bash)
      add_profile "$HOME/.bashrc" "$line"
      for profile in .bash_profile .bash_login .profile; do
        if [ -f "$HOME/$profile" ]; then add_profile "$HOME/$profile" "$line"; return; fi
      done
      add_profile "$HOME/.profile" "$line" ;;
    zsh) add_profile "$HOME/.zshrc" "$line" ;;
    fish)
      mkdir -p "$HOME/.config/fish/conf.d"
      add_profile "$HOME/.config/fish/conf.d/biff.fish" "fish_add_path --append --path '$1'" ;;
    *) add_profile "$HOME/.profile" "$line" ;;
  esac
}
add_bin() {
  case ":$PATH:" in *":$1:"*) return ;; esac
  persist_bin "$1"
  export PATH="${PATH:+$PATH:}$1"
}
SHELL=${SHELL:-/bin/sh}
add_bin "${UV%/*}"
add_bin "$BIN_DIR"
selected=$(command -v biff || :)
same_binary() {
  [ "$selected" = "$BINARY" ] && return 0
  command -v realpath >/dev/null 2>&1 || return 1
  active=$(realpath "$selected") && target=$(realpath "$BINARY") && [ "$active" = "$target" ]
}
if ! same_binary; then
  fail "PATH selects $selected instead of $BINARY. Keeping the existing command; no plugins changed."
fi
# The Linux proxy installer uses ~/.local/bin independently of uv's tool bin.
# Make it available during discovery, but only save it if a proxy is installed.
proxy_bin=$HOME/.local/bin
save_proxy_path=0
case ":$PATH:" in
  *":$proxy_bin:"*) ;;
  *)
    if [ "$PLUGINS" != none ] && ! command -v mcp-proxy >/dev/null 2>&1; then
      export PATH="$PATH:$proxy_bin"
      save_proxy_path=1
    fi ;;
esac
save_proxy_bin() {
  if [ "$save_proxy_path" = 1 ] && [ -x "$proxy_bin/mcp-proxy" ]; then
    persist_bin "$proxy_bin"
  fi
}
HELP=$(NO_COLOR=1 "$BINARY" install --help </dev/null) || fail 'The installed CLI could not start'
case "$HELP" in
  *--plugins*)
    # The CLI runs doctor inside the transaction, before it commits. A second
    # invocation would test the caller's repository and already excluded hosts.
    "$BINARY" install "$@" </dev/null || fail 'Biff installation failed; see the preceding diagnostic.'
    save_proxy_bin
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

save_proxy_bin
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
