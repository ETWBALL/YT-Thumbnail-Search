#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PLIST_SRC="$REPO_ROOT/backend/launchd/com.thumbnailsearch.update.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.thumbnailsearch.update.plist"

mkdir -p "$HOME/Library/LaunchAgents" "$REPO_ROOT/data"
sed "s|__REPO_ROOT__|$REPO_ROOT|g" "$PLIST_SRC" > "$PLIST_DST"
launchctl unload "$PLIST_DST" >/dev/null 2>&1 || true
launchctl load "$PLIST_DST"
echo "Installed $PLIST_DST"
echo "The job runs daily at 09:00. If the Mac is asleep then, launchd runs the missed job after wake."
