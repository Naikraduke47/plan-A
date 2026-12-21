"""Signed application-only updates. Never extract into a profile or a running version."""
import base64
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import ZipFile

REPO = "Naikraduke47/plan-A"
# Project signing certificate (public DER). Independent of the GitHub account.
CERT = (
    "MIIDvjCCAiYCCQCpr3mtV67F7DANBgkqhkiG9w0BAQsFADAhMR8wHQYDVQQDDBZOT05HIFpVVVMgQ29kZSBVcGRhdGVzMB4X"
    "DTI2MTIyMTA3MDUwNVoXDTM2MTIxODA3MDUwNVowITEfMB0GA1UEAwwWTk9ORyBaVVVTIENvZGUgVXBkYXRlczCCAaIwDQYJ"
    "KoZIhvcNAQEBBQADggGPADCCAYoCggGBAPKRa7iqNWTPRZ+gW+1u6fVUPIQYSbdRQcvxtb6hbkjLCyhtczfbwOgHnNdhM+8x"
    "YN6UQJJvR7C0U0MV0pYhWPeY+3Vbc9JkFPwT/5yF2Y7cxa0nDYVuaCRSWDIel0aqLL8u4ZToK5sSIG/u2bbaELEZvacxjXLP"
    "y75AIMjbsEEhKvWCaEHKFZHHwUStLCLT3otGobu0zDqD7v4fNekHFX55aet27noo1QLJIXEbs0lF99bsRi5HK3nLxs23cSVY"
    "3BWVXimbmft4aBc63aTNfqxRSxidiSCZYHwnuas4pjPPlxmWM5MuwI1sd5xcvM9ehv48Yk/cWpfJF6l/qIFIvFMKJYVO/ig8"
    "cwEuUUPyLR54ufJqrzNplNCiEHHzwjOg2xCDpwukHeVUHHMYUu8yoLiibCQqNrJOyhGTZtH6G/hQOH+/X5aIqLrslAfztDYI"
    "UEhWpTxtGtQGT9uZwMR4Yp6rBVVmNKis8b4zd1ja4xqtfPSCqaAzqbnEdntlVbbNjwIDAQABMA0GCSqGSIb3DQEBCwUAA4IB"
    "gQCL+s3tig3j8KdixRA5mgarBjMVEp7JV7gg+XAoqX+kY0udo8RaQ4yzqC+Zva1Z6/eQw85thx9FMoY/ph1pQOnELzusSgFl"
    "qI23ud4bAcFXkMXRQLB0+acSqYt2YEFn6qfZNCpHt65+DfphTguhM+k8wEQA2ieZrHqiq/8RwQJ9aI1Zlyuu1skKRVtnn+O8"
    "7XOh1g9CTbNGOl4DLHGujIOCwQUHFUKn0cICSVf710oACSBK8/Dss06PQfN/DN1yad8nKRv5SgkmBrIP+wxFXm0a0CUNu4U+"
    "OKlnx/hnyEcBNLE4li7oU4DPpgEF92zv41aDlq/jycmTdmdC/l3Vwn13kq7DKWdXzYtNkBFDuCVFvVMD5jQWMkUyK+/4w7Dw"
    "ZYVV9eC1OgnvjSlz+jBN1/wWeKdAo+wMsq1bu/bBm+RNyHYTN2a4hzyjGANJ+troMXWTTpTtP6zuJuoAlNUH4q46CJ1atp3f"
    "NYycfZ+JEv0hRBUXrcjqzdwcK9v6CzZzocA="
)


@dataclass(frozen=True)
class File:
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Update:
    version: str
    platform: str
    archive: File
    signature: File


def filename(platform):
    if platform not in ("Mac", "Windows"):
        raise ValueError("unknown platform")
    return f"NONG-ZUUS-Update-{platform}.zip"


def select(data, platform, current):
    tag = data["tag_name"]
    if (data["draft"] is not False or data["prerelease"] is not False
            or not re.fullmatch(r"v?[0-9]{1,5}(?:\.[0-9]{1,5}){2}", tag)):
        raise ValueError("invalid release")
    version = tag.removeprefix("v")
    if tuple(map(int, version.split("."))) <= tuple(map(int, current.split("."))):
        return None
    name = filename(platform)
    def asset(key, limit):
        item, = [a for a in data["assets"] if a["name"] == key]
        url = f"https://github.com/{REPO}/releases/download/{tag}/{key}"
        size = item["size"]
        digest = item.get("digest") or ""
        if (item["browser_download_url"] != url or type(size) is not int or not 0 < size <= limit
                or not re.fullmatch("sha256:[0-9a-f]{64}", digest)):
            raise ValueError("invalid update metadata")
        return File(url, size, digest[7:])
    if not any(a["name"] in (name, name+".sig") for a in data["assets"]):
        return None
    return Update(version, platform, asset(name, 16 << 20), asset(name+".sig", 4096))


def fetch(asset):
    with urlopen(asset.url, timeout=30) as response:
        target = urlsplit(response.geturl())
        if target.scheme != "https" or target.netloc not in {"github.com", "release-assets.githubusercontent.com"}:
            raise ValueError("unexpected host")
        body = response.read(asset.size + 1)
    if len(body) != asset.size or hashlib.sha256(body).hexdigest() != asset.sha256:
        raise ValueError("update digest mismatch")
    return body


def powershell():
    return Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"


