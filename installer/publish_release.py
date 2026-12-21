"""Prepare both desktop updates on the signing Mac. Publishing requires --publish."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

import release_guard as guard

ROOT = guard.ROOT
REPO = "Naikraduke47/plan-A"
SETUP = ["ติดตั้ง Windows.cmd", "ถอนการติดตั้ง Windows.cmd",
         "installer/setup-zip.ps1", "installer/windows-files.txt"]


def run(*cmd):
    return subprocess.check_output(cmd, cwd=ROOT, text=True).strip()


def latest():
    return json.loads(run("gh", "api", f"repos/{REPO}/releases/latest"))


def version_tuple(version):
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2}", version):
        raise ValueError("Expected X.Y.Z")
    return tuple(map(int, version.split(".")))


def build(out, sha):
    import build_updates
    build_updates.build(out)
    import build_installer
    import distribution
    import update_kit as kit

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)/"src"
        build_installer.payload(src)
        if (src/"macos/REVISION").read_text().strip() != sha:
            raise ValueError("HEAD changed")
        build_installer.build_zip(src, out/"NONG-ZUUS-Setup-Mac.zip")
        with zipfile.ZipFile(out/kit.filename("Mac")) as z:
            if any((src/n).read_bytes() != z.read(n) for n in distribution.payload(src)):
                raise ValueError("Mac packages differ")

    with zipfile.ZipFile(out/kit.filename("Windows")) as z, zipfile.ZipFile(
            out/"NONG-ZUUS-Windows.zip", "w", zipfile.ZIP_DEFLATED) as package:
        for name in SETUP:
            package.writestr(name, guard.git("show", sha+":"+name))
        for name in z.namelist():
            package.writestr("mt5-screen-trader/"+name, z.read(name))

    files = sorted(out.iterdir())
    expected = {"NONG-ZUUS-Setup-Mac.zip", "NONG-ZUUS-Windows.zip"}
    for platform in ("Mac", "Windows"):
        expected.update([kit.filename(platform), kit.filename(platform)+".sig"])
    if {p.name for p in files} != expected:
        raise ValueError("Unexpected release contents")
    for path in files:
        if path.suffix == ".zip":
            guard.check_archive(path.read_bytes())
    sums = out/"SHA256SUMS.txt"
    sums.write_text("".join(digest(f)+"  "+f.name+"\n" for f in files), encoding="ascii")
    guard.check_file(sums.name, sums.read_bytes())
    return files+[sums]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(sha, tag, previous, files):
    import update_kit as kit
    info = latest()
    if info["tag_name"] != tag or len(info["assets"]) != len(files):
        raise ValueError("Check latest release before retrying")
    if {a["name"]:a["digest"] for a in info["assets"]} != {p.name:"sha256:"+digest(p) for p in files}:
        raise ValueError("GitHub asset digest mismatch")
    for ref in ("refs/tags/"+tag, "refs/heads/main"):
        if run("git", "ls-remote", "origin", ref).split() != [sha, ref]:
            raise ValueError("Published revision differs")
    with tempfile.TemporaryDirectory() as tmp:
        for platform in ("Mac", "Windows"):
            update = kit.select(info, platform, previous)
            kit.prepare(update, Path(tmp)/platform, platform, previous)
            print(platform, update.version, "download and signature OK")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("notes", type=Path)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    notes = args.notes.read_text(encoding="utf-8").strip()
    if not notes:
        raise ValueError("Missing release notes")
    guard.check_text(notes, "release notes")
    for flag in ([], ["--push"]):
        if run("git", "remote", "get-url", *flag, "--all", "origin") not in {
                "https://github.com/"+REPO+".git", "https://github.com/"+REPO, "git@"+"github.com:"+REPO+".git"}:
            raise ValueError("Check origin")
    run("git", "fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
    base = run("git", "rev-parse", "origin/main")
    sha = run("git", "rev-parse", "HEAD")
    run("git", "merge-base", "--is-ancestor", base, sha)
    run("git", "diff", "--exit-code", "--quiet", sha, "--", "installer", "macos", "mt5-screen-trader/update_kit.py")
    guard.check_commits(base, sha)
    previous = latest()["tag_name"].removeprefix("v")
    version = run("git", "show", sha+":macos/VERSION")
    tag = "v"+version
    if version_tuple(version) <= version_tuple(previous) or run("git", "ls-remote", "origin", "refs/tags/"+tag):
        raise ValueError("Expected a new, unused version")
    with tempfile.TemporaryDirectory() as tmp:
        files = build(Path(tmp)/"assets", sha)
        print(tag, sha, len(files), "assets checked", flush=True)
        if not args.publish:
            return
        if run("git", "ls-remote", "origin", "refs/heads/main").split()[0] != base:
            raise ValueError("Remote main changed, review again")
        run("git", "-c", "push.followTags=false", "push", "origin", sha+":refs/heads/main")
        print(run("gh", "release", "create", tag, "-R", REPO, "--target", sha, "--latest",
                  "--title", "NONG ZUUS "+version, "--notes", notes, *map(str, files)), flush=True)
        verify(sha, tag, previous, files)


if __name__ == "__main__":
    main()
