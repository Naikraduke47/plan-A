import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import releases as r


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.body = b"sample"
        self.url = f"https://github.com/{r.REPO}/releases/download/v999.0.0/{r.NAME}"
        self.asset = dict(name=r.NAME, browser_download_url=self.url, size=len(self.body),
                          digest="sha256:" + hashlib.sha256(self.body).hexdigest())
        self.data = dict(tag_name="v999.0.0", draft=False, prerelease=False, assets=[self.asset])

    def test_check_does_not_download(self):
        with patch("releases.urlopen") as request:
            response = request.return_value.__enter__.return_value
            response.geturl.return_value = r.LATEST
            response.read.return_value = json.dumps(self.data).encode()
            text, release = r.check_version()
            self.assertIn("999.0.0",text)
            self.assertEqual(release.url,self.url)
            request.assert_called_once_with(r.LATEST,timeout=6)
        self.assertFalse(list(self.directory.iterdir()))

    def test_reject_unsafe_metadata(self):
        for key,value in (("prerelease",True),("draft",True),("tag_name","../999.0.0"),
                          ("assets",[]),("assets",[self.asset]*2)):
            with self.assertRaises(ValueError):
                r.newer_release(dict(self.data,**{key:value}))
        for key,value in (("browser_download_url","https://wrong.example/Setup.exe"),
                          ("digest","invalid"),("size",r.MAX_SIZE+1)):
            with self.assertRaises(ValueError):
                r.newer_release(dict(self.data,assets=[dict(self.asset,**{key:value})]))
        self.assertIsNone(r.newer_release(dict(self.data,tag_name="v1.0.0")))

    def test_download(self):
        release = r.newer_release(self.data)
        for body,host in ((b"sam","github.com"), (b"samplex","github.com"), (b"tamper","github.com"),
                          (self.body,"bad.example"),(self.body,"release-assets.githubusercontent.com")):
            file = io.BytesIO(body)
            file.geturl = lambda: "https://" + host + "/test"
            with patch("releases.urlopen",return_value=file):
                if host == "release-assets.githubusercontent.com":
                    self.assertEqual(r.download(release,self.directory).read_bytes(),self.body)
                else:
                    with self.assertRaises(ValueError):
                        r.download(release,self.directory)
                    self.assertFalse(list(self.directory.iterdir()))
