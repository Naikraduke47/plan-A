#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
for py in python3 python3.14 python3.13 python3.12 python3.11; do
    if command -v "$py" >/dev/null && "$py" -c 'import sys; assert (3, 11) <= sys.version_info[:2] <= (3, 14)' 2>/dev/null; then
        exec "$py" -B macos/install.py "$@"
    fi
done
echo "ต้องใช้ Python 3.11–3.14 จาก python.org หรือ Homebrew"
/usr/bin/open https://www.python.org/downloads/macos/
exit 20
