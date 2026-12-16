#!/usr/bin/env sh
# KDP AUTOPILOT AI - install (first time) and start on macOS or Linux, on this computer only.
# Usage: scripts/run.sh            (http://localhost:8501, or the next free port)
#        scripts/run.sh --home-wifi (an iPhone on the same trusted Wi-Fi can open it; checks run first)
set -eu
cd "$(dirname "$0")/.."
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
  [ -f .env ] || cp .env.example .env
fi
export KDP_ENVIRONMENT=production
ADDRESS=localhost
if [ "${1:-}" = "--home-wifi" ]; then
  .venv/bin/python -m kdp_autopilot.deploy_check --network
  ADDRESS=0.0.0.0
fi
PORT="$(.venv/bin/python scripts/free_port.py --host "$ADDRESS")"
if [ "$ADDRESS" = "0.0.0.0" ]; then
  .venv/bin/python scripts/lan_address.py "$PORT"
fi
exec .venv/bin/python -m streamlit run app.py --server.address "$ADDRESS" --server.port "$PORT"
