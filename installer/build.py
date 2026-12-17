"""Build from an explicit source manifest. Never include runtime data or user profiles."""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "mt5-screen-trader"
FILES = Path(__file__).with_name('windows-files.txt').read_text(encoding='ascii').split()
SETUP = "ติดตั้ง Windows.cmd"
UNINSTALL = "ถอนการติดตั้ง Windows.cmd"
ZIP_FILES = (SETUP, UNINSTALL, "installer/setup-zip.ps1", "installer/windows-files.txt")


def build(test=False, output=None):
    version = (SOURCE / "VERSION").read_text(encoding="ascii").strip()
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    directory = output or ROOT / "dist"
    destination = directory / "NONG-ZUUS-Setup.exe"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "kit.zip"
        with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED) as kit:
            for name in FILES:
                src = SOURCE / name
                if src.is_symlink() or not src.resolve().is_relative_to(SOURCE.resolve()):
                    raise ValueError(name)
                kit.write(src,name)
        with zipfile.ZipFile(archive) as kit:
            if kit.testzip() or set(kit.namelist()) != set(FILES):
                raise ValueError("bad payload")
            if test:
                scratch = Path(tmp) / "test"
                kit.extractall(scratch)
                subprocess.run([sys.executable,"-B","-m","unittest","discover","-q"],
                               cwd=scratch,check=True)
        cs = Path(__file__).with_name("Setup.cs").read_text(encoding="utf-8")
        cs = cs.replace("@@HASH@@",hashlib.sha256(archive.read_bytes()).hexdigest().upper())
        (Path(tmp)/"Setup.cs").write_text(cs.replace("@@VERSION@@",version),encoding="utf-8-sig")
        subprocess.run([compiler,"/nologo","/target:exe","/platform:x64","/optimize+",
                        "/r:System.IO.Compression.dll","/r:System.Windows.Forms.dll",
                        "/resource:kit.zip,payload.zip","/out:"+str(destination),"Setup.cs"],
                       cwd=tmp,check=True)
    subprocess.run([destination,"--verify"],check=True)
    package = directory / "NONG-ZUUS-Windows.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as kit:
        for name in ZIP_FILES:
            kit.write(ROOT / name, name)
        for name in FILES:
            kit.write(SOURCE / name, "mt5-screen-trader/" + name)
    with zipfile.ZipFile(package) as kit:
        if kit.testzip() or len(kit.namelist()) != len(FILES) + len(ZIP_FILES):
            raise ValueError("bad setup ZIP")
    digests = [hashlib.sha256(file.read_bytes()).hexdigest() + "  " + file.name
               for file in (destination, package)]
    (directory / "SHA256SUMS.txt").write_text("\n".join(digests) + "\n", encoding="ascii")
    print(*digests, sep="\n")


if __name__ == "__main__":
    build("--test" in sys.argv[1:])
