#!/usr/bin/env bash
# Publish a snapshot of the submission branch to a separate repo, with fresh history.
#
# First run: one commit with no parent. Later runs: one commit on top of the last
# published one. Old commits are never referenced, so their history never leaks.
# Files matching .publicignore (and -x patterns) are left out. Only committed files
# are published; your working tree, index and the submission branch are not touched.
set -euo pipefail

# ---------- config ----------
REPO_URL="git@github-tm15:6621-tm15/6621_endterm_submission.git"   # SSH alias github-tm15 in ~/.ssh/config
AUTHOR_NAME="Team 6621"
AUTHOR_EMAIL="6621.tm15@gmail.com"   # verified on the 6621-tm15 account
SRC_BRANCH="submission"   # where you actually work
MIRROR_BRANCH="public"    # local branch holding the new repo's history; don't delete or commit to it
REMOTE_BRANCH="main"
EXCLUDE=()                # extra permanent patterns; most live in .publicignore
# ----------------------------

usage() {
  cat <<EOF
Usage: $(basename "$0") [-n] [-x pattern]... ["commit message"]
  -x PATTERN  also leave out files matching PATTERN (git pathspec; repeatable; quote it)
  -n          dry run: show what would be published, don't commit or push
Pushes over SSH with the github-tm15 key (~/.ssh/config).
EOF
}

DRY_RUN=0
while getopts ":x:nh" opt; do
  case $opt in
    x) EXCLUDE+=("$OPTARG") ;;
    n) DRY_RUN=1 ;;
    h) usage; exit 0 ;;
    *) usage; exit 1 ;;
  esac
done
shift $((OPTIND - 1))
MSG="${1:-Initial commit}"

cd "$(git rev-parse --show-toplevel)"
EXCLUDE_FILE="$PWD/.publicignore"

# Load patterns from .publicignore (skip blank lines and # comments)
if [ -f "$EXCLUDE_FILE" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    [[ -z "${line//[[:space:]]/}" || "$line" == \#* ]] && continue
    EXCLUDE+=("$line")
  done < "$EXCLUDE_FILE"
else
  echo "Warning: no .publicignore found; nothing is excluded except -x patterns." >&2
fi

# Uncommitted work is not published: say so
if [ "$(git rev-parse --abbrev-ref HEAD)" = "$SRC_BRANCH" ] && [ -n "$(git status --porcelain)" ]; then
  echo "Note: you have uncommitted changes; only what's committed on $SRC_BRANCH is published." >&2
fi

# Build the filtered tree in a throwaway index
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT
gi() { GIT_INDEX_FILE="$TMP_DIR/index" git "$@"; }

gi read-tree "$SRC_BRANCH"
if [ "${#EXCLUDE[@]}" -gt 0 ]; then
  gi rm -r -q --cached --ignore-unmatch -- "${EXCLUDE[@]}"
fi
TREE=$(gi write-tree)

EXCLUDED=$(git diff --name-only "$SRC_BRANCH^{tree}" "$TREE")
echo "Excluded files:"
if [ -n "$EXCLUDED" ]; then sed 's/^/  - /' <<<"$EXCLUDED"; else echo "  (none)"; fi

if [ "$DRY_RUN" -eq 1 ]; then
  echo; echo "Would publish ($(git ls-tree -r --name-only "$TREE" | wc -l) files):"
  git ls-tree -r --name-only "$TREE" | sed 's/^/  + /'
  echo; echo "Top level:"; git ls-tree --name-only "$TREE" | sed 's/^/  /'
  exit 0
fi

export GIT_AUTHOR_NAME="$AUTHOR_NAME"     GIT_AUTHOR_EMAIL="$AUTHOR_EMAIL"
export GIT_COMMITTER_NAME="$AUTHOR_NAME"  GIT_COMMITTER_EMAIL="$AUTHOR_EMAIL"

if git rev-parse -q --verify "refs/heads/$MIRROR_BRANCH" >/dev/null; then
  PARENT=$(git rev-parse "$MIRROR_BRANCH")
  if [ "$(git rev-parse "$PARENT^{tree}")" = "$TREE" ]; then
    echo "No changes since last push."; exit 0
  fi
  NEW=$(git commit-tree --no-gpg-sign "$TREE" -p "$PARENT" -m "$MSG")
else
  NEW=$(git commit-tree --no-gpg-sign "$TREE" -m "$MSG")   # no parent = fresh history
fi

git push "$REPO_URL" "$NEW:refs/heads/$REMOTE_BRANCH"

# Only record the commit locally once the push succeeded
git update-ref "refs/heads/$MIRROR_BRANCH" "$NEW"
echo "Pushed $NEW to $REPO_URL ($REMOTE_BRANCH)"
