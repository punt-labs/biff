#!/usr/bin/env bash
set -euo pipefail

# Prepare plugin for release: swap name to prod, remove -dev commands.
# The tagged commit has only prod artifacts; the marketplace cache clones
# from it.

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLUGIN_JSON="${REPO_ROOT}/plugin/.claude-plugin/plugin.json"
DEVIN_JSON="${REPO_ROOT}/plugins/devin/.devin-plugin/plugin.json"
PYPROJECT="${REPO_ROOT}/pyproject.toml"
COMMANDS_DIR="${REPO_ROOT}/plugin/commands"

# Discover commands once, including ignored files. Check find's exit status
# before relying on an empty result or touching any release input.
if [[ ! -d "$COMMANDS_DIR" || -L "$COMMANDS_DIR" ]]; then
  echo "Error: commands directory not found: $COMMANDS_DIR" >&2
  exit 1
fi

# Remember the clean starting commit, including on a resumed release.
base=$(git -C "$REPO_ROOT" rev-parse HEAD)
changes=$(git -C "$REPO_ROOT" status --porcelain -uno)
if [[ -n "$changes" ]]; then
  echo "Error: repository has uncommitted changes. Commit or stash before running $(basename "$0")." >&2
  exit 1
fi

# `status -uno` intentionally ignores unrelated files. Every input to the
# release itself must be tracked, including commands git rm will remove.
release_paths=("$PLUGIN_JSON" "$DEVIN_JSON" "$REPO_ROOT"/plugins/{pi,opencode}/{package,package-lock}.json)
inputs=("$PYPROJECT" "${release_paths[@]}")
dev_files=()
listing=$(mktemp)
trap 'rm -f -- "$listing"' EXIT
find "$COMMANDS_DIR" -name '*-dev.md' -print0 > "$listing"
while IFS= read -r -d '' f; do
  dev_files+=("$f")
  inputs+=("$f")
done < "$listing"
for path in "${inputs[@]}"; do
  if [[ ! -f "$path" || -L "$path" ]]; then
    echo "Error: expected a regular release file: $path" >&2
    exit 1
  fi
done
git -C "$REPO_ROOT" --literal-pathspecs ls-files --error-unmatch -- "${inputs[@]}" >/dev/null

# Devin installs the entire Git subdirectory. Reject omitted files and links
# before changing any release manifest.
untracked=$(git -C "$REPO_ROOT" ls-files --others --exclude-standard -- plugins/devin)
entries=$(git -C "$REPO_ROOT" ls-tree -r HEAD:plugins/devin)
if [[ -n "$untracked" ]] || grep -qvE '^100(644|755) blob ' <<< "$entries"; then
  echo 'Error: plugins/devin must contain only tracked regular files.' >&2
  exit 1
fi

# Swap plugin name from *-dev to prod
current_name="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["name"])' "$PLUGIN_JSON")"
prod_name="${current_name%-dev}"

if [[ "$current_name" == "$prod_name" ]]; then
  echo "Plugin name is already '${prod_name}' (no -dev suffix)" >&2
  exit 1
fi

echo "Swapping plugin name: ${current_name} → ${prod_name}"

# Phase 2 of punt release run bumps pyproject.toml on the release branch.
# Phase 4 calls this script before merging the release PR. Reject backwards
# moves and synchronize all host packages in the same commit as the name swap.
pyproject_version="$(python3 - "$PYPROJECT" "$PLUGIN_JSON" "$prod_name" "$DEVIN_JSON" <<'PY'
import json, pathlib, re, sys, tomllib

pyproject = tomllib.loads(pathlib.Path(sys.argv[1]).read_text())
new_version = pyproject['project']['version']

plugin_path = pathlib.Path(sys.argv[2])
d = json.loads(plugin_path.read_text())
old_version = d.get('version', '0.0.0')

def _tup(v: str) -> tuple[int, ...]:
    if not isinstance(v, str):
        raise SystemExit("expected a string plugin version")
    parts = v.split('.')
    if len(parts) != 3 or not all(re.fullmatch('0|[1-9][0-9]*', p) for p in parts):
        raise SystemExit(f"version '{v}' is not X.Y.Z semver")
    return tuple(int(p) for p in parts)