def verify(body, signature):
    """Verify the exact bytes that will be unpacked, using OS-provided tools."""
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/"signature").write_bytes(signature)
        (root/"update.zip").write_bytes(body)
        (root/"publisher.cer").write_bytes(base64.b64decode(CERT, validate=True))
        def run(*args):
            return subprocess.run(args, cwd=root, check=True, timeout=30, capture_output=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        if sys.platform == "darwin":
            public = run("/usr/bin/openssl","x509","-inform","DER","-in","publisher.cer","-pubkey","-noout")
            (root/"public.pem").write_bytes(public)
            run("/usr/bin/openssl","dgst","-sha256","-verify","public.pem","-signature","signature","update.zip")
        elif sys.platform == "win32":
            run(powershell(), "-NoProfile", "-NonInteractive", "-Command", """
                $ErrorActionPreference = 'Stop'
                $cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
                    [IO.File]::ReadAllBytes('publisher.cer'))
                $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert)
                if (!$rsa.VerifyData([IO.File]::ReadAllBytes('update.zip'), [IO.File]::ReadAllBytes('signature'),
                        [System.Security.Cryptography.HashAlgorithmName]::SHA256,
                        [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)) { exit 1 }
            """)
        else:
            raise ValueError("unsupported platform")


def unpack(body, root, platform, version):
    """Only accepts a new directory. Do not follow links, duplicate names or Windows aliases."""
    root.mkdir(mode=0o700)
    mac = platform == "Mac"
    prefix = "macos/" if mac else ""
    allowed = r"(?:macos|mt5-screen-trader)/" if mac else r"(?:test_fixtures/)?"
    launchers = {"ติดตั้ง Mac.command", "ถอนการติดตั้ง Mac.command"} if mac else set()
    with ZipFile(io.BytesIO(body)) as archive:
        seen = set()
        if len(archive.infolist()) > 400 or sum(i.file_size for i in archive.infolist()) > 64 << 20:
            raise ValueError("package too large")
        for item in archive.infolist():
            name = item.filename
            if (name != item.orig_filename or name.casefold() in seen or stat.S_ISLNK(item.external_attr >> 16)
                    or (name not in launchers and not re.fullmatch(allowed + r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*", name))
                    or re.fullmatch(r"(?i:con|prn|aux|nul|com\d|lpt\d)", Path(name).name.split(".")[0])):
                raise ValueError("unsafe member")
            seen.add(name.casefold())
            target = root/name
            target.parent.mkdir(exist_ok=True)
            with target.open("xb") as f:
                f.write(archive.read(item))
            if name in launchers:
                target.chmod(0o700)
    if (root/prefix/"VERSION").read_text(encoding="ascii").strip() != version:
        raise ValueError("wrong release version")
    required = (["macos/panel.py","macos/install.py","mt5-screen-trader/update_kit.py"] if mac
                else ["bot_status.py","desktop_panel.py","windows_update.py","update_kit.py","uninstall.ps1"])
    if not all((root/name).is_file() for name in required):
        raise ValueError("incomplete release")


def prepare(update, root, platform, current):
    if (not isinstance(update, Update) or update.platform != platform
            or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2}", update.version)
            or tuple(map(int, update.version.split("."))) <= tuple(map(int, current.split(".")))):
        raise ValueError("wrong platform or stale release")
    body = fetch(update.archive)
    verify(body, fetch(update.signature))
    unpack(body, root, platform, update.version)


def _windows_closed_port(port):
    # Never enable SO_REUSEADDR on Windows. Only a confirmed TIME_WAIT with
    # no listener or other local TCP state may override an exclusive bind error.
    command = """
        $ErrorActionPreference = 'Stop'
        $tcp = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties()
        $closed = $false
        foreach ($connection in $tcp.GetActiveTcpConnections()) {
            if ($connection.LocalEndPoint.Port -ne $port) { continue }
            if ($connection.State -ne 'TimeWait') { exit 1 }
            $closed = $true
        }
        if (!$closed -or $port -in $tcp.GetActiveTcpListeners().Port) { exit 1 }
        exit 0
    """
    result = subprocess.run([powershell(), "-NoProfile", "-NonInteractive", "-Command",
                             f"$port = {int(port)}\n" + command], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
    return result.returncode == 0


def _check_idle_port(port):
    with socket.socket() as sock:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            if (sys.platform != "win32" or getattr(exc, "winerror", None) not in (10048, 10013)
                    or not _windows_closed_port(port)):
                raise


def idle_ports():
    for port in (8765, 4040):
        _check_idle_port(port)


def ready():
    """A child started by an updater must wait until the parent commits the switch."""
    if "--after-update" not in sys.argv:
        return False
    # The old process closes its read end after the handshake.
    print("ZUUS-READY", flush=True)
    sys.stdout = open(os.devnull, "w")
    if sys.stdin.readline().strip() != "GO":
        raise SystemExit(1)
    return True


def handover(command, root, activate):
    import threading
    child = subprocess.Popen([*command, "--after-update"], cwd=root, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = []
    reader = threading.Thread(target=lambda: lines.append(child.stdout.readline()), daemon=True)
    try:
        reader.start()
        reader.join(timeout=40)
        if lines != ["ZUUS-READY\n"] or child.poll() is not None:
            raise RuntimeError("new panel failed to initialize")
        def commit():
            child.stdin.write("GO\n")
            child.stdin.flush()
        activate(commit)
    except BaseException:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)
        raise
    finally:
        child.stdin.close()
        child.stdout.close()
