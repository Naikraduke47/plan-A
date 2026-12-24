"""Installed files are private to this user. Never recurse through a link."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat


ICON = "NongZuus.icns"
LAUNCHERS = ("ติดตั้ง Mac.command", "ถอนการติดตั้ง Mac.command")
# Older installed versions have recorded hashes under the original names.
# Accept those names only when removing files from an existing receipt.
LEGACY_LAUNCHERS = ("Setup Bot.command", "Uninstall Bot.command")


def payload(source):
    names = (source / "macos/payload.txt").read_text(encoding="utf-8").splitlines()
    required = {*LAUNCHERS, "macos/payload.txt", "macos/" + ICON,
                "macos/requirements.txt", "macos/README.md", "macos/VERSION", "macos/REVISION", "mt5-screen-trader/VERSION",
                "mt5-screen-trader/ngrok-record-only.yml", "mt5-screen-trader/demo-target.example.json",
                "mt5-screen-trader/TradingView-test.json"}
    required.update("macos/" + name + ".py" for name in
                    ("bridge", "install", "panel", "readiness", "runtime", "setup", "setup_guide", "mac_accounts",
                     "wine_profile", "account_table", "uninstall", "timed_demo", "distribution", "mac_service", "session_review"))
    required.update("mt5-screen-trader/" + name + ".py" for name in
                    ("agent_demo", "mt5_accounts", "mt5_labels", "mt5_worker", "self_service", "setup_history", "entry_price", "entry_report", "panel_state", "stop_fallback"))
    if not required.issubset(names) or len(names) != len(set(names)):
        raise ValueError("incomplete payload")
    for name in names:
        if name not in required and not re.fullmatch(r"(macos|mt5-screen-trader)/[a-zA-Z0-9_]+\.py", name):
            raise ValueError("unexpected file")
        src = source / name
        if src.resolve() != source.resolve() / name or not src.is_file():
            raise ValueError("missing or linked source: " + name)
        if name in LAUNCHERS:
            script = src.read_bytes()
            if not script.startswith(b"#!/bin/zsh\n") or b"\r" in script:
                raise ValueError("invalid Mac launcher: " + name)
    return names


def revision(source):
    value = (source / "macos/REVISION").read_text(encoding="ascii").strip()
    return value[:12] if re.fullmatch(r"[0-9a-f]{40}", value) else "source"


def build_id(source):
    # Compare source and packaged code independently of the Git revision stamp.
    h = hashlib.sha256()
    for name in sorted(set(payload(source)) - {"macos/REVISION"}):
        h.update(name.encode("utf-8") + b"\0" + bytes.fromhex(digest(source / name)))
    return h.hexdigest()[:12]


def copy_payload(source, target):
    import shutil
    for name in payload(source):
        dst = target / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dst)
        if name.endswith(".command"):
            dst.chmod(0o755)
        if digest(dst) != digest(source / name):
            raise ValueError("copy verification failed")


def check(path):
    if path.is_symlink() or (path.exists() and (path.stat().st_uid != os.getuid()
                            or (path.is_file() and path.stat().st_nlink != 1))):
        raise ValueError("unsafe file owner or link")
    if path.resolve() != path.absolute():
        raise ValueError("unexpected path")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(path):
    st = path.lstat()
    if st.st_uid != os.getuid() or st.st_nlink != 1:
        return None
    if stat.S_ISLNK(st.st_mode):
        return "link:" + os.readlink(path)
    if stat.S_ISREG(st.st_mode):
        return digest(path)


def launcher_groups():
    # Keep Desktop first: existing launcher.json files contain just its plist and script.
    for location in ("Desktop", "Applications"):
        base = Path.home() / location / "NONG ZUUS.app/Contents"
        yield (base / "Info.plist", base / "MacOS/Zuus", base / "Resources" / ICON)


def icon_files():
    return [path for group in launcher_groups() for path in group]


def receipt(root):
    return root.parent / (root.name + ".json")


def record(root):
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_file():
            value = fingerprint(path)
            if value:
                files[path.relative_to(root).as_posix()] = value
        elif path.is_dir():
            files[path.relative_to(root).as_posix()] = "directory"
    with receipt(root).open("x") as f:
        json.dump(files, f)


def remove_files(root, files):
    pending = set()
    kept = 0
    for name, value in files.items():
        rel = PurePosixPath(name)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise ValueError("invalid manifest path")
        path = root / rel
        if path.parent.resolve() != path.parent or path.parent.relative_to(root).parts != rel.parts[:-1]:
            kept += 1
            continue
        try:
            if value == "directory":
                if path.is_dir() and not path.is_symlink() and path.stat().st_uid == os.getuid():
                    pending.add(path)
                else:
                    kept += 1
                continue
            actual = fingerprint(path)
            if not actual or actual != value:
                kept += 1
                continue
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            kept += 1
    for directory in sorted(pending, key=lambda p: -len(p.parts)):
        try:
            if directory.resolve() == directory and directory.stat().st_uid == os.getuid():
                directory.rmdir()
        except OSError:
            pass
    return kept


def uninstall(support):
    versions = support / "versions"
    check(support)
    check(versions)
    if not versions.is_dir():
        return 0
    kept = 0
    for manifest in versions.glob("mac-*.json"):
        check(manifest)
        if not re.fullmatch(r"mac-[a-z0-9_]{8}\.json", manifest.name):
            continue
        root = manifest.with_suffix("")
        check(root)
        files = json.loads(manifest.read_text())
        if any(name not in (*LAUNCHERS, *LEGACY_LAUNCHERS, "macos","mt5-screen-trader",".venv") and
               not name.startswith(("macos/", "mt5-screen-trader/", ".venv/")) for name in files):
            raise ValueError("unexpected manifest")
        kept += remove_files(root, files)
        manifest.unlink()
        try:
            root.rmdir()
        except OSError:
            kept += 1
    icon = support / "launcher.json"
    check(icon)
    if icon.is_file():
        hashes = json.loads(icon.read_text())
        if not isinstance(hashes, list) or len(hashes) not in (2, len(icon_files())):
            return kept + 1
        for group in launcher_groups():
            if not hashes:
                break
            expected, hashes = hashes[:len(group)], hashes[len(group):]
            paths = group[:len(expected)]
            if not all(p.is_file() and p.resolve() == p and fingerprint(p) == h and h
                       for p, h in zip(paths, expected)):
                kept += 1
                continue
            for path in reversed(paths):
                path.unlink()
            base = paths[0].parent
            for folder in [p.parent for p in paths[1:]] + [base, base.parent]:
                try:
                    folder.rmdir()
                except OSError:
                    kept += 1
        icon.unlink()
    return kept
