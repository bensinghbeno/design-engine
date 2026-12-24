#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
port=${PORT:-8765}
adb -d get-state >/dev/null
url="http://127.0.0.1:$port/"
serves_machi() { curl --noproxy '*' -fsS --max-time 1 "$url" 2>/dev/null | cmp -s index.html -; }
pid=''
[[ $port =~ ^[0-9]+$ ]] || { echo 'Invalid port' >&2; exit 1; }
listener() { ss -H -ltnp "sport = :$port"; }
old=$(listener | sed -n 's/.*pid=\([0-9]*\),.*/\1/p')
cmd=''
if [[ $old =~ ^[0-9]+$ && $(readlink "/proc/$old/cwd") == "$(pwd -P)" ]]; then cmd=$(tr '\0' ' ' <"/proc/$old/cmdline"); fi
if [[ $cmd == "python3 -m http.server $port --bind 127.0.0.1 " || $cmd == "python3 server.py $port " ]]; then
	echo "Stopping Machi server (PID $old)."
	kill "$old"
	for i in {1..40}; do [[ -z $(listener) ]] && break; sleep .1; done
fi
if [[ -n $(listener) ]]; then
	echo "Port $port is occupied by another service. Set PORT to a free port and retry." >&2
	exit 1
else
	python3 server.py "$port" &
	pid=$!
	trap 'kill "$pid" 2>/dev/null || true' EXIT
	for i in {1..40}; do serves_machi && break; kill -0 "$pid" || exit 1; sleep .1; done
	serves_machi || { echo 'Machi server did not start.' >&2; exit 1; }
fi
adb -d reverse "tcp:$port" "tcp:$port"
page="http://127.0.0.1:$port/?launch=$(date +%s%N)"
adb -d shell am start -a android.intent.action.VIEW -p com.android.chrome -d "$page"
python3 fullscreen.py "$page" || echo 'Automatic fullscreen failed; tap Machi’s face.' >&2
if [[ -n "$pid" ]]; then wait "$pid"; fi