"""Check public releases. Never execute downloads or pass local settings to GitHub."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

VERSION = Path(__file__).with_name("VERSION").read_text(encoding="ascii").strip()
REPO = "Naikraduke47/plan-A"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
NAME = "NONG-ZUUS-Setup.exe"
MAX_SIZE = 128 * 1024 * 1024


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    digest: str


def newer_release(data):
    import update_kit
    update = update_kit.select(data, "Windows", VERSION)
    if update:
        return update
    tag = data["tag_name"]
    if (data["draft"] is not False or data["prerelease"] is not False
            or not re.fullmatch(r"v?[0-9]{1,5}(?:\.[0-9]{1,5}){2}", tag)):
        raise ValueError("unexpected release")
    version = tag.removeprefix("v")
    if tuple(map(int,version.split("."))) <= tuple(map(int,VERSION.split("."))):
        return None
    asset, = [a for a in data["assets"] if a["name"] == NAME]
    expected = f"https://github.com/{REPO}/releases/download/{tag}/{NAME}"
    size = asset["size"]
    if (asset["browser_download_url"] != expected or type(size) is not int or not 0 < size <= MAX_SIZE
            or not re.fullmatch("sha256:[0-9a-f]{64}", asset.get("digest") or "")):
        raise ValueError("unverified installer")
    return Release(version, expected, size, asset["digest"][7:])


def check_version():
    try:
        with urlopen(LATEST, timeout=6) as response:
            if response.geturl() != LATEST:
                raise ValueError
            release = newer_release(json.loads(response.read(1024*1024)))
        return (f"มีรุ่น {release.version}" if release else "ยังไม่พบรุ่นใหม่กว่า", release)
    except HTTPError as exc:
        if exc.code == 404:
            return "ยังไม่มีรุ่นเผยแพร่ที่เข้าถึงได้", None
    except (OSError, TypeError, KeyError, ValueError):
        pass
    return "ตรวจรุ่นไม่ได้ ตรวจอินเทอร์เน็ตหรือไฟล์เผยแพร่", None


def download(release, directory):
    directory.mkdir(exist_ok=True, parents=True)
    target = directory / NAME
    digest = hashlib.sha256()
    with urlopen(release.url, timeout=25) as response:
        dest = urlsplit(response.geturl())
        if dest.scheme != "https" or dest.netloc not in {"github.com", "release-assets.githubusercontent.com"}:
            raise ValueError("unexpected asset host")
        temp = NamedTemporaryFile(dir=directory, delete=False, suffix=".part")
        try:
            with temp:
                remaining = release.size
                while remaining:
                    block = response.read(min(65536,remaining))
                    if not block:
                        raise ValueError("truncated download")
                    temp.write(block)
                    digest.update(block)
                    remaining -= len(block)
                if response.read(1) or digest.hexdigest() != release.digest:
                    raise ValueError("installer mismatch")
            os.replace(temp.name,target)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return target
