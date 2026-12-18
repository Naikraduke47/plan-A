#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

# Code 20 indicates a missing interpreter. No login or secrets are requested.
run_zuus_setup() {
    local py
    for py in python3 python3.14 python3.13 python3.12 python3.11; do
        if command -v "$py" >/dev/null && "$py" -c 'import sys; sys.exit(not ((3,11) <= sys.version_info[:2] <= (3,14)))' 2>/dev/null; then
            "$py" -B macos/install.py "$@"
            return $?
        fi
    done
    echo "ต้องใช้ Python 3.11–3.14 จาก python.org หรือ Homebrew"
    /usr/bin/open https://www.python.org/downloads/macos/ || true
    return 20
}

# The native installer has its own retry dialog. Scripts get the original code.
while true; do
    code=0
    run_zuus_setup "$@" || code=$?
    if (( code == 0 || $# > 0 )) || [[ ! -t 0 ]]; then
        exit "$code"
    fi
    case "$code" in
        20) echo "ติดตั้ง Python ให้เสร็จก่อน แล้วกลับมาที่หน้าต่างนี้" ;;
        21) echo "ติดตั้ง MetaTrader 5 ใน Applications และเปิดครั้งแรก" ;;
        22) echo "รอหน้าต่าง MetaTrader 5 เปิดเสร็จก่อน" ;;
        23) echo "ออกจากแผง NONG ZUUS และปิดตัวรับกับ ngrok ที่เปิดอยู่ก่อน" ;;
        24) echo "ตรวจรุ่น macOS และ Rosetta บน Apple Silicon" ;;
        25) echo "ตรวจการเชื่อมต่อและสิทธิ์เขียนไฟล์ก่อนลองใหม่" ;;
        *) exit "$code" ;;
    esac
    read -r "choice?กด Return เพื่อตรวจซ้ำและติดตั้งต่อ หรือพิมพ์ q เพื่อออก  " || exit "$code"
    [[ -z "$choice" ]] || exit "$code"
done
