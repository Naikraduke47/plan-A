"""Synthetic cases, no real profiles or trading data."""
import io
from unittest import TestCase, mock
import zipfile

import release_guard as guard
import publish_release as release


class GuardTests(TestCase):
    def test_source(self):
        guard.check_file("คู่มือ.md", "รูปแบบสัญญาณ BUY SIGNAL".encode())
        for name in ("customer/list.md", "x.pine.txt", "secret.pem", ".env", "../a.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                guard.check_file(name, b"")

    def test_private_content(self):
        for text in ("me@"+"mail.invalid", "ghp_"+"a"*30, "password="+"x"*22,
                     "login="+"654321", "api."+"ngrok.app", "/Users"+"/someone/app"):
            with self.assertRaises(ValueError) as error:
                guard.check_text(text, "notes")
            self.assertNotIn(text, str(error.exception))

    def test_script_in_archive(self):
        for sample in ("//"+"@version"+"=6", "ta."+"ema(close, 8)", "alert"+"Msg"):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as z:
                z.writestr("doc.md", sample)
            with self.assertRaisesRegex(ValueError, "Pine"):
                guard.check_archive(data.getvalue())

    def test_intermediate_commit(self):
        masked = b"dev@users.noreply.github.com"
        for addresses in ((masked, b"private"), (b"private", masked)):
            meta = b"\0".join((b"dev", addresses[0], b"dev", addresses[1], b"test"))
            with mock.patch.object(guard, "git", side_effect=[b"new\nold", meta]), self.assertRaises(ValueError):
                guard.check_commits("base", "revision")

    def test_versions(self):
        self.assertGreater(release.version_tuple("2.0.10"), release.version_tuple("2.0.9"))
        with self.assertRaises(ValueError):
            release.version_tuple("2.0.4-beta")
