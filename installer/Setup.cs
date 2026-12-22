using System;
using System.IO;
using System.IO.Compression;
using System.Diagnostics;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;
using System.Windows.Forms;

class Setup {
    const string Title = "NONG ZUUS.  •  @@VERSION@@";
    static void Payload(string root) {
        using(var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using(var sha = SHA256.Create()) {
            var hex = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","");
            if (hex != "@@HASH@@") throw new InvalidDataException("Invalid package");
            stream.Position = 0;
            using(var zip = new ZipArchive(stream, ZipArchiveMode.Read)) {
                foreach(string name in new [] {"setup-assistant.ps1","setup_panel.py","mt5_accounts.py","mt5_labels.py","entry_report.py","bot_status.py",
                        "setup-windows.ps1","requirements-windows.txt","trade_policy.py","stop_fallback.py","VERSION",
                        "guided_setup.py","self_service.py","setup_history.py","preview_orders.py","agent_demo.py",
                        "windows_demo.py","uninstall.ps1"}) {
                    if(zip.GetEntry(name)==null) throw new InvalidDataException(name);
                }
                foreach(var entry in zip.Entries) {
                    string path = Path.GetFullPath(Path.Combine(root,entry.FullName));
                    if(!path.StartsWith(root + Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)
                        || entry.FullName.Contains(":")) throw new InvalidDataException("Invalid path");
                    using(var data = entry.Open()) {
                        if (verify) { data.CopyTo(Stream.Null); continue; }
                        Directory.CreateDirectory(Path.GetDirectoryName(path));
                        using(var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write)) data.CopyTo(file);
                    }
                }
                Console.WriteLine("Verified {0} files. SHA-256 {1}",zip.Entries.Count, hex);
            }
        }
    }
    static bool verify;
    [STAThread]
    static int Main(string[] args) {
        verify = args.Length==1 && args[0]=="--verify";
        try {
            string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "MT5ScreenTrader","versions","@@VERSION@@-"+Guid.NewGuid().ToString("N").Substring(0,10));
            if(verify) { Payload(root); return 0; }
            if(args.Length!=0) return 2;
            if(!Environment.Is64BitOperatingSystem) throw new Exception("Windows x64 required");
            bool first;
            using(var guard = new Mutex(true,@"Local\NongZuus.Setup",out first)) {
                if(!first) throw new Exception("Setup already running");
                EventWaitHandle panel;
                if(EventWaitHandle.TryOpenExisting(@"Local\NongZuus.DesktopPanel",out panel)) {
                    panel.Dispose();
                    throw new Exception("กรุณาหยุดบอทและปิดหน้าต่าง NONG ZUUS. ก่อนติดตั้ง");
                }
                if(MessageBox.Show("ติดตั้งสำหรับผู้ใช้ Windows คนนี้หรือไม่?\n\n"+
                    "ตรวจและเตรียม Python 3.14, ไลบรารี และ ngrok ผ่านอินเทอร์เน็ต\n"+
                    "สร้างไอคอน NONG ZUUS. หนึ่งไอคอน แล้วเปิดคู่มือตั้งค่า 7 ขั้น\n"+
                    "ติดตั้งซ้ำเพื่อซ่อมได้โดยเก็บบัญชีและการตั้งค่าเดิม\n"+
                    "เจ้าของติดตั้ง MT5 และ Chrome และเข้าสู่ระบบเอง บอทยังหยุดอยู่",
                    Title,MessageBoxButtons.OKCancel,MessageBoxIcon.None,MessageBoxDefaultButton.Button2)
                    !=DialogResult.OK) return 0;
                Payload(root);
                var ps = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,
                        @"WindowsPowerShell\v1.0\powershell.exe"),
                        "-NoProfile -ExecutionPolicy RemoteSigned -File \""+Path.Combine(root,"setup-assistant.ps1")+"\"");
                ps.UseShellExecute = false;
                ps.WorkingDirectory = root;
                using(var process=Process.Start(ps)) {
                    process.WaitForExit();
                    if(process.ExitCode!=0) throw new Exception("ตรวจข้อผิดพลาดในหน้าต่างติดตั้งก่อนลองใหม่");
                }
            }
            return 0;
        } catch(Exception e) {
            Console.Error.WriteLine(e.Message);
            if(!verify) MessageBox.Show(e.Message,Title);
            return 1;
        }
    }
}
