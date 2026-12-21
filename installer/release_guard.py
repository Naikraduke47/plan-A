"""Check the exact public Git trees and release bytes. Report locations, never matching text."""
import hashlib
import io
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DENY = re.compile(
    r"(?i)(?:^|/)(?:customer|customers|private|receiver|setup-history|\.venv|\.env[^/]*|"
    r"demo-target\.json|trade-target[^/]*\.json|route\.key|webhook-url\.txt|ngrok(?:-cli-domain\.txt|"
    r"-token\.dpapi|\.ya?ml)|install-result-[^/]*|[^/]*(?:indicator|pinescript|\.pine\b|planb-v[23]-market)[^/]*)(?:/|$)"
)
RULES = {
    "email": r"[\w.+-]+@(?!users\.noreply\.github\.com\b|(?:[\w-]+\.)*example\.(?:org|com)\b)[\w.-]+\.[a-z]{2,}",
    "local profile": r"(?:[a-z]:[\\/]+users[\\/]+|/users/|/home/)[\w.-]+",
    "private key": r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    "token": r"(?:\bgh[pousr]_|\bgithub_pat_|\bxox[baprs]-|\bAKIA|\bASIA|\bsk-(?:proj-)?|\bAIza|\bglpat-)[a-z0-9_-]{14,}",
    "credential": r"""(?:password|authtoken|api[_-]?key|access[_-]?token|secret)["']?\s*[:=]\s*["'](?!fake-token["'])[^\s"']{8,}["']""",
    "webhook": r"(?:[a-z0-9-]+\.ngrok(?:-free)?\.(?:dev|app|io)\b|/tv/[a-z0-9_+-]{14,}|https?://[^\s/]+:[^\s/@]+@)",
    "plain credential": r"(?:password|authtoken|api[_-]?key|access[_-]?token|secret)\s*[:=]\s*(?!ConvertTo-SecureString\s+\()[a-z0-9_-]{16,}(?:\s|$)",
    "account": r"""(?:\blogin|account_id|account_number|เลขบัญชี)["']?\s*[:=]\s*["']?(?!(?:12345678|9999999)\b)\d{6,13}\b""",
    "phone": r"(?<!\w)(?:\+66|0)[689]\d[- ]?\d{3}[- ]?\d{4}(?!\w)",
    "Pine": r"//@version\s*=|(?:^|[;\s])(?:strategy|indicator|study|plot(?:shape|char|candle)?|alertcondition|"
            r"alert|request\.security|ta\.\w+|strategy\.\w+|input\.\w+|(?:line|label)\.new)\s*\(\s*[^)\s]|"
            r"\b(?:alert[M]sg|alert\.freq_\w+|syminfo\.\w+|barstate\.\w+|timeframe\.period)\b",
}
CHECKS = {k:re.compile(v, re.I | re.M) for k,v in RULES.items()}


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT)


def check_text(text, where):
    for kind,pattern in CHECKS.items():
        hit = pattern.search(text)
        if hit:
            line = text.count("\n",0,hit.start())+1
            raise ValueError(f"Review {kind} at {where}:{line} before publishing")


def check_file(name, body):
    check_text(name, "file name")
    if DENY.search(name) or "\\" in name or ".." in name.split("/") or name.startswith("/"):
        raise ValueError("Private or invalid file name in package or source tree")
    if name == "macos/NongZuus.icns" and body.startswith(b"icns"):
        # Known visual asset. Require manual review whenever the binary changes.
        if hashlib.sha256(body).hexdigest() == "b8b5fa0cf9790227e0384565ed554624d98c4ec754e108f9f619bebfd1eedb1f":
            return
        raise ValueError("Review the app icon and its metadata")
    text_types = {".py",".txt",".md",".ps1",".cs",".json",".m",".swift",".command",".cmd",".yml"}
    if (Path(name).suffix.lower() not in text_types and
            Path(name).name not in {"VERSION","REVISION",".gitignore",".gitattributes"}):
        raise ValueError("Review unrecognized file type before publishing")
    if b"\x00" in body:
        raise ValueError("Unexpected binary file")
    check_text(body.decode("utf-8-sig"),name)


def check_tree(revision, seen):
    for row in git("ls-tree","-rz",revision).split(b"\0"):
        if not row:
            continue
        meta,raw_name = row.split(b"\t",1)
        mode,kind,oid = meta.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise ValueError("Unexpected link or submodule")
        if (raw_name,oid) not in seen:
            check_file(raw_name.decode(),git("cat-file","blob",oid.decode()))
            seen.add((raw_name,oid))


def check_commits(base, revision):
    seen = set()
    commits = git("rev-list",base+".."+revision).decode().splitlines()
    for commit in commits:
        meta = git("show","-s","--format=%an%x00%ae%x00%cn%x00%ce%x00%B",commit).decode()
        author,email,committer,address,message = meta.split("\0",4)
        for name,mail in ((author,email),(committer,address)):
            if not re.fullmatch(r"[a-zA-Z0-9-]{1,39}",name) or not re.fullmatch(
                    r"(?:[0-9]+\+)?"+re.escape(name)+r"@users\.noreply\.github\.com",mail,re.I):
                raise ValueError(f"Use public GitHub handle and noreply for author and committer on {commit[:8]}")
        check_text(message,commit[:8])
        check_tree(commit,seen)
    if not commits:
        check_tree(revision,seen)
    print(f"Privacy check: {len(commits)} outgoing commits, {len(seen)} source entries")


def check_archive(body):
    with zipfile.ZipFile(io.BytesIO(body)) as kit:
        if len(set(kit.namelist())) != len(kit.namelist()) or kit.testzip():
            raise ValueError("Invalid release archive")
        for name in kit.namelist():
            check_file(name,kit.read(name))


if __name__ == "__main__":
    check_commits("origin/main","HEAD")
