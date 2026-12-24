"""Run separately from setup. All installer targets and trade services are isolated."""
from concurrent.futures import Future, ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tkinter as tk
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch
import uuid
import winreg

import build

sys.path.insert(0, str(build.SOURCE))
from bot_status import Snapshot, TerminalStatus
import setup_panel
import mt5_accounts
from demo_target import DemoTarget
from self_service import FORMS, Check, PASS


class WindowsSmoke(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_latest_entry_on_main_panel_and_in_history(self):
        from activity import Event
        import desktop_panel as ui
        from dataclasses import replace
        import time
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.attributes("-alpha",0)
        panel = object.__new__(ui.Panel)
        panel.root = root
        panel.pool = self.enterContext(ThreadPoolExecutor(1))
        self.enterContext(patch.object(ui, "STATE", self.base))
        panel.tasks = {}
        panel.notice = ""
        panel.clock, panel.tunnel = (1,""), "ready"
        panel.stopping = panel.awaiting = False
        panel.block_until = 0
        panel.details = None
        panel.build()
        event = Event(5,"run",time.time(),"BUY  0.01 ล็อต","ข้าม • ราคาเกินระยะที่กำหนด",
                      stage="SIGNAL",status="skipped",points="เสียเปรียบ 201/200 จุด • เกิน 1 จุด",
                      prices="Entry 3000 • Ask 3002.01 • สเปรด 5 จุด")
        panel.s = Snapshot("running", TerminalStatus("", "เดโม", False, "a"*64), {},
                           health="demo",session="run",events=(event,),entry=event,
                           details=dict(positions=1,orders=0,book_time=time.time()))
        panel.render()
        root.update()
        label = panel.rows["ผลเข้าไม้ล่าสุด"][1]
        self.assertTrue(label.winfo_ismapped())
        self.assertIn("เกิน 1 จุด",label["text"])
        self.assertEqual(label["fg"],ui.RED)
        self.assertEqual(panel.action,"Stop")
        self.assertTrue(panel.button.winfo_ismapped())
        self.assertLessEqual(panel.button.winfo_rooty()+panel.button.winfo_height()-root.winfo_rooty(),
                             root.winfo_screenheight()-48)
        panel.history()
        panel.details.withdraw()
        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)
        controls = {c.cget("text"): c for c in children(panel.details) if isinstance(c, tk.Button)}
        for name in ("รายสัปดาห์", "ก่อนหน้า", "ถัดไป", "รีเฟรช", "รายวัน", "ประวัติล่าสุด"):
            controls[name].invoke()
            root.update()
        self.assertEqual(panel.action, "Stop")
        panel.details.destroy()
        filled = replace(event,status="filled",points="เสียเปรียบ 200/200 จุด",
                         prices="Entry 3000 • Ask 3002.00 • สเปรด 5 จุด")
        panel.s = replace(panel.s,mode="stopped",health="offline",events=(filled,),entry=filled)
        panel.render()
        self.assertIn("เข้าไม้แล้ว",label["text"])
        self.assertEqual(label["fg"],ui.GREEN)
        panel.s = replace(panel.s,terminal=TerminalStatus("ตรวจ MT5"))
        panel.render()
        self.assertFalse(label.master.winfo_manager())

    def test_refresh_native_windows_tree_and_filter(self):
        """Use a separate real SysTreeView32 with test data, including a non-matching server."""
        script = self.base / "tree.ps1"
        script.write_text("""
Add-Type -AssemblyName System.Windows.Forms
$form = New-Object Windows.Forms.Form
$form.ShowInTaskbar = $false
$form.Opacity = 0
$form.Text = '123456 - CastleMarket-Server: Demo Account - Hedge - [GOLD,M3]'
$tree = New-Object Windows.Forms.TreeView
$form.Controls.Add($tree)
$accounts = $tree.Nodes.Add('MT5').Nodes.Add('Accounts')
$server = $accounts.Nodes.Add('CastleMarket-Server')
[void]$server.Nodes.Add('123456: test')
[void]$server.Nodes.Add('222222: test')
[void]$accounts.Nodes.Add('Other').Nodes.Add('444444: test')
$form.Add_Shown({[Console]::WriteLine($form.Handle.ToInt64())})
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 20000
$timer.Add_Tick({$form.Close()})
$timer.Start()
[Windows.Forms.Application]::Run($form)
""",encoding="utf-8-sig")
        shell = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        with subprocess.Popen([shell,"-NoProfile","-NonInteractive","-File",script],
                              creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.PIPE) as child:
            try:
                hwnd = int(child.stdout.readline())
                target = DemoTarget(123456,self.base/"terminal64.exe")
                root = tk.Tk()
                root.withdraw()
                self.addCleanup(root.destroy)
                s = Snapshot("stopped",TerminalStatus(identity=target.identity),{},stop_set=True)
                self.enterContext(patch.object(mt5_accounts,"terminal_windows",return_value={target.terminal:hwnd}))
                self.enterContext(patch.object(mt5_accounts,"configured_target",return_value=target))
                self.enterContext(patch.object(mt5_accounts,"history_logins",return_value=[333333]))
                with ThreadPoolExecutor(1) as pool:
                    panel = Obj(parent=Obj(pool=pool,s=s),pending=None,key=None,status=tk.StringVar(root))
                    picker = setup_panel.AccountPicker(root,panel)
                    for _ in range(3):
                        picker.show_saved.set(True)
                        picker.query.set("9999")
                        picker.reload.invoke()
                        picker.loading.result(timeout=8)
                        picker.tick(s)
                        self.assertTrue(picker.listing.navigator_read,picker.result.get())
                        visible = [picker.listing.rows[int(i)].login for i in picker.table.get_children()]
                        self.assertEqual(visible,[123456,222222])
                        self.assertFalse(picker.show_saved.get())
                        self.assertEqual(picker.query.get(),"")
            finally:
                child.terminate()

    def test_guide_and_countdown_controls(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0)
        root.geometry("1x1+0+0")
        root.update()
        s = Snapshot("stopped", TerminalStatus("", "DEMO", False, "a"*64),
                     {"บัญชีที่ตั้งไว้": (1,"")}, stop_set=True)
        parent = Obj(root=root, s=s, management=tk.BooleanVar(root), fallback=tk.BooleanVar(root, value=False),
                     update_text=tk.StringVar(root), pool=Mock(), release=None, next_state=0, last_read=1)
        parent.pool.submit.side_effect = lambda *args: Future()
        self.enterContext(patch.object(setup_panel,"STATE",self.base/"receiver"))
        self.enterContext(patch.object(tk.Toplevel,"grab_set"))
        p = setup_panel.SetupPanel(parent, "guide")
        p.window.attributes("-alpha", 0)
        root.update()
        self.assertFalse(parent.fallback.get())
        self.assertEqual(str(p.fallback["variable"]), str(parent.fallback))
        self.assertEqual(len(p.hosts),7)
        g = p.guide
        for key in p.hosts:
            g.show(key)
            root.update()
            self.assertEqual(p.tabs.select(),str(p.hosts[key]))
            self.assertGreater(p.pages[p.tabs.index("current")][0].winfo_height(), 100)
        g.check()
        p.pending.set_result([Check("MT5",PASS,"OK","account")])
        p.refresh()
        self.assertEqual(len(g.rows.winfo_children()),1)
        g.show("forms")
        g.all.invoke()
        for f in FORMS:
            g.emit("checking", f)
            g.emit("passed", f)
        p.pending.set_result((FORMS,""))
        p.refresh()
        self.assertTrue(g.history.rehearsed())
        import win32event
        event = win32event.CreateEvent(None, True, False, None)
        g.handle("close", ("123",15,event))
        self.assertIn("15",g.demo_status["text"])
        g.finish_button.invoke()
        self.assertEqual(win32event.WaitForSingleObject(event,0),win32event.WAIT_OBJECT_0)
        self.assertEqual(str(g.finish_button["state"]), "disabled")
        g.handle("closed", None)
        p.close()
        self.assertFalse(root.tk.call("after","info"))

    def test_listener_busy_then_immediate_restart(self):
        import socket
        import update_kit
        source = (build.SOURCE/"start-receiver.ps1").read_text(encoding="utf-8-sig")
        probe = source[source.index("function Test-ListeningPort"):source.index("function Get-ReceiverHealth")]
        def listening(port):
            output = subprocess.check_output([update_kit.powershell(), "-NoProfile", "-NonInteractive",
                                              "-Command", probe + f"\nTest-ListeningPort {port}"], timeout=15)
            return output.strip()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(2)
            addr = listener.getsockname()
            self.assertEqual(listening(addr[1]), b"True")
            with self.assertRaises(OSError):
                update_kit._check_idle_port(addr[1])
            with socket.create_connection(addr, timeout=2) as client:
                peer, _ = listener.accept()
                peer.close()
                self.assertEqual(client.recv(1), b"")
        update_kit._check_idle_port(addr[1])
        self.assertEqual(listening(addr[1]), b"False")
        with socket.socket() as restarted:
            restarted.bind(addr)
            restarted.listen(1)
            self.assertEqual(listening(addr[1]), b"True")

    def test_review_opens_only_update_and_clicks_signed_release(self):
        import desktop_panel as ui
        from dataclasses import replace
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        self.enterContext(patch.object(setup_panel, "STATE", self.base/"receiver"))
        self.enterContext(patch.object(tk.Toplevel, "grab_set"))
        parent = object.__new__(ui.Panel)
        parent.root, parent.tasks, parent.setup_window = root, {}, None
        parent.awaiting, parent.render = False, Mock()
        parent.management, parent.fallback = tk.BooleanVar(root), tk.BooleanVar(root)
        parent.update_text, parent.pool, parent.release = tk.StringVar(root), Mock(), None
        parent.pool.submit.return_value = Future()
        parent.s = Snapshot("review", TerminalStatus("ตรวจบัญชี"), {}, stop_set=True)
        parent.setup("account")
        self.assertIsNone(parent.setup_window)
        parent.setup("update")
        p = parent.setup_window
        self.assertEqual(p.tabs.select(), str(p.hosts["update"]))
        for name, host in p.hosts.items():
            if name != "update":
                self.assertEqual(str(p.tabs.tab(host, "state")), "disabled")
        self.assertEqual(str(p.repair["state"]), "disabled")
        self.assertEqual(str(p.upgrade["state"]), "disabled")
        parent.release = setup_panel.update_kit.Update("99.0.0", "Windows", None, None)
        parent.s = replace(parent.s, stop_set=False)
        p.refresh()
        self.assertEqual(str(p.upgrade["state"]), "disabled")
        parent.s = replace(parent.s, stop_set=True)
        p.refresh()
        self.assertEqual(str(p.upgrade["state"]), "normal")
        with patch.object(setup_panel.messagebox, "askokcancel", return_value=True):
            p.upgrade.invoke()
            p.upgrade.invoke()
        parent.pool.submit.assert_called_once_with(setup_panel.task, "download", p.test_id,
                                                   parent.release, p.test_since, expected=None)
        self.assertEqual(parent.s.mode, "review")
        p.pending = None
        p.close()

    def test_review_update_locks_worker_and_rechecks_before_switch(self):
        import windows_update as updater
        from mt5_worker import worker_lock
        from dataclasses import replace
        state = self.base / "receiver"
        state.mkdir()
        session = state / "desktop-session.txt"
        session.write_text("a" * 32)
        current = Snapshot("review", TerminalStatus(), {}, stop_set=True)
        self.enterContext(patch.object(updater, "setup_lock"))
        inspect = self.enterContext(patch("bot_status.inspect_state", return_value=current))
        ports = self.enterContext(patch.object(updater.update_kit, "idle_ports"))
        switch = self.enterContext(patch.object(updater, "switch"))
        def prepare(asset, root, platform, version):
            root.mkdir()
            shutil.copy(build.SOURCE / "requirements-windows.txt", root)
        self.enterContext(patch.object(updater.update_kit, "prepare", side_effect=prepare))
        self.enterContext(patch.object(updater.update_kit, "handover",
                                       side_effect=lambda command, root, activate: activate(Mock())))
        asset = updater.update_kit.Update("99.0.0", "Windows", None, None)
        with worker_lock(state), self.assertRaises(RuntimeError):
            updater.install(asset, state)
        inspect.assert_not_called()
        inspect.side_effect = [current, replace(current, health="record-only")]
        with self.assertRaises(RuntimeError):
            updater.install(asset, state)
        switch.assert_not_called()
        inspect.side_effect = None
        ports.reset_mock()
        updater.install(asset, state)
        self.assertEqual(ports.call_count, 2)
        switch.assert_called_once()
        self.assertEqual(session.read_text(), "a" * 32)

    def test_update_switch_and_rollback(self):
        import windows_update as updater
        from win32com.client import Dispatch
        desktop = self.base / "Desktop"
        desktop.mkdir()
        exe = Path(sys.executable).with_name("pythonw.exe")
        root = self.base / "รุ่นใหม่"
        root.mkdir()
        old = Path(updater.__file__).parent
        shell = Dispatch("WScript.Shell")
        path = desktop/"NONG ZUUS..lnk"
        link = shell.CreateShortcut(str(path))
        link.TargetPath = str(exe)
        link.WorkingDirectory = str(old)
        link.Arguments = f'-B "{old / "bot_status.py"}"'
        link.IconLocation = str(exe)+",0"
        link.Save()
        reg = "Software\\NongZuusTest-" + uuid.uuid4().hex
        def failure():
            raise OSError("interrupted")
        with patch.object(updater,"UNINSTALL",reg), patch.object(updater,"register"):
            original = path.read_bytes()
            with self.assertRaises(OSError):
                updater.switch(root,exe,desktop,failure)
            self.assertEqual(original,path.read_bytes())
            updater.switch(root,exe,desktop,lambda: None)
            # Inspect the saved Unicode link directly on non-Thai Windows.
            import pythoncom
            from win32com.shell import shell as native
            iid = pythoncom.MakeIID("{000214F9-0000-0000-C000-000000000046}")
            saved = pythoncom.CoCreateInstance(native.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, iid)
            saved.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
            self.assertEqual(Path(saved.GetWorkingDirectory()), root)
            self.assertEqual(saved.GetArguments(), f'-B "{root / "bot_status.py"}"')
            self.assertEqual(Path(saved.GetPath(0)[0]), exe)
        for mode,health,stop in [("running","demo",True),("review","offline",False),("stopped","record-only",True)]:
            self.assertFalse(updater.idle(Snapshot(mode, TerminalStatus(), {}, health=health, stop_set=stop)))

    def test_zip_install_reinstall_and_both_removal_paths(self):
        # Replace dialogs, dependencies, worker status, Desktop, registry path and launch only
        # inside this disposable copy. The actual shortcut, manifest and removal logic run.
        kit = self.base / "ตัวอย่าง kit"
        src = kit / "mt5-screen-trader"
        (kit/"installer").mkdir(parents=True)
        local = self.base / "profile"
        desktop = local / "Desktop"
        desktop.mkdir(parents=True)
        rt = local / "MT5ScreenTrader"
        (rt/"receiver").mkdir(parents=True)
        (rt/"receiver/mt5-worker.stop").touch()
        (rt/"demo-target.json").write_text("preserve")
        exe = rt/"venv/Scripts/pythonw.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        reg = "Software\\NongZuusTest-" + uuid.uuid4().hex
        unique = uuid.uuid4().hex
        for name in build.FILES:
            (src/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build.SOURCE/name,src/name)
        for name in build.ZIP_FILES:
            shutil.copyfile(build.ROOT/name,kit/name)

        def change(path, old, new):
            data = path.read_text(encoding="utf-8-sig")
            self.assertIn(old,data)
            path.write_text(data.replace(old,new),encoding="utf-8-sig")

        for script in (src/"uninstall.ps1",kit/"installer/setup-zip.ps1"):
            change(script,"Local\\NongZuus.", "Local\\"+unique+".")
        for script in (src/"uninstall.ps1",src/"status-shortcut.ps1"):
            change(script,"[Environment]::GetFolderPath('DesktopDirectory')","(Join-Path $env:LOCALAPPDATA 'Desktop')")
        remove = src/"uninstall.ps1"
        change(remove,r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NongZuus",reg)
        change(remove,"function Confirm-Uninstall {","function Confirm-Uninstall { return $true;")
        change(kit/"installer/setup-zip.ps1","if ([Windows.Forms.MessageBox]::Show","if ($false -and [Windows.Forms.MessageBox]::Show")
        change(src/"setup-assistant.ps1",'& $python -B -c "import tkinter"', '$global:LASTEXITCODE=0')
        change(src/"setup-assistant.ps1","Start-Process -FilePath","return\nStart-Process -FilePath")
        (src/"install-agent.ps1").write_text(
            "param($Step)\nif ($Step -eq 'Status') { [pscustomobject]@{DesktopBotState='stopped';"
            "ReceiverMode=$env:TEST_MODE;Startup='disabled';CheckStartup='disabled'} }\n"
            "if ($Step -eq 'DesktopControls') { & (Join-Path $PSScriptRoot 'status-shortcut.ps1') }")
        def execute(args, mode="offline"):
            proc = subprocess.run(args,cwd=kit,env={**os.environ,"LOCALAPPDATA":str(local),
                                  "TEST_MODE":mode},input=b"\n",capture_output=True,timeout=50)
            if mode=="offline":
                self.assertEqual(proc.returncode,0,proc.stderr.decode("utf-8","replace")[-900:])
            else:
                self.assertNotEqual(proc.returncode,0)

        def cmd(name):
            return [os.environ["ComSpec"],"/d","/c",name]

        try:
            for method in ("cmd","settings"):
                execute(cmd(build.SETUP))
                execute(cmd(build.SETUP))
                self.assertEqual(len(list(desktop.glob("*.lnk"))),1)
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg) as k:
                    directory = Path(winreg.QueryValueEx(k,"InstallLocation")[0])
                    command = winreg.QueryValueEx(k,"UninstallString")[0]
                self.assertTrue(directory.is_relative_to(rt/"versions"))
                self.assertIn(str(directory/"uninstall.ps1"),command)
                self.assertTrue((directory/"guided_setup.py").is_file())
                extra = directory/"user notes.txt"
                extra.write_text("keep")
                execute(cmd(build.UNINSTALL),"record-only")
                self.assertTrue((directory/"bot_status.py").is_file())
                execute(cmd(build.UNINSTALL) if method == "cmd" else command)
                self.assertFalse(list(desktop.glob("*.lnk")))
                self.assertEqual(extra.read_text(),"keep")
                self.assertEqual((rt/"demo-target.json").read_text(),"preserve")
                self.assertFalse(list((rt/"versions").glob("*/bot_status.py")))
                with self.assertRaises(FileNotFoundError):
                    winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg)
        finally:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER,reg)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    unittest.main()
