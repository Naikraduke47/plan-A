"""Release maintainer tool, run with the Mac project venv. No private key in the checkout."""
from pathlib import Path
import argparse
import base64
from keyring.backends.macOS import Keyring
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
KEY = ("com.naikraduke.nong-zuus.update-publisher", "release-signing-v1")


def openssl(*args, data=None):
    return subprocess.run(["/usr/bin/openssl", *args], input=data, stdout=subprocess.PIPE,
                          check=True).stdout


def sign(path):
    private = Keyring().get_password(*KEY)
    if not private:
        raise ValueError("Missing publisher key in Keychain")
    signature = openssl("dgst", "-sha256", "-sign", "/dev/stdin", str(path), data=private.encode())
    path.with_suffix(".zip.sig").write_bytes(signature)


def initialize():
    ring = Keyring()
    if ring.get_password(*KEY):
        raise ValueError("Publisher key already exists")
    key = openssl("genrsa", "3072")
    cert = openssl("req", "-x509", "-new", "-sha256", "-key", "/dev/stdin", "-days", "3650",
                   "-subj", "/CN=NONG ZUUS Code Updates", "-outform", "DER", data=key)
    ring.set_password(*KEY, key.decode("ascii"))
    print(base64.b64encode(cert).decode("ascii"))  # public certificate only


def build(output):
    sys.path[:0] = [str(ROOT/"mt5-screen-trader"), str(ROOT/"macos")]
    import distribution
    import update_kit as kit
    revision = subprocess.check_output(["git","rev-parse","HEAD"], cwd=ROOT, text=True).strip()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        src = Path(temp)
        subprocess.run(["git","archive","--format=zip","-o",str(src/"src.zip"),revision], cwd=ROOT,check=True)
        with zipfile.ZipFile(src/"src.zip") as z:
            z.extractall(src)
        version = (src/"macos/VERSION").read_text().strip()
        if version != (src/"mt5-screen-trader/VERSION").read_text().strip():
            raise ValueError("Use one release version")
        (src/"macos/REVISION").write_text(revision+"\n",encoding="ascii")
        windows = (src/"installer/windows-files.txt").read_text().split()
        for platform, root, files in (("Mac",src,distribution.payload(src)),
                                      ("Windows",src/"mt5-screen-trader",windows)):
            path = output/kit.filename(platform)
            with zipfile.ZipFile(path,"w",zipfile.ZIP_DEFLATED) as z:
                for name in files:
                    z.write(root/name,name)
            sign(path)
            body = path.read_bytes()
            kit.verify(body,path.with_suffix(".zip.sig").read_bytes())
            kit.unpack(body,src/("test-"+platform),platform,version)
            print(platform,version,revision[:12],len(files))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--init-key", action="store_true")
    parser.add_argument("--out",type=Path,default=ROOT/"dist/updates")
    args = parser.parse_args()
    if args.init_key:
        initialize()
    else:
        build(args.out)
