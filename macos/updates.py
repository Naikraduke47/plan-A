"""Mac release checks. Only GitHub release assets, never main or the Windows EXE."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

import sys
from runtime import ROOT, CORE

sys.path.append(str(CORE))
import update_kit

VERSION = (ROOT / "macos" / "VERSION").read_text(encoding="ascii").strip()
REPO = "Naikraduke47/plan-A"
PAGE = f"https://github.com/{REPO}/releases"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
LIMIT = 128 * 1024 * 1024


@dataclass(frozen=True)
class Asset:
    version: str
    name: str
    url: str
    size: int
    sha256: str


def select_release(data, machine):
    update = update_kit.select(data, "Mac", VERSION)
    if update:
        return f"มีรุ่น {update.version} พร้อมติดตั้ง", update
    tag = data["tag_name"]
    if (data["draft"] is not False or data["prerelease"] is not False
            or not re.fullmatch(r"v?[0-9]{1,5}(?:\.[0-9]{1,5}){2}", tag)):
        raise ValueError("invalid release")
    version = tag.removeprefix("v")
    if tuple(map(int, version.split("."))) <= tuple(map(int, VERSION.split("."))):
        return "ยังไม่มี Release ใหม่กว่ารุ่นที่ใช้", None
    if machine not in ("arm64", "x86_64"):
        return "ยังไม่รองรับสถาปัตยกรรมนี้", None
    for arch in (machine, "universal"):
        name = f"NONG-ZUUS-Setup-{arch}.dmg"
        matches = [a for a in data["assets"] if a["name"] == name]
        if not matches:
            continue
        asset, = matches
        url = f"{PAGE}/download/{tag}/{name}"
        size = asset["size"]
        digest = asset.get("digest") or ""
        if (asset["browser_download_url"] != url or type(size) is not int or not 0 < size <= LIMIT
                or not re.fullmatch("sha256:[0-9a-f]{64}", digest)):
            raise ValueError("invalid asset")
        return (f"มีรุ่น {version} • {arch} • {size:,} ไบต์",
                Asset(version, name, url, size, digest[7:]))
    return f"Release {version} ไม่มีตัวติดตั้งสำหรับ Mac {machine}", None


def check():
    try:
        with urlopen(LATEST, timeout=7) as r:
            if r.geturl() != LATEST:
                raise ValueError("invalid URL")
            return select_release(json.loads(r.read(1024 * 1024)), platform.machine())
    except HTTPError as exc:
        exc.close()
        if exc.code == 404:
            return "ยังไม่มี Release สาธารณะที่เข้าถึงได้", None
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return "ตรวจรุ่นไม่ได้ กรุณาตรวจอินเทอร์เน็ตหรือข้อมูล Release", None


def verify_signature(path):
    for args in (["/usr/bin/codesign", "--verify", "--strict"],
                 ["/usr/sbin/spctl", "--assess", "--type", "open", "--context", "context:primary-signature"]):
        subprocess.run([*args, str(path)], check=True, timeout=45, capture_output=True)


def download(asset, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / asset.name
    tmp = NamedTemporaryFile(dir=directory, suffix=".dmg", delete=False)
    try:
        with tmp, urlopen(asset.url, timeout=25) as response:
            url = urlsplit(response.geturl())
            if url.scheme != "https" or url.netloc not in ("github.com", "release-assets.githubusercontent.com"):
                raise ValueError("invalid asset host")
            digest = hashlib.sha256()
            size = 0
            while block := response.read(65536):
                size += len(block)
                if size > asset.size:
                    raise ValueError("oversized")
                tmp.write(block)
                digest.update(block)
            if size != asset.size or digest.hexdigest() != asset.sha256:
                raise ValueError("incorrect size or SHA-256")
        verify_signature(tmp.name)
        os.replace(tmp.name, target)
        return target
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def install_update(asset):
    """Run while the current panel owns panel.lock. Profile, Wine prefix and Keychain stay in place."""
    from tempfile import TemporaryDirectory
    import install

    def switch(root, py):
        def activate(commit):
            install.ensure_idle()
            install.activate(root, commit=commit)
        update_kit.handover([py, "-B", "macos/panel.py"], root, activate)

    with install.exclusive(install.SUPPORT / "demo.lock"), TemporaryDirectory() as temp:
        install.ensure_idle()
        source = Path(temp).resolve() / "release"
        update_kit.prepare(asset, source, "Mac", VERSION)
        install.deploy(source, switch=switch)
