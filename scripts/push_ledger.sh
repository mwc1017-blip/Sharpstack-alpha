#!/bin/sh
# Commit and push ledger/report changes from a workflow runner, safely against other runners.
# usage: MSG="..." scripts/push_ledger.sh <branch> <path>...
# Never merges a ledger: if another runner pushed ledger changes in the meantime, this run fails
# (exit 3) and its own commit is discarded; the next scheduled run redoes the work idempotently.
set -u
BRANCH="$1"; shift
git add "$@"
git commit -q -m "${MSG:-update}" || { echo "nothing to commit"; exit 0; }
for i in 1 2 3; do
  git push -q origin "HEAD:$BRANCH" && exit 0
  git fetch -q origin "$BRANCH" || { sleep $((i * 10)); continue; }
  if ! git diff --quiet HEAD...FETCH_HEAD -- ledger; then
    echo "::error::another runner wrote ledger/ on $BRANCH; not merging ledgers, this run is recorded as failed"
    exit 3
  fi
  git merge -q --no-edit FETCH_HEAD || { echo "::error::non-ledger merge conflict"; exit 4; }
  python3 -m sharpstack verify >/dev/null || { echo "::error::verify failed after merge"; exit 5; }
done
echo "::error::push failed after 3 attempts"; exit 1
