import base64
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import update_kit as kit


def asset(name, data):
    return dict(name=name, size=len(data), digest="sha256:"+hashlib.sha256(data).hexdigest(),
                browser_download_url=f"https://github.com/{kit.REPO}/releases/download/v99.0.0/{name}")


def archive(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w") as out:
        for name, data in files.items():
            out.writestr(name,data)
    return buf.getvalue()


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.files = dict.fromkeys(["bot_status.py","desktop_panel.py","windows_update.py",
                                   "update_kit.py","uninstall.ps1"],"")
        self.files["VERSION"] = "99.0.0"
        self.data = archive(self.files)
        self.release = dict(tag_name="v99.0.0",draft=False,prerelease=False,
                            assets=[asset(kit.filename("Windows")+s,d)
                                    for s,d in (("",self.data),(".sig",b"sig"))])

    def test_release_pair_and_downgrade(self):
        self.assertIsNone(kit.select(self.release,"Mac","1.0.0"))
        self.assertIsNone(kit.select(self.release,"Windows","99.0.0"))
        for change in ({"draft":True},{"prerelease":True},{"tag_name":"v9"},
                       {"assets":self.release["assets"][:1]}, {"assets":self.release["assets"]*2}):
            with self.assertRaises(ValueError):
                kit.select(dict(self.release,**change),"Windows","1.0.0")
        for key,value in (("size",-1),("digest","bad"),("browser_download_url","https://example.invalid")):
            assets = [dict(self.release["assets"][0],**{key:value}),self.release["assets"][1]]
            with self.assertRaises(ValueError):
                kit.select(dict(self.release,assets=assets),"Windows","1.0.0")

    def test_profile_and_wrong_os(self):
        update = kit.select(self.release,"Windows","1.0.0")
        with self.assertRaises(ValueError):
            kit.prepare(update,self.root/"wrong","Mac","1.0.0")
        paths = ["route.key","trade-target.json","alerts.sqlite3","ngrok-token.dpapi","webhook-url.txt"]
        for p in paths:
            (self.root/p).write_bytes(b"original")
        with patch.object(kit,"fetch",side_effect=[self.data,b"sig"]),patch.object(kit,"verify") as verify:
            kit.prepare(update,self.root/"new","Windows","1.0.0")
            verify.assert_called_once_with(self.data,b"sig")
        self.assertEqual((self.root/"new/VERSION").read_text(),"99.0.0")
        for p in paths:
            self.assertEqual((self.root/p).read_bytes(),b"original")
        with patch.object(kit,"fetch",side_effect=[self.data,b"sig"]),patch.object(kit,"verify",side_effect=ValueError):
            with self.assertRaises(ValueError):
                kit.prepare(update,self.root/"bad","Windows","1.0.0")
            self.assertFalse((self.root/"bad").exists())

    def test_paths_and_version(self):
        for i,name in enumerate(("../route.key","/etc/config","C:/file","A\\file","nul.txt","Bot_Status.py",
                                 "test_fixtures/../../route.key","X:stream")):
            with self.assertRaises(ValueError):
                kit.unpack(archive(dict(self.files,**{name:"x"})),self.root/str(i),"Windows","99.0.0")
        self.assertFalse((self.root/"route.key").exists())
        with self.assertRaises(ValueError):
            kit.unpack(self.data,self.root/"wrong","Windows","2.0.3")

    def test_fetch(self):
        file = kit.select(self.release,"Windows","1.0.0").archive
        for host, data in (("evil.invalid", self.data),("github.com", self.data+b"x"),
                           ("github.com", self.data[:-1]),("github.com", b"x"*len(self.data))):
            buf = io.BytesIO(data)
            buf.geturl = lambda: "https://"+host+"/x"
            with patch.object(kit,"urlopen",return_value=buf),self.assertRaises(ValueError):
                kit.fetch(file)

    @unittest.skipUnless(sys.platform == "darwin" or (sys.platform == "win32" and
                         not os.getenv("NONG_ZUUS_MAC")), "native OS required")
    def test_native_publisher_key_and_corruption(self):
        signature = base64.b64decode(
            "uJC2kzz0gPuO216RwNfrXUeCm4cvn0xJmCvXxLZYUHsJBNV45dsiciOJhjVhVWnQGbBRRHaxbiCYudmXH5ZT660uXNU43t4Q"
            "lHek/TkSOx4hAtXiWVhkWSPvBVmu7iZ1AaS+rADlmsbrrjNyI4339popfYWvG5yaz7fpDB0zTIcRDJAPEWlIcPfxKeRH26tI"
            "C8V8IUqlOuHtbPOzY0rTVMWJNu/uK3Wu9dYx6xbZOj6ctwRnGzBIre2TEoI/otNFdROtnuDm86euh59vfvA95E2i6n5TbbGB"
            "6zA6EMAjlQ2r14CHa1wt+3HjHRwjh7a7lIOQq37Cr9k8eBo5N+G2dbzrcT0/m1F7/xVfgDes/pvMTkE+o/o213w+abHOuo3s"
            "tEPHkbRtNyTyt3fQWGfG3SyiOeU9w3fzYCYtYOIoELG70nezi7RYf1ju+Cvg+OcIZ1k/OeiWTK8SsQEODlNMFaWhVl7MXPpi"
            "gZWRxEIRqfQaU638sCtHGpXC3rQUw/na"
        )
        kit.verify(b"NONG ZUUS signing self-test",signature)
        with self.assertRaises(subprocess.CalledProcessError):
            kit.verify(b"altered",signature)

    def test_preflight_failure_keeps_old_version(self):
        def activate(commit):
            raise AssertionError("must not switch")
        with self.assertRaises(RuntimeError):
            kit.handover([sys.executable,"-c","raise SystemExit(5)"],Path.cwd(),activate)