if _tup(new_version) < _tup(old_version):
    raise SystemExit(
        f'refusing to sync backwards plugin.json version: '
        f'{old_version} -> {new_version}'
    )

devin_path = pathlib.Path(sys.argv[4])
if devin_path.resolve() != devin_path:
    raise SystemExit(f'unsafe package path: {devin_path}')
devin = json.loads(devin_path.read_text())
if devin.get('name') != sys.argv[3]:
    raise SystemExit('unexpected Devin plugin name')
if _tup(new_version) < _tup(devin.get('version')):
    raise SystemExit('refusing to sync backwards: devin')

# Validate both independent locks before writing anything. Only update the
# root package pins; a release never needs npm or a dependency resolution.
pending = {devin_path: devin}
for host in ('pi', 'opencode'):
    root = pathlib.Path(sys.argv[1]).parent / 'plugins' / host
    manifest, lock = root / 'package.json', root / 'package-lock.json'
    for path in (manifest, lock):
        if path.resolve() != path:
            raise SystemExit(f'unsafe package path: {path}')
        pending[path] = json.loads(path.read_text())
    package = pending[manifest]
    lock_root = pending[lock]['packages']['']
    for record in (package, pending[lock], lock_root):
        if (record['name'] != f'@punt-labs/biff-{host}' or
                record['version'] != package['version']):
            raise SystemExit(f'inconsistent {host} manifest and lock')
    if _tup(new_version) < _tup(package['version']):
        raise SystemExit(f'refusing to sync backwards: {host}')
    lock_root['version'] = new_version

for path, data in pending.items():
    if data['version'] != new_version:
        data['version'] = new_version
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
d['name'] = sys.argv[3]
d['version'] = new_version
plugin_path.write_text(json.dumps(d, indent=2) + '\n')
print(new_version)
PY
)"
echo "Synced plugin versions to pyproject.toml: ${pyproject_version}"

# Remove only the commands checked above.
if [[ ${#dev_files[@]} -eq 0 ]]; then
  echo "No -dev commands found — name swap only"
else
  for f in "${dev_files[@]}"; do
    echo "Removing: $(basename "$f")"
  done
  git -C "$REPO_ROOT" --literal-pathspecs rm -- "${dev_files[@]}"
fi

git -C "$REPO_ROOT" add -- "${release_paths[@]}"
if [[ ${#dev_files[@]} -gt 0 ]]; then
  release_paths+=("${dev_files[@]}")
fi

# A rejecting hook can change the index or working tree. Undo only exact
# release edits, one path at a time. Punt's retry only resets Claude paths.
prepared=$(git -C "$REPO_ROOT" write-tree)
# The org bans --no-verify; hooks run against the release-prep commit like
# any other.
git -C "$REPO_ROOT" commit -m "chore: prepare plugin for release" || {
  status=$?
  if [[ $(git -C "$REPO_ROOT" rev-parse HEAD) != "$base" ]]; then
    echo 'HEAD changed during release; leaving files untouched.' >&2
    exit "$status"
  fi
  for path in "${release_paths[@]}"; do
    git -C "$REPO_ROOT" --literal-pathspecs diff --quiet "$base" "$prepared" -- "$path" && continue
    # Require both copies to match the snapshot. apply --index also refuses
    # to recreate a deleted command over a new, untracked file.
    if ! git -C "$REPO_ROOT" --literal-pathspecs diff --cached --quiet "$prepared" -- "$path" ||
       ! git -C "$REPO_ROOT" --literal-pathspecs diff --quiet -- "$path" ||
       ! git -C "$REPO_ROOT" --literal-pathspecs diff --binary --no-ext-diff --no-textconv --no-renames \
         --src-prefix=a/ --dst-prefix=b/ "$prepared" "$base" -- "$path" |
         git -C "$REPO_ROOT" apply --index --whitespace=nowarn; then
      echo "Release rollback skipped $path; inspect before retrying." >&2
    fi
  done
  exit "$status"
}
