#!/bin/sh
# Calm Perp Desk watchdog: keep bot.py alive without systemd.
#
# A dead bot scores flat days and misses the fills floor, so this
# loop restarts it when the process is gone or its log has been
# silent for over 5 minutes (the bot logs every 60s cycle).
# Run it in the background:  nohup ./watchdog.sh >/dev/null 2>&1 &
set -u
cd "$(dirname "$0")"

CFG_DIR="${HOME}/.config/predicted"
LOG="${BOT_LOG:-$CFG_DIR/bot-predicted-perps-week-01.log}"
PIDFILE="$CFG_DIR/bot-predicted-perps-week-01.pid"
mkdir -p "$CFG_DIR"

start_bot() {
    nohup python3 bot.py >>"$LOG" 2>&1 &
    echo $! >"$PIDFILE"
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) watchdog: started bot pid $!" >>"$LOG"
}

while true; do
    pid=""
    [ -f "$PIDFILE" ] && pid="$(cat "$PIDFILE" 2>/dev/null || true)"
    alive=0
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        alive=1
    fi
    stale=0
    if [ -f "$LOG" ]; then
        now="$(date +%s)"
        mtime="$(stat -c %Y "$LOG" 2>/dev/null || echo "$now")"
        [ $((now - mtime)) -gt 300 ] && stale=1
    fi
    if [ "$alive" -eq 0 ]; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) watchdog: bot not running, restarting" >>"$LOG"
        start_bot
    elif [ "$stale" -eq 1 ]; then
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) watchdog: log stale >300s, killing pid $pid" >>"$LOG"
        kill "$pid" 2>/dev/null || true
        sleep 3
        kill -9 "$pid" 2>/dev/null || true
        start_bot
    fi
    sleep 60
done
