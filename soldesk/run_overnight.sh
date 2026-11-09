#!/usr/bin/env bash
# Paper-trade overnight in the background. Usage: ./run_overnight.sh [hours]   (default 10)
set -euo pipefail
cd "$(dirname "$0")"
HOURS="${1:-10}"
CFG=""; [ -f config.json ] && CFG="--config config.json"
mkdir -p data
python3 -m soldesk $CFG doctor || { echo "Data sources failing; fix before leaving it overnight."; exit 1; }
nohup python3 -m soldesk $CFG run --hours "$HOURS" > data/stdout.log 2>&1 &
echo "desk started (pid $!) for ${HOURS}h. Tail: tail -f data/desk.log   Morning: python3 -m soldesk report"
