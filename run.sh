#!/usr/bin/env bash
# Set up if needed, start the web app and open it in the browser. Stop with Ctrl-C.
#
#   ./run.sh                 # http://127.0.0.1:8766/
#   ./run.sh --port 9000     # another port
set -euo pipefail

cd "$(dirname "$0")"
port=8766
if [[ "${1:-}" == "--port" ]]; then port="${2:?--port needs a number}"; fi
url="http://127.0.0.1:$port/"

listening() { (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; }
port_user() {   # "PID command" for each program listening on the port, if we can tell
    local pids=""
    if command -v lsof >/dev/null; then
        pids=$(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)
    fi
    if [[ -z "$pids" ]] && command -v ss >/dev/null; then
        pids=$(ss -ltnpH "sport = :$port" 2>/dev/null | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u || true)
    fi
    for pid in $pids; do ps -o pid= -o args= -p "$pid" || true; done
}
# Is it this app that answers, rather than some other program on the port?
up() {
    "$@" -c "import sys, urllib.request as u
sys.exit(b'Job search' not in u.urlopen('$url', timeout=3).read())" 2>/dev/null
}

if listening && ! up python3; then
    echo "Port $port is already in use by another program:"
    who=$(port_user)
    echo "${who:-    (could not tell which - it may belong to another user)}"
    echo "Stop that program, or use another port: ./run.sh --port $((port + 1))"
    exit 1
fi

./setup.sh

open_browser() {
    if command -v xdg-open >/dev/null; then xdg-open "$url" >/dev/null 2>&1 &
    elif command -v open >/dev/null; then open "$url"
    else echo "Open $url in your browser."; fi
}

if up .venv/bin/python; then
    echo
    echo "The app is already running at $url - opening it."
    open_browser
    exit 0
fi

echo
echo "==> Starting the app at $url (Ctrl-C to stop)"
.venv/bin/jobsearch serve --port "$port" &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT INT TERM

for _ in $(seq 1 60); do   # wait up to ~15s for it to answer
    if up .venv/bin/python; then open_browser; break; fi
    if ! kill -0 "$server" 2>/dev/null; then echo "The app failed to start."; exit 1; fi
    sleep 0.25
done
up .venv/bin/python || echo "The app is slow to start - open $url when it's ready."

wait "$server"
