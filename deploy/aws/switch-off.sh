#!/bin/sh
# Turns this server off when nobody has used Shapevio for a while. A timer runs it every five minutes.
# Signed-in people and running jobs count as use; visitors and robots do not. AWS then stops the server
# and keeps its disk. Set SWITCH_OFF_MINUTES=0 in .env to keep the server on.
set -eu
cd "$(dirname "$0")/../onprem"

minutes=$(sed -n 's/^SWITCH_OFF_MINUTES=\([0-9][0-9]*\).*/\1/p' .env 2>/dev/null | tail -n 1)
minutes=${minutes:-30}
[ "$minutes" -gt 0 ] || exit 0
[ -z "$(who)" ] || exit 0 # somebody works on the server itself

last=$(docker compose exec -T api stat -c %Y /work/last-activity 2>/dev/null || echo 0)
now=$(date +%s)
idle=$((now - last))
on=$(cut -d. -f1 "${UPTIME_FILE:-/proc/uptime}") # a server that just started gets its full time
[ "$idle" -le "$on" ] || idle=$on

if [ "$idle" -ge $((minutes * 60)) ]; then
  echo "Nobody used Shapevio for $((idle / 60)) minutes. Switching off."
  ${SWITCH_OFF_COMMAND:-shutdown -h now}
else
  echo "Last used $((idle / 60)) minutes ago. The limit is $minutes."
fi
