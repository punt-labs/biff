#!/usr/bin/env bash
# Publish only staged source files, including dotfiles and executable bits.
set -euo pipefail
cd "$(dirname "$0")/.."
case ${1:-} in
  --check|--write) ;;
  *) echo 'Usage: scripts/sync-devin.sh --check|--write' >&2; exit 2 ;;
esac

source_dir=plugins/devin
output=devin-plugin
if ! git diff --quiet -- "$source_dir" "$output" ||
   [[ -n $(git ls-files --others --exclude-standard -- "$source_dir" "$output") ]]; then
  echo 'Stage source edits under plugins/devin and keep devin-plugin free of local edits.' >&2
  exit 1
fi
tree=$(git write-tree)
source_tree=$(git rev-parse "$tree:$source_dir")
published_tree=$(git rev-parse "$tree:$output")
entries=$(git ls-tree -r "$source_tree")
if grep -qvE '^100(644|755) blob ' <<< "$entries"; then
  echo 'Devin source must contain only ordinary files.' >&2
  exit 1
fi
if [[ $source_tree == "$published_tree" ]]; then
  exit 0
fi
if [[ $1 == --check ]]; then
  echo 'Devin distribution differs from plugins/devin. Run make sync-devin.' >&2
  exit 1
fi

# Refuse hand edits to the distribution. Re-running after a successful sync
# is a no-op. Git applies all edits together and checks each worktree file.
if ! git diff --cached --quiet HEAD -- "$output"; then
  echo 'Refusing to replace staged devin-plugin changes.' >&2
  exit 1
fi
git diff --binary --no-ext-diff --no-textconv --no-renames --src-prefix=a/ --dst-prefix=b/ \
  "$published_tree" "$source_tree" | git apply --index --directory="$output" --whitespace=nowarn
exec scripts/sync-devin.sh --check
