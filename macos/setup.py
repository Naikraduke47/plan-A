"""Install a private x64 runtime. No changes to MT5, Wine registry or login items."""
import hashlib
import os
import platform
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from runtime import ROOT, ENV, PYTHON, wine_env, command

CACHE = ENV / "cache"
WHEELS = {
    "metatrader5-5.0.5735-cp314-cp314-win_amd64.whl": "b69765be2eece9f884b60b6d008c7608ad77d7bfc5fbfbb8c23e3e3bb8dc88ba",
    "numpy-2.5.0-cp314-cp314-win_amd64.whl": "ebb81d9d5443e0309d6c54894c3fbed74ad7da0714352a67b6d773cd189eae73",
    "pywin32-312-cp314-cp314-win_amd64.whl": "a4dd3a848290ef724347b19f301045831d8e802fa4464f491b98b1e0a081432e",
    "waitress-3.0.2-py3-none-any.whl": "c56d67fd6e87c2ee598b76abdd4e96cfad1f24cacdea5078d382b1f9d7b5ed2e",
}
NGROK = {
    "arm64": ("joWxA3PXCEm", "cf949625582e40a9b33bf18af396cfdeab1e95b1fc0246dbfe54447e01f97abf"),
    "amd64": ("2HcQJ6GUpFJ", "88ab7b4ca119c6a80cb691623b9b3c636906bf48a9096bf5d9c1ab34c083af45"),
}


def verified(path, digest):
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest


def download(name, url, digest):
    path = CACHE / name
    if not verified(path, digest):
        subprocess.run(["/usr/bin/curl", "--proto", "=https", "--proto-redir", "=https",
                        "-fsSL", "--retry", "2", url, "-o", str(path)], check=True)
    if not verified(path, digest):
        raise RuntimeError("SHA-256 mismatch: " + name)
    return path


def install():
    wine_env()
    CACHE.mkdir(parents=True, exist_ok=True)
    archive = download("python.zip", "https://www.python.org/ftp/python/3.14.5/python-3.14.5-embed-amd64.zip",
                       "ba6bd811c4eedb19195cf275770ef127e893d63701e24152606e2cb76f6d876a")
    if not all(verified(CACHE / f, sha) for f, sha in WHEELS.items()):
        pins = [f.split("-")[0] + "==" + f.split("-")[1] for f in WHEELS]
        subprocess.run([sys.executable, "-m", "pip", "download", "--dest", str(CACHE), "--no-deps",
                        "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "314", *pins],
                       check=True)
    for name, digest in WHEELS.items():
        if not verified(CACHE / name, digest):
            raise RuntimeError("SHA-256 mismatch: " + name)
    win = PYTHON.parent
    for path in [archive, *(CACHE / name for name in WHEELS)]:
        with ZipFile(path) as z:
            z.extractall(win)
    for dll in (win / "pywin32_system32").glob("*.dll"):
        shutil.copyfile(dll, win / dll.name)
    (win / "python314._pth").write_text(
        "python314.zip\n.\nwin32\nwin32/lib\npywin32_system32\n../../mt5-screen-trader\n../../macos\n")
    arch = "arm64" if platform.machine() == "arm64" else "amd64"
    release, digest = NGROK[arch]
    url = f"https://bin.ngrok.com/a/{release}/ngrok-v3-3.39.14-darwin-{arch}.zip"
    with ZipFile(download(f"ngrok-{arch}.zip", url, digest)) as z:
        z.extract("ngrok", ENV)
    (ENV / "ngrok").chmod(0o700)
    subprocess.run(command("-c", "import mt5_screen, planb_pending, waitress, sqlite3, first_run_ui"),
                   env=wine_env(), check=True, timeout=90)
    subprocess.run([ENV / "ngrok", "version"], check=True)


def shortcut():
    from distribution import check, launcher_groups, ICON

    from updates import VERSION
    version_file = ROOT / "macos/VERSION"
    version = version_file.read_text(encoding="ascii").strip() if version_file.exists() else VERSION
    identifier = "com.naikraduke.nong-zuus"
    for info, launcher, icon in launcher_groups():
        contents = info.parent
        app = contents.parent
        for path in (app, contents, launcher.parent, icon.parent, launcher, info, icon):
            check(path)
        if launcher.exists() and not (launcher.read_bytes().startswith(b"#!/bin/zsh\nset -e\numask 077\ncd ")
                                      and launcher.read_bytes().endswith(b"\nexec .venv/mac/bin/python -B macos/panel.py\n")):
            raise RuntimeError("พบไอคอนที่ถูกแก้ไข")
        if app.exists() and (not info.is_file() or plistlib.loads(info.read_bytes()).get("CFBundleIdentifier") != identifier):
            raise RuntimeError("พบแอปอื่นชื่อ NONG ZUUS.app กรุณาแยกชื่อก่อน")

    for info, launcher, icon in launcher_groups():
        launcher.parent.mkdir(parents=True, exist_ok=True)
        icon.parent.mkdir(parents=True, exist_ok=True)
        bundle = dict(CFBundleName="NONG ZUUS", CFBundleIdentifier=identifier,
                      CFBundleExecutable="Zuus", CFBundlePackageType="APPL",
                      CFBundleShortVersionString=version, CFBundleVersion=version,
                      CFBundleIconFile=ICON, NSHighResolutionCapable=True)
        script = "#!/bin/zsh\nset -e\numask 077\ncd " + shlex.quote(str(ROOT)) + "\nexec .venv/mac/bin/python -B macos/panel.py\n"
        # Replace whole files to avoid leaving partial icons or scripts on an interrupted write.
        with TemporaryDirectory(dir=info.parent) as staging:
            stage = Path(staging)
            shutil.copyfile(ROOT / "macos" / ICON, stage / ICON)
            (stage / "Info.plist").write_bytes(plistlib.dumps(bundle))
            (stage / "Zuus").write_text(script)
            (stage / "Zuus").chmod(0o700)
            for path in (icon, info, launcher):
                (stage / path.name).replace(path)
        os.utime(info.parent.parent, None)
        print("ติดตั้งแล้ว", info.parent.parent)


if __name__ == "__main__":
    os.umask(0o077)
    import PySide6.QtWidgets
    import keyring
    import panel
    install()
    if "--stage" not in sys.argv:
        shortcut()
