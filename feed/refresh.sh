#!/bin/sh
# Ask GitHub to run the feed workflow now, wait for it, then pull the new bars.
# Use before every card check: GitHub's cron schedule for this repo is unreliable.
REPO=${REPO:-lahrachmouad/day-trader-}
gh api "repos/$REPO/actions/workflows/feed.yml/dispatches" -f ref=main >/dev/null 2>&1 || echo "dispatch failed (gh auth?)"
sleep "${1:-80}"
git pull -q --rebase 2>/dev/null || git pull -q
python3 - <<'PY'
import json,glob,os,time
fs=glob.glob('feed/data/*.json')
m=max((os.path.getmtime(f) for f in fs),default=0)
print("feed files age: %d min" % ((time.time()-m)/60))
PY
