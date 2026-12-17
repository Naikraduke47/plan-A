"""Build an allowlisted universal setup DMG. Developer ID signing is opt-in."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import hashlib
import plistlib
import shutil
import subprocess

from runtime import ROOT
from updates import VERSION

NAME = "NONG-ZUUS-Setup-universal.dmg"


def run(*args):
    subprocess.run(args, check=True)


def payload(destination):
    # Only tracked application sources. Never package the checkout or its local data.
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    files = ["Setup Bot.command", "macos/README.md", "macos/requirements.txt",
             "mt5-screen-trader/VERSION", "mt5-screen-trader/ngrok-record-only.yml",
             "mt5-screen-trader/demo-target.example.json", "mt5-screen-trader/TradingView-test.json"]
    for name in tracked:
        path = Path(name)
        if (path.parent.as_posix() in {"macos", "mt5-screen-trader"} and path.suffix == ".py"
                and path.name != "check.py" and not path.name.startswith(("test", "package_", "build_"))):
            files.append(name)
    for required in ("install", "panel", "updates", "runtime", "bridge", "setup", "wine_profile", "wine_navigator", "mac_accounts", "account_table"):
        if f"macos/{required}.py" not in files:
            raise ValueError("stage all installer sources before building")
    if "mt5-screen-trader/mt5_accounts.py" not in files:
        raise ValueError("missing shared account rules")
    for name in files:
        src = ROOT / name
        if src.is_symlink() or not src.is_file():
            raise ValueError(name)
        dst = destination / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if name.endswith(".command"):
            dst.chmod(0o755)


def build(directory, identity=None, profile=None):
    if profile and not identity:
        raise ValueError("Developer ID required for notarization")
    directory.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as temp:
        volume = Path(temp) / "image"
        app = volume / "NONG ZUUS Setup.app"
        contents = app / "Contents"
        binary = contents / "MacOS/Setup"
        binary.parent.mkdir(parents=True)
        payload(contents / "Resources/source")
        info = dict(CFBundleName="NONG ZUUS Setup", CFBundleIdentifier="com.naikraduke.nong-zuus.setup",
                    CFBundlePackageType="APPL", CFBundleExecutable="Setup", LSMinimumSystemVersion="13.0",
                    CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION)
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        run("/usr/bin/xcrun", "clang", "-arch", "arm64", "-arch", "x86_64", "-mmacosx-version-min=13.0",
            "-fobjc-arc", "-framework", "Cocoa", ROOT / "macos/Installer.m", "-o", binary)
        sign = ["/usr/bin/codesign", "--force", "--sign", identity or "-"]
        if identity:
            sign.extend(["--timestamp", "--options", "runtime"])
        run(*sign, app)
        run("/usr/bin/codesign", "--verify", "--strict", app)
        image = directory / NAME
        run("/usr/bin/hdiutil", "create", "-ov", "-fs", "HFS+", "-format", "UDZO",
            "-volname", "NONG ZUUS Setup", "-srcfolder", volume, image)
        if identity:
            run(*sign, image)
        if profile:
            run("xcrun", "notarytool", "submit", image, "--keychain-profile", profile, "--wait")
            run("xcrun", "stapler", "staple", image)
        run("/usr/bin/hdiutil", "verify", image)
        print("SHA-256", hashlib.sha256(image.read_bytes()).hexdigest())
        print("Developer ID signed" if identity else "LOCAL BUILD ONLY - no Developer ID or notarization")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--identity")
    parser.add_argument("--notary-profile")
    args = parser.parse_args()
    build(ROOT / "dist", args.identity, args.notary_profile)
