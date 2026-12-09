#!/bin/bash
# Daily after-close run of the trade outcome tracker.
#   1. `swing -m nifty_500`  scans and records every listed pick as a live pick
#   2. `swing track`         updates open live picks with the bars printed since
#   3. `swing journal`       auto-closes journal trades that hit target/stop, logs status
# Scheduled on weekdays at 16:00 IST by ~/Library/LaunchAgents/com.swing.daily-track.plist.
# Log: $SWING_DATA_DIR/daily.log (default ~/.swing/daily.log).
#
# Set SWING_DAILY_FORCE=1 to run during market hours anyway (testing only: entries
# would be intraday prices).
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${SWING_DATA_DIR:-$HOME/.swing}"
LOG="$DATA_DIR/daily.log"
OHLCV_CACHE=/tmp/swing/cache.db   # swing.config.DB_PATH

mkdir -p "$DATA_DIR"
# Keep the log small: past 5 MB, start a new one and keep one old copy.
if [ -f "$LOG" ] && [ "$(stat -f %z "$LOG")" -gt 5000000 ]; then
    mv -f "$LOG" "$LOG.1"
fi
exec >>"$LOG" 2>&1

# launchd starts jobs with a bare PATH and no locale; rich output needs UTF-8.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export LANG=en_US.UTF-8 PYTHONIOENCODING=utf-8 COLUMNS=160

echo
echo "=== $(date '+%Y-%m-%d %H:%M:%S %Z') daily track: start"
cd "$REPO" || { echo "cannot cd to $REPO"; exit 1; }

# A run missed while the Mac slept fires on wake. If that is during NSE hours
# (Mon-Fri 09:00-15:45 IST), today's bar is still forming: skip, the next
# scheduled run catches up.
dow=$(TZ=Asia/Kolkata date +%u)
hm=$((10#$(TZ=Asia/Kolkata date +%H%M)))
if [ "${SWING_DAILY_FORCE:-0}" != 1 ] && [ "$dow" -le 5 ] && [ "$hm" -ge 900 ] && [ "$hm" -lt 1545 ]; then
    echo "Market open (IST $(TZ=Asia/Kolkata date +%H:%M)): skipped, entries would be intraday prices."
    exit 0
fi

# The OHLCV cache is keyed by fetch day, so bars fetched earlier today (a scan
# during market hours) would be reused with today's partial bar. Drop them.
if [ -f "$OHLCV_CACHE" ]; then
    /usr/bin/sqlite3 "$OHLCV_CACHE" \
        "DELETE FROM ohlcv_cache WHERE fetch_date = '$(date +%F)';" \
        || echo "warning: could not clear today's OHLCV cache"
fi

status=0
uv run swing -m nifty_500 || { echo "scan failed (exit $?)"; status=1; }
uv run swing track || { echo "track failed (exit $?)"; status=1; }
uv run swing journal || { echo "journal failed (exit $?)"; status=1; }

echo "=== $(date '+%Y-%m-%d %H:%M:%S %Z') daily track: done (status $status)"
exit "$status"
