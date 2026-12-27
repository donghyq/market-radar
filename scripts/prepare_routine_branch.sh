#!/usr/bin/env bash
# Continue a pending *data-only* PR. Push normally, so a race rejects the push.
set -euo pipefail
branch=bot/daily-radar-update
git switch --detach origin/main
if ! git show-ref --verify --quiet "refs/remotes/origin/$branch"; then
  exit 0
fi
pending="origin/$branch"
if git merge-base --is-ancestor "$pending" HEAD; then
  exit 0
fi
# Never execute branch scripts with workflow credentials. Only bot-generated data
# and render outputs may differ from the merge base. Reject renames and symlinks.
while IFS= read -r -d '' path; do
  case "$path" in
    data/*|docs/data/*|docs/index.html|docs/market-comments.js|index.html|market-comments.js|exports/*) ;;
    *) echo "::error::Unexpected routine branch path $path"; exit 1 ;;
  esac
  if git ls-tree "$pending" -- "$path" | grep -Eq '^(120000|160000)'; then
    echo "::error::Unexpected routine branch file type"; exit 1
  fi
done < <(git diff --no-renames --name-only -z "HEAD...$pending")

# Retain both parents, never resolve a conflicting source archive by overwriting it.
if ! git merge --no-ff --no-edit "$pending"; then
  while IFS= read -r -d '' path; do
    case "$path" in
      docs/data/*|docs/index.html|docs/market-comments.js|index.html|market-comments.js|exports/*)
        git restore --source=HEAD --staged --worktree -- "$path" ;;
      *) echo "::error::Data conflict in $path. Pending PR was left intact."; exit 1 ;;
    esac
  done < <(git diff --name-only --diff-filter=U -z)
  git commit --no-edit
fi
