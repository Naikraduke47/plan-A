import hashlib
import sys
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import install
import setup
import updates


def release(arch="universal", version="99.0.1", body=b"test payload"):
    name = f"NONG-ZUUS-Setup-{arch}.dmg"
    return dict(tag_name="v" + version, draft=False, prerelease=False, assets=[
        dict(name=name, size=len(body), digest="sha256:" + hashlib.sha256(body).hexdigest(),
             browser_download_url=f"{updates.PAGE}/download/v{version}/{name}")])


class ReleaseTest(unittest.TestCase):

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS zsh")
    def test_interactive_retry_and_automation_exit_code(self):
        import os
        import pty
        import shutil
        import subprocess
        with tempfile.TemporaryDirectory(prefix="ทดสอบ Mac ") as temp:
            root = Path(temp)
            script = root / "ติดตั้ง Mac.command"
            shutil.copyfile(Path(__file__).resolve().parents[1] / script.name, script)
            (root / "macos").mkdir()
            (root / "macos/install.py").write_text(
                "from pathlib import Path\nlog = Path('attempts')\n"
                "with log.open('a') as f: f.write('x')\n"
                "raise SystemExit(21 if log.read_text() == 'x' else 0)\n")
            env = dict(os.environ, PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
            for flags, code, attempts in [((), 0, "xx"), (("--bundle",), 21, "x"), (("--install-only",), 21, "x")]:
                (root / "attempts").write_text("")
                master, slave = pty.openpty()
                try:
                    with subprocess.Popen(["/bin/zsh", str(script), *flags], env=env, stdin=slave,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
                        os.write(master, b"\n")
                        try:
                            out, err = child.communicate(timeout=10)
                        finally:
                            if child.poll() is None:
                                child.kill()
                        self.assertEqual(child.returncode, code, (out, err))
                        self.assertEqual((root / "attempts").read_text(), attempts)
                finally:
                    os.close(master)
                    os.close(slave)

    def test_mac_arch_and_fallback(self):
        data = release()
        data["assets"].extend(release("arm64")["assets"])
        self.assertIn("arm64", updates.select_release(data, "arm64")[1].name)
        self.assertIn("universal", updates.select_release(data, "x86_64")[1].name)
        self.assertIsNone(updates.select_release(release("arm64"), "x86_64")[1])
        self.assertIsNone(updates.select_release(release("x86_64"), "arm64")[1])

    def test_older_release_is_never_offered(self):
        self.assertIsNone(updates.select_release(release(version="1.9.9"), "arm64")[1])

    def test_no_new_release_or_exe(self):
        self.assertIsNone(updates.select_release(release(version=updates.VERSION), "arm64")[1])
        data = release()
        data["assets"][0]["name"] = "NONG-ZUUS-Setup.exe"
        self.assertIsNone(updates.select_release(data, "arm64")[1])
        with patch.object(updates, "urlopen", side_effect=HTTPError("url", 404, "", {}, None)):
            self.assertIsNone(updates.check()[1])

    def test_reject_bad_metadata(self):
        for key, val in [("size", -1), ("size", True), ("size", updates.LIMIT + 1),
                         ("digest", None), ("browser_download_url", "https://example.invalid")]:
            data = release()
            data["assets"][0][key] = val
            with self.assertRaises(ValueError):
                updates.select_release(data, "arm64")

    def test_verify_before_replace(self):
        asset = updates.select_release(release(), "arm64")[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / asset.name
            target.write_bytes(b"old")
            for body, error in [(b"test", None), (b"test payload!", None), (b"test payloae", None),
                                (b"test payload", OSError()), (b"test payload", None)]:
                stream = io.BytesIO(body)
                stream.geturl = lambda: asset.url
                with patch.object(updates, "urlopen", return_value=stream), \
                        patch.object(updates, "verify_signature", side_effect=error) as verify:
                    if body != b"test payload" or error:
                        with self.assertRaises((ValueError, OSError)):
                            updates.download(asset, root)
                        self.assertEqual(target.read_bytes(), b"old")
                    else:
                        self.assertEqual(updates.download(asset, root).read_bytes(), body)
                        verify.assert_called_once()
                    self.assertEqual(list(root.iterdir()), [target])


class InstallTest(unittest.TestCase):
    def test_wine_start_order_preserves_configured_profile(self):
        from wine_profile import select_local
        with tempfile.TemporaryDirectory() as temp:
            old = Path(temp) / "user/AppData/Local"
            current = Path(temp) / "mac/AppData/Local"
            (old / "MT5ScreenTrader").mkdir(parents=True)
            (old / "MT5ScreenTrader/demo-target.json").touch()
            self.assertEqual(select_local(current, "mac"), old)
            (current / "MT5ScreenTrader").mkdir(parents=True)
            (current / "MT5ScreenTrader/trade-target.json").touch()
            self.assertEqual(select_local(current, "mac"), current)

    def test_fresh_and_upgrade_keep_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            src = home / "source"
            src.mkdir()
            data = home / "profile"
            data.write_text("unchanged")
            with patch.object(Path, "home", return_value=home):
                for version in ("old", "new"):
                    (src / "VERSION").write_text(version)
                    root = home / "versions" / version
                    root.mkdir(parents=True)
                    (root / "VERSION").write_text(version)
                    (root / "macos").mkdir()
                    (root / "macos/NongZuus.icns").write_bytes((install.ROOT / "macos/NongZuus.icns").read_bytes())
                    with patch.object(setup, "ROOT", root):
                        setup.shortcut()
                    launcher = home / "Desktop/NONG ZUUS.app/Contents/MacOS/Zuus"
                    self.assertIn(str(root), launcher.read_text())
                    self.assertNotIn("start", launcher.read_text())
                    self.assertEqual(data.read_text(), "unchanged")
            self.assertEqual(sorted(f.read_text() for f in home.glob("versions/*/VERSION")), ["new", "old"])

    def test_failed_restart_restores_both_launchers(self):
        import distribution
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with patch.object(Path,"home",return_value=home), patch.object(install,"SUPPORT",home):
                for i in (1,2):
                    root = home/"versions"/str(i)
                    (root/"macos").mkdir(parents=True)
                    (root/"macos/VERSION").write_text(f"1.0.{i}")
                    (root/"macos/NongZuus.icns").write_bytes(b"icon")
                    if i == 1:
                        install.activate(root)
                        paths = distribution.icon_files()+[home/"launcher.json"]
                        before = [p.read_bytes() for p in paths]
                    else:
                        def fail():
                            raise OSError("child failed")
                        with self.assertRaises(OSError):
                            install.activate(root, commit=fail)
                        self.assertEqual([p.read_bytes() for p in paths],before)

    def test_missing_dependencies_can_resume_without_partial_deploy(self):
        from contextlib import redirect_stdout
        import sys
        with tempfile.TemporaryDirectory() as tmp, patch.object(install,"supported",return_value=True), \
                patch.object(install,"APP",Path(tmp)/"MT5.app"), patch.object(install,"PREFIX",Path(tmp)), \
                patch.object(install,"WINE",Path(tmp)/"wine"), patch.object(install.subprocess,"run"), \
                patch.object(install,"maintenance"), patch.object(install,"wine_env"), \
                patch.object(install,"deploy",return_value=(Path(tmp),Path("python"))) as deploy, \
                patch.object(sys,"argv",["install.py","--install-only"]), redirect_stdout(io.StringIO()):
            self.assertEqual(install.main(),21)
            install.APP.mkdir()
            self.assertEqual(install.main(),22)
            deploy.assert_not_called()
            install.WINE.touch()
            (install.PREFIX/"system.reg").touch()
            self.assertEqual(install.main(),0)
            deploy.assert_called_once_with(install.ROOT)

    def test_panel_lock_and_foreign_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "panel.lock"
            with install.exclusive(path), self.assertRaises(BlockingIOError), install.exclusive(path):
                self.fail()
            (Path(tmp) / "Desktop/NONG ZUUS.app").mkdir(parents=True)
            with patch.object(Path, "home", return_value=Path(tmp).resolve()), self.assertRaises(RuntimeError):
                setup.shortcut()

class DistributionTest(unittest.TestCase):
    def setUp(self):
        import distribution
        self.d = distribution
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home=self.root/"บ้าน จำลอง"
        self.support=self.home/"Library/Application Support/NONG ZUUS"
        self.support.mkdir(parents=True)
        self.enterContext(patch.object(Path,"home",return_value=self.home))
        self.enterContext(patch.object(install,"SUPPORT",self.support))
        self.setup=self.enterContext(patch.object(install,"setup"))
        self.src=self.root/"ต้นฉบับ ZIP"
        distribution.copy_payload(install.ROOT,self.src)

    def test_build_id_distinguishes_content_from_commit(self):
        build = self.d.build_id(self.src)
        self.assertEqual(self.d.revision(self.src), "source")
        (self.src / "macos/REVISION").write_text("ab" * 20)
        self.assertEqual(self.d.revision(self.src), "ab" * 6)
        self.assertEqual(self.d.build_id(self.src), build)
        (self.src / "macos/readiness.py").write_text("# different")
        self.assertNotEqual(self.d.build_id(self.src), build)

    def test_thai_launchers_in_zip_and_dmg_payload(self):
        from build_installer import build_zip
        from zipfile import ZipFile
        archive = self.root / "Mac.zip"
        build_zip(self.src, archive)
        with ZipFile(archive) as kit:
            self.assertEqual(kit.namelist(), self.d.payload(self.src))
            self.assertEqual({n for n in kit.namelist() if n.endswith(".command")},
                             {"ติดตั้ง Mac.command", "ถอนการติดตั้ง Mac.command"})
            for name in self.d.LAUNCHERS:
                self.assertTrue(kit.getinfo(name).external_attr >> 16 & 0o100)
                self.assertEqual(kit.read(name), (self.src / name).read_bytes())
                self.assertNotIn(b"\r", kit.read(name))
        script = self.src / self.d.LAUNCHERS[0]
        script.write_bytes(script.read_bytes().replace(b"\n", b"\r\n"))
        with self.assertRaises(ValueError):
            self.d.payload(self.src)

    def test_upgrade_desktop_only_and_remove_both_launchers(self):
        import json
        import plistlib
        from PySide6.QtGui import QImage
        desktop, applications = self.d.launcher_groups()
        info, script, icon = desktop
        script.parent.mkdir(parents=True)
        info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.naikraduke.nong-zuus"}))
        script.write_text("#!/bin/zsh\nset -e\numask 077\ncd /old\nexec .venv/mac/bin/python -B macos/panel.py\n")
        receipt = self.support / "launcher.json"
        receipt.write_text(json.dumps([self.d.fingerprint(f) for f in (info, script)]))
        root, _ = install.deploy(self.src)
        self.assertEqual(len(json.loads(receipt.read_text())), 6)
        for plist, launcher, resource in (desktop, applications):
            self.assertEqual(plistlib.loads(plist.read_bytes())["CFBundleIconFile"], resource.name)
            self.assertIn(str(root), launcher.read_text())
            self.assertTrue(launcher.stat().st_mode & 0o100)
            self.assertEqual(resource.read_bytes(), (self.src / "macos" / self.d.ICON).read_bytes())
        image = QImage(str(icon)).scaled(64, 64)
        self.assertFalse(image.isNull())
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(32, 10).name(), "#0d3f52")
        self.assertEqual(image.pixelColor(17, 25).name(), "#ffffff")
        self.assertEqual(image.pixelColor(51, 44).name(), "#7fffd4")
        self.assertEqual(self.d.uninstall(self.support), 0)
        for group in (desktop, applications):
            self.assertFalse(group[0].parent.parent.exists())

    def test_unowned_applications_and_modified_icon_are_kept(self):
        desktop, applications = self.d.launcher_groups()
        foreign = applications[0]
        foreign.parent.mkdir(parents=True)
        foreign.write_bytes(b"another app")
        with self.assertRaises(ValueError):
            install.deploy(self.src)
        self.assertEqual(foreign.read_bytes(), b"another app")
        self.assertFalse(desktop[0].exists())
        foreign.unlink()
        foreign.parent.rmdir()
        foreign.parent.parent.rmdir()
        install.deploy(self.src)
        applications[2].write_bytes(b"user icon")
        with self.assertRaises(ValueError):
            install.deploy(self.src)
        self.assertGreater(self.d.uninstall(self.support), 0)
        self.assertEqual(applications[2].read_bytes(), b"user icon")
        self.assertFalse(desktop[0].exists())

    def test_failed_second_launcher_rolls_back_first_and_allows_retry(self):
        desktop, applications = self.d.launcher_groups()
        original = Path.replace

        def fail_on_script(source, target):
            if target == applications[1]:
                raise OSError("write failed")
            return original(source, target)

        with patch.object(Path, "replace", fail_on_script), self.assertRaises(OSError):
            install.deploy(self.src)
        self.assertFalse(any(p.exists() for p in self.d.icon_files()))
        install.deploy(self.src)
        self.assertTrue(all(p.is_file() for p in self.d.icon_files()))

    def test_legacy_english_receipt_and_untracked_collision(self):
        import json
        old, _ = install.deploy(self.src)
        manifest = self.d.receipt(old)
        files = json.loads(manifest.read_text())
        for new, legacy in zip(self.d.LAUNCHERS, self.d.LEGACY_LAUNCHERS):
            (old / new).rename(old / legacy)
            files[legacy] = files.pop(new)
        manifest.write_text(json.dumps(files))
        current, _ = install.deploy(self.src)
        unrelated = current / "Uninstall Bot.command"
        unrelated.write_text("user file")
        self.assertGreater(self.d.uninstall(self.support), 0)
        self.assertFalse(old.exists())
        self.assertEqual(unrelated.read_text(), "user file")

    def test_removable_source_and_upgrade_rollback(self):
        first,_=install.deploy(self.src)
        icon=self.d.icon_files()[1]
        previous=icon.read_bytes()
        # Runtime builders also create empty include directories.
        def prepare_runtime(root):
            (root/".venv/mac/include").mkdir(parents=True)
            (root/".venv/panel.lock").touch()
            return None
        self.setup.side_effect=RuntimeError("failed")
        with self.assertRaises(RuntimeError):
            install.deploy(self.src)
        self.assertEqual(icon.read_bytes(),previous)
        self.setup.side_effect=prepare_runtime
        with patch.object(setup,"shortcut",side_effect=RuntimeError("switch failed")), self.assertRaises(RuntimeError):
            install.deploy(self.src)
        self.assertEqual(icon.read_bytes(),previous)
        second,_=install.deploy(self.src)
        self.src.rename(self.root/"removed")
        self.assertTrue((second/"ถอนการติดตั้ง Mac.command").is_file())
        self.assertTrue((first/"macos/panel.py").is_file())
        self.assertIn(str(second),icon.read_text())
        self.assertEqual(len(list(icon.parents[3].glob("*.app"))),1)
        self.assertEqual(self.d.uninstall(self.support),0)
        self.assertFalse(icon.exists() or first.exists() or second.exists())
        self.assertFalse(list((self.support/"versions").iterdir()))
        installed,_=install.deploy(install.ROOT)
        self.assertIn(str(installed),icon.read_text())

    def test_modified_unknown_link_and_profile_survive(self):
        root,_=install.deploy(self.src)
        custom=root/"macos/custom"
        custom.touch()
        modified=root/"macos/panel.py"
        modified.write_text("custom")
        outside=self.home/"profile"
        outside.write_text("user")
        linked=root/"macos/setup.py"
        linked.unlink()
        linked.symlink_to(outside)
        icon=self.d.icon_files()[1]
        icon.write_text("other")
        self.assertGreater(self.d.uninstall(self.support),0)
        self.assertTrue(custom.exists() and linked.is_symlink())
        self.assertEqual([f.read_text() for f in (modified,outside,icon)],["custom","user","other"])

    def test_reject_bad_payload_and_icon_links(self):
        bad=self.src/"macos/panel.py"
        bad.unlink()
        with self.assertRaises(ValueError):
            install.deploy(self.src)
        bad.symlink_to(install.ROOT/"macos/panel.py")
        with self.assertRaises(ValueError):
            install.deploy(self.src)
        self.setup.assert_not_called()
        (self.home/"Desktop").symlink_to(self.src,target_is_directory=True)
        with self.assertRaises(ValueError):
            install.deploy(install.ROOT)

    def test_busy_and_uninstall_confirmation(self):
        import uninstall
        with patch("install.ensure_idle"),install.exclusive(self.support/"demo.lock"),self.assertRaises(BlockingIOError):
            with install.maintenance():
                self.fail()
        with patch("builtins.input",return_value=""),patch("uninstall.uninstall") as remove:
            uninstall.main()
            remove.assert_not_called()

    def test_update_rechecks_receiver_before_switch_and_preserves_review(self):
        old, _ = install.deploy(self.src)
        launcher = self.d.icon_files()[1]
        before = launcher.read_bytes()
        state = self.home / "profile" / "receiver"
        state.mkdir(parents=True)
        files = {"desktop-session.txt": b"a" * 32, "mt5-worker.stop": b"stop",
                 "alerts.sqlite3": b"pending review"}
        for name, data in files.items():
            (state / name).write_bytes(data)
        asset = updates.update_kit.Update("99.0.0", "Mac", None, None)
        (self.src / "macos/VERSION").write_text(asset.version)
        commits = []

        def prepare(update, target, platform, current):
            self.d.copy_payload(self.src, target)

        def handover(command, root, activate):
            activate(lambda: commits.append(root))

        with (patch.object(updates.update_kit, "prepare", side_effect=prepare),
              patch.object(updates.update_kit, "handover", side_effect=handover),
              patch.object(install, "check_loopback_port", side_effect=[None, None, OSError("busy")]) as port):
            with self.assertRaises(OSError):
                updates.install_update(asset)
            self.assertEqual([c.args[0] for c in port.call_args_list], [8765, 4040, 8765])
            self.assertEqual(launcher.read_bytes(), before)
            self.assertFalse(commits)
            port.side_effect = None
            updates.install_update(asset)
        new, = commits
        self.assertNotEqual(old, new)
        self.assertIn(str(new), launcher.read_text())
        self.assertEqual({f.name: f.read_bytes() for f in state.iterdir()}, files)
