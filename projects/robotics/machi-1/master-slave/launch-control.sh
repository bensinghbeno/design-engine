#!/bin/bash
set -eu
cd -- "$(dirname -- "$0")"
for opt in "$@"; do
    case "$opt" in
        --confirm-area-clear|--confirm-secured-load-rs00) ;;
        *) echo "Usage: $0 [--confirm-area-clear] [--confirm-secured-load-rs00]" >&2; exit 2;;
    esac
done
# Send the setup as a command, leaving the terminal available for sudo.
setup=$(cat <<'REMOTE'
set -eu
p=/usr/local/libexec/machi-recovery-probe.py
for path in / /usr /usr/local /usr/local/libexec "$p"; do
    if [ -L "$path" ] || [ "$(stat -c %u "$path")" != 0 ] || [ -n "$(find "$path" -maxdepth 0 -perm /022 -print)" ]; then
        echo "Missing or insecure probe installation: $path" >&2
        exit 1
    fi
done
test -f "$p"
t=$(mktemp /etc/sudoers.d/.machi-window.XXXXXX)
trap 'rm -f "$t"' EXIT
expiry=$(date -u -d '+5 minutes' +%Y%m%d%H%M%SZ)
printf 'anafi ALL=(root) NOTAFTER=%s NOPASSWD: /usr/bin/python3 -I %s\n' "$expiry" "$p" > "$t"
chmod 0440 "$t"
/usr/sbin/visudo -cf "$t"
mv -f "$t" /etc/sudoers.d/machi-probe-window
REMOTE
)
printf -v quoted '%q' "$setup"
ssh -o StrictHostKeyChecking=yes -t anafi@192.168.0.113 "sudo -- /bin/bash -c $quoted"
exec python3 "$PWD/master.py" --control "$@"