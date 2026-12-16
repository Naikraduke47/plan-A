#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! python3 -c 'import sys; assert (3, 11) <= sys.version_info[:2] <= (3, 14)' 2>/dev/null; then
    echo "ต้องใช้ Python 3.11–3.14 จาก python.org หรือ Homebrew"
    exit 1
fi
python3 -m venv .venv/mac
.venv/mac/bin/python -m pip install -r macos/requirements.txt
.venv/mac/bin/python -B macos/setup.py
exec .venv/mac/bin/python -B macos/panel.py
