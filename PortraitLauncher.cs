using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using System.Web.Script.Serialization;

[assembly: AssemblyTitle("浮光")]
[assembly: AssemblyDescription("浮光 · 本机人像工作室")]
[assembly: AssemblyProduct("浮光人像工作室")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class PortraitLauncher
{
    private const string Site = "http://127.0.0.1:4025/";
    private const string Address = Site + "?v=fuguang";
    private const string Title = "浮光";
    private static readonly string Home = AppDomain.CurrentDomain.BaseDirectory;

    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();

    private sealed class Service
    {
        public string service { get; set; }
        public bool ready { get; set; }
        public bool worker { get; set; }
    }

    private static bool Ready()
    {
        try {
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(Site + "health");
            request.Proxy = null;
            request.AllowAutoRedirect = false;
            request.Timeout = 1200;
            request.ReadWriteTimeout = 1200;
            request.KeepAlive = false;
            using (HttpWebResponse response = (HttpWebResponse)request.GetResponse()) {
                if (response.StatusCode != HttpStatusCode.OK || response.ContentLength > 2048) return false;
                using (StreamReader reader = new StreamReader(response.GetResponseStream())) {
                    char[] chars = new char[2049];
                    int count = reader.ReadBlock(chars, 0, chars.Length);
                    if (count >= chars.Length) return false;
                    Service data = new JavaScriptSerializer().Deserialize<Service>(new string(chars, 0, count));
                    return data != null && data.service == "mira-five-queue-v1" && data.ready && data.worker;
                }
            }
        } catch (Exception) { return false; }
    }

    private static void StartService()
    {
        if (Ready()) return;
        string python = Path.GetFullPath(Path.Combine(Home, @"..\mirafans-five-view-lab\runtime\python.exe"));
        if (!File.Exists(python) || !File.Exists(Path.Combine(Home, "launch.py")) || !File.Exists(Path.Combine(Home, "desk.py")))
            throw new IOException("没有找到工作室或运行环境。请完整解压并保留工作室与 mirafans-five-view-lab 两个同级目录。");
        ProcessStartInfo options = new ProcessStartInfo(python, "-E -s -B -X utf8 launch.py --no-open");
        options.WorkingDirectory = Home;
        options.UseShellExecute = false;
        options.CreateNoWindow = true;
        options.WindowStyle = ProcessWindowStyle.Hidden;
        using (Process child = Process.Start(options)) {
            if (child == null) throw new IOException("无法启动工作室。");
            child.WaitForExit(110000);
        }
        if (!Ready()) throw new IOException("工作室还没有就绪。请稍后重新双击图标。若仍无法启动，请检查本机 4025 端口和启动日志。\n\n" + Path.Combine(Home, "startup.log"));
    }

    private static void OpenStudio()
    {
        string[] bases = { Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
                           Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                           Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData) };
        foreach (string app in new[] { @"Microsoft\Edge\Application\msedge.exe", @"Google\Chrome\Application\chrome.exe" }) {
            foreach (string root in bases) {
                if (String.IsNullOrWhiteSpace(root)) continue;
                string browser = Path.Combine(root, app);
                if (!File.Exists(browser)) continue;
                try {
                    ProcessStartInfo options = new ProcessStartInfo(browser, "--app=" + Address);
                    options.UseShellExecute = false;
                    options.WorkingDirectory = Path.GetDirectoryName(browser);
                    using (Process window = Process.Start(options)) {
                        if (window != null) return;
                    }
                } catch (System.ComponentModel.Win32Exception) { }
            }
        }
        Process.Start(new ProcessStartInfo(Address) { UseShellExecute = true });
    }

    [STAThread]
    private static int Main(string[] args)
    {
        bool noOpen = args.Length == 1 && args[0] == "--no-open";
        bool owns;
        using (Mutex single = new Mutex(true, @"Local\MiraFans.PortraitLauncher.4025", out owns)) {
            if (!owns) return 0;
            try {
                if (noOpen) { StartService(); return 0; }
                if (Ready()) { OpenStudio(); return 0; }
                SetProcessDPIAware();
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Exception problem = null;
                using (Form form = new Form()) {
                    form.Text = Title;
                    form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                    form.Font = new Font("Microsoft YaHei UI", 10F);
                    form.AutoScaleMode = AutoScaleMode.Dpi;
                    form.StartPosition = FormStartPosition.CenterScreen;
                    form.FormBorderStyle = FormBorderStyle.FixedDialog;
                    form.MaximizeBox = false;
                    form.MinimizeBox = false;
                    form.ClientSize = new Size(378, 124);
                    form.BackColor = Color.White;
                    form.Controls.Add(new Label { Left = 25, Top = 21, Width = 335, Height = 30, Text = "正在打开浮光人像工作室…", ForeColor = Color.FromArgb(11,56,41) });
                    form.Controls.Add(new Label { Left = 25, Top = 54, Width = 335, Height = 26, Text = "首次启动需要加载模型，请稍候。", ForeColor = Color.FromArgb(100,108,131) });
                    form.Controls.Add(new ProgressBar { Left = 26, Top = 91, Width = 326, Height = 6, Style = ProgressBarStyle.Marquee });
                    form.Shown += async delegate {
                        try { await System.Threading.Tasks.Task.Run((Action)StartService); }
                        catch (Exception ex) { problem = ex; }
                        if (!form.IsDisposed) form.Close();
                    };
                    Application.Run(form);
                }
                if (problem != null) throw problem;
                if (!Ready()) return 1;
                OpenStudio();
                return 0;
            } catch (Exception ex) {
                if (!noOpen) MessageBox.Show(ex.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return 1;
            } finally { single.ReleaseMutex(); }
        }
    }
}

