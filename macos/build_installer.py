"""Build a Mac ZIP and universal setup DMG from the same allowlist. Developer ID signing is opt-in."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import distribution
from tempfile import TemporaryDirectory
import argparse
import hashlib
import plistlib
import subprocess

from runtime import ROOT
from updates import VERSION

NAME = "NONG-ZUUS-Setup-universal.dmg"


def run(*args):
    subprocess.run(args, check=True)


def payload(destination):
    # Only tracked application sources. Never package the checkout or its local data.
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    files = distribution.payload(ROOT)
    if set(files) - set(tracked):
        raise ValueError("stage all application files before building")
    expected = {name for name in tracked if Path(name).parent.as_posix() in ("macos","mt5-screen-trader")
                and name.endswith(".py") and not Path(name).name.startswith(("test","package_","build_","check.py"))}
    if expected - set(files):
        raise ValueError("update macos/payload.txt for " + str(expected - set(files)))
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    inputs = [*files, "macos/Installer.m", "macos/build_installer.py"]
    if subprocess.run(["git", "diff", "--quiet", revision, "--", *inputs], cwd=ROOT).returncode:
        raise ValueError("commit changes to Mac installer inputs before packaging")
    distribution.copy_payload(ROOT, destination)
    (destination / "macos/REVISION").write_text(revision + "\n", encoding="ascii")
    print("Git", revision, "Build", distribution.build_id(destination))


def build_zip(source, archive):
    names = distribution.payload(source)
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as kit:
        for name in names:
            kit.write(source / name, name)
    with ZipFile(archive) as kit:
        if kit.testzip() or kit.namelist() != names:
            raise ValueError("invalid Mac setup ZIP")
        for name in distribution.LAUNCHERS:
            if not (kit.getinfo(name).external_attr >> 16) & 0o100:
                raise ValueError("launcher must be executable: " + name)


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
        source = contents / "Resources/source"
        payload(source)
        icon = source / "macos" / distribution.ICON
        (contents / "Resources" / distribution.ICON).write_bytes(icon.read_bytes())
        (volume / ".VolumeIcon.icns").write_bytes(icon.read_bytes())
        archive = directory / "NONG-ZUUS-Setup-Mac.zip"
        build_zip(source, archive)
        print("ZIP SHA-256", hashlib.sha256(archive.read_bytes()).hexdigest())
        info = dict(CFBundleName="NONG ZUUS Setup", CFBundleIdentifier="com.naikraduke.nong-zuus.setup",
                    CFBundlePackageType="APPL", CFBundleIconFile=distribution.ICON,
                    CFBundleExecutable="Setup", LSMinimumSystemVersion="13.0",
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
        # hdiutil does not preserve the source folder’s custom-icon flag on the volume root.
        writable = Path(temp) / "setup.dmg"
        mount = Path(temp) / "mounted"
        mount.mkdir()
        run("/usr/bin/hdiutil", "create", "-fs", "HFS+", "-format", "UDRW",
            "-volname", "NONG ZUUS Setup", "-srcfolder", volume, writable)
        run("/usr/bin/hdiutil", "attach", "-nobrowse", "-mountpoint", mount, writable)
        try:
            run("/usr/bin/xcrun", "SetFile", "-a", "C", mount)
        finally:
            run("/usr/bin/hdiutil", "detach", mount)
        run("/usr/bin/hdiutil", "convert", writable, "-format", "UDZO", "-ov", "-o", image)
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
