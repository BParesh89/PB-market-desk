#!/usr/bin/env bash
# Generated data lives on the "data" branch so daily runs never commit to main.
#
#   data_branch.sh hydrate                    overlay the generated data onto this checkout
#   data_branch.sh publish "message" PATH...  commit PATHs from this checkout to the data branch
#
# Hand-edited files (promotions.json, sector_map.json, ...) always come from main.
set -euo pipefail

BRANCH="${DATA_BRANCH:-data}"
GENERATED=(docs/data/summary.json docs/data/charts docs/data/sector docs/data/status_scan.json docs/data/status_sector.json signals_log.csv liquid_mcap_300_symbols.txt)
FROM_MAIN=(docs/data/sector/sector_map.json docs/data/sector/README.md)

fetch() {
  # Fail loudly: falling back to main would publish stale data.
  git fetch --quiet origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
}

hydrate() {
  fetch
  local path
  for path in "${GENERATED[@]}"; do
    if git cat-file -e "origin/$BRANCH:$path" 2>/dev/null; then
      rm -rf -- "$path"
      git checkout "origin/$BRANCH" -- "$path"
    fi
  done
  for path in "${FROM_MAIN[@]}"; do
    if git cat-file -e "HEAD:$path" 2>/dev/null; then
      git checkout HEAD -- "$path"
    fi
  done
  # Leave nothing staged in the code checkout.
  git reset --quiet
}

publish() {
  local message="$1"; shift
  local root tree attempt path
  root="$(pwd)"
  tree="$(mktemp -d)/data"
  for attempt in 1 2 3; do
    fetch
    git worktree add --quiet --detach "$tree" "origin/$BRANCH"
    for path in "$@"; do
      [ -e "$root/$path" ] || continue
      # Chart files are pruned over time, so replace that folder; merge everything else.
      if [ "$path" = "docs/data/charts" ]; then rm -rf -- "${tree:?}/$path"; fi
      mkdir -p "$tree/$(dirname "$path")"
      if [ -d "$root/$path" ]; then
        mkdir -p "$tree/$path"
        cp -R "$root/$path/." "$tree/$path/"
      else
        cp "$root/$path" "$tree/$path"
      fi
    done
    git -C "$tree" add -A -- .
    if git -C "$tree" diff --cached --quiet; then
      echo "No data changes to publish."
      git worktree remove --force "$tree"
      return 0
    fi
    git -C "$tree" commit --quiet -m "$message"
    if git -C "$tree" push --quiet origin "HEAD:refs/heads/$BRANCH"; then
      git worktree remove --force "$tree"
      return 0
    fi
    echo "Push rejected (attempt $attempt); retrying on the latest $BRANCH."
    git worktree remove --force "$tree"
    sleep 3
  done
  return 1
}

command="${1:-}"; shift || true
case "$command" in
  hydrate) hydrate ;;
  publish) publish "$@" ;;
  *) echo "usage: data_branch.sh hydrate | publish MESSAGE PATH..." >&2; exit 2 ;;
esac
