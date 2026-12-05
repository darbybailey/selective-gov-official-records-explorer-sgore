#!/usr/bin/env bash
# Commit what the collector wrote under data/ and send it to GitHub.
#
# Several jobs run this at the same time, one for each source. Each job changes only its own
# folder, so their commits never touch the same file, and a job that loses the race to push
# takes in the other jobs' commits and tries again.
#
#   bash tools/save.sh                 save, unless this job saved less than four minutes ago
#   SAVE_NOW=1 bash tools/save.sh      save now
#   bash tools/save.sh "a message"     use this commit message
set -u
BRANCH="${BRANCH:-${GITHUB_REF_NAME:-$(git rev-parse --abbrev-ref HEAD)}}"
MARK="$(git rev-parse --git-dir)/sgore-last-save"
NOW="$(date +%s)"
if [ -z "${SAVE_NOW:-}" ] && [ -f "$MARK" ] && [ $((NOW - $(cat "$MARK"))) -lt 240 ]; then
  exit 0
fi
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
# A job for one source holds only that source's folder, so only that folder is added.
git add "data${SGORE_SOURCE:+/$SGORE_SOURCE}" 2>/dev/null
if ! git diff --cached --quiet; then
  git commit -q -m "${1:-Collect ${SGORE_SOURCE:-official gazette indexes} ($(date -u +%Y-%m-%dT%H:%MZ))}"
fi
AHEAD="$(git rev-list --count "origin/$BRANCH..HEAD" 2>/dev/null || echo unknown)"
if [ "$AHEAD" = "0" ]; then
  echo "$NOW" > "$MARK"
  exit 0
fi
for attempt in 1 2 3 4 5 6 7 8 9 10; do
  if git pull -q --rebase origin "$BRANCH" && git push -q origin "HEAD:$BRANCH"; then
    echo "$NOW" > "$MARK"
    echo "Saved to $BRANCH."
    exit 0
  fi
  git rebase --abort 2>/dev/null
  sleep $((RANDOM % 20 + 5))
done
echo "Could not send the commits to GitHub in ten tries. They stay in this job, and the next save tries again."
exit 0
