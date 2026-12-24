#!/bin/bash
set -euo pipefail

PLIST_DST="$HOME/Library/LaunchAgents/com.thumbnailsearch.update.plist"
if [ -f "$PLIST_DST" ]; then
  launchctl unload "$PLIST_DST" >/dev/null 2>&1 || true
  rm -f "$PLIST_DST"
  echo "Removed $PLIST_DST"
else
  echo "No launchd job installed at $PLIST_DST"
fi
