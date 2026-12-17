"""Interactive removal from either the original archive or an installed version."""
from distribution import uninstall
from install import maintenance, SUPPORT


def main():
    print("ถอน NONG ZUUS และไอคอนของผู้ใช้ปัจจุบัน เก็บประวัติ บัญชี Keychain และ MT5")
    if input("พิมพ์ UNINSTALL เพื่อยืนยัน หรือกด Enter เพื่อยกเลิก > ") != "UNINSTALL":
        return 0
    try:
        with maintenance():
            kept = uninstall(SUPPORT)
    except (ValueError, OSError, TypeError, AttributeError):
        print("หยุดถอนแล้ว ตรวจแผง งานเดโม พอร์ต และสิทธิ์ไฟล์ก่อนลองใหม่")
        return 1
    print("ถอนเสร็จแล้ว" if not kept else "เก็บไฟล์ที่เปลี่ยนแปลงหรือไม่รู้จักไว้ให้ตรวจสอบ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
