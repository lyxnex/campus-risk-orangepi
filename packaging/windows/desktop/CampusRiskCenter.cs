using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace CampusRiskCenterDesktop
{
    internal static class Program
    {
        [STAThread]
        private static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new CenterWindow());
        }
    }

    internal sealed class CenterWindow : Form
    {
        private const string CenterUrl = "http://127.0.0.1:8765/";
        private readonly string package = AppDomain.CurrentDomain.BaseDirectory;
        private readonly string localState = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CampusRiskCenter");
        private readonly WebView2 browser = new WebView2();
        private readonly Panel setup = new Panel();
        private readonly Label[] deviceLabels = { new Label(), new Label() };
        private readonly Timer deviceTimer = new Timer();
        private readonly Label folderLabel = new Label();
        private readonly Button chooseFolderButton = new Button();
        private readonly TextBox password = new TextBox();
        private readonly TextBox passwordAgain = new TextBox();
        private readonly TextBox log = new TextBox();
        private readonly Button startButton = new Button();
        private string dataParent = "";
        private bool browserReady;
        private bool prerequisitesReady;
        private bool busy;
        private bool deviceProbeRunning;

        public CenterWindow()
        {
            Text = "校园风险语言中心";
            MinimumSize = new Size(1040, 690);
            Size = new Size(1280, 800);
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(245, 248, 251);
            Font = new Font("Microsoft YaHei UI", 10F);
            var iconPath = Path.Combine(package, "app_icon.ico");
            if (File.Exists(iconPath)) Icon = new Icon(iconPath);

            var side = new Panel { Dock = DockStyle.Left, Width = 250, BackColor = Color.FromArgb(20, 44, 65) };
            Controls.Add(side);
            AddSideButton(side, "◉  中心网页", 32, delegate { OpenCenter(); });
            AddSideButton(side, "⚙  环境检查 / 启动", 82, delegate { ShowSetup(); RefreshStatus(); });
            AddSideButton(side, "▤  操作指引", 132, delegate { OpenGuide(); });
            AddSideLabel(side, "常用入口", 220, 11, false);
            AddSideButton(side, "↗  中心本机地址", 255, delegate { OpenExternal(CenterUrl); });
            AddSideButton(side, "↗  Tailscale 设备管理", 305,
                delegate { OpenExternal("https://login.tailscale.com/admin/machines"); });
            AddSideButton(side, "↗  Tailscale 下载", 355,
                delegate { OpenExternal("https://tailscale.com/download"); });

            var top = new Panel { Dock = DockStyle.Top, Height = 78, BackColor = Color.White };
            Controls.Add(top);
            var heading = new Label {
                Text = "中心端控制台", AutoSize = true, Location = new Point(28, 16),
                Font = new Font(Font.FontFamily, 17F, FontStyle.Bold), ForeColor = Color.FromArgb(20, 44, 65)
            };
            top.Controls.Add(heading);
            var deviceBar = new FlowLayoutPanel { Dock = DockStyle.Right, Width = 390,
                Height = 78, Padding = new Padding(0, 21, 18, 0), WrapContents = false };
            top.Controls.Add(deviceBar);
            for (int i = 0; i < deviceLabels.Length; i++) {
                deviceLabels[i].AutoSize = false;
                deviceLabels[i].Width = 170;
                deviceLabels[i].Height = 32;
                deviceLabels[i].TextAlign = ContentAlignment.MiddleCenter;
                deviceLabels[i].ForeColor = Color.FromArgb(110, 124, 135);
                deviceLabels[i].BackColor = Color.FromArgb(239, 242, 244);
                deviceLabels[i].Text = "● 设备" + (i + 1) + "  未配置";
                deviceLabels[i].Margin = new Padding(4, 0, 4, 0);
                deviceBar.Controls.Add(deviceLabels[i]);
            }

            browser.Dock = DockStyle.Fill;
            browser.Visible = true;
            Controls.Add(browser);
            browser.BringToFront();

            setup.Dock = DockStyle.Fill;
            setup.BackColor = Color.FromArgb(245, 248, 251);
            Controls.Add(setup);
            setup.BringToFront();
            BuildSetup();
            Load += async delegate {
                RestoreDataLocation();
                RefreshStatus();
                if (!await EnsurePrerequisitesAsync()) return;
                await InitializeBrowser();
                await RefreshDevicesAsync();
                deviceTimer.Interval = 20000;
                deviceTimer.Tick += async delegate { await RefreshDevicesAsync(); };
                deviceTimer.Start();
                if (Installed()) await StartCenter();
            };
        }

        private void BuildSetup()
        {
            var title = new Label {
                Text = "启动与首次配置", AutoSize = true, Location = new Point(34, 28),
                Font = new Font(Font.FontFamily, 18F, FontStyle.Bold), ForeColor = Color.FromArgb(20, 44, 65)
            };
            setup.Controls.Add(title);
            var hint = new Label {
                Text = "应用会先自动补齐电脑环境；完成后选择数据位置和网页登录密码，再启动中心。",
                AutoSize = true, Location = new Point(36, 76), ForeColor = Color.FromArgb(65, 90, 108)
            };
            setup.Controls.Add(hint);
            chooseFolderButton.Text = "选择数据存储位置";
            chooseFolderButton.SetBounds(36, 122, 174, 42);
            chooseFolderButton.FlatStyle = FlatStyle.Flat;
            chooseFolderButton.BackColor = Color.White;
            chooseFolderButton.ForeColor = Color.FromArgb(20, 72, 105);
            chooseFolderButton.Click += delegate {
                if (Installed()) {
                    MessageBox.Show("当前中心已保存数据。更换磁盘需要连同录音和复核记录一起迁移，请联系安装人员处理。",
                        "更改数据位置", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return;
                }
                string selected = ModernFolderPicker.SelectFolder(Handle);
                if (!String.IsNullOrEmpty(selected)) {
                    dataParent = selected;
                    folderLabel.Text = Path.Combine(dataParent, "CampusRiskCenter");
                    SaveDataLocation();
                }
            };
            setup.Controls.Add(chooseFolderButton);
            folderLabel.Text = "尚未选择。程序将在所选目录下创建 CampusRiskCenter。";
            folderLabel.AutoSize = true;
            folderLabel.Location = new Point(225, 132);
            folderLabel.ForeColor = Color.FromArgb(65, 90, 108);
            setup.Controls.Add(folderLabel);

            var pwLabel = new Label { Text = "首次设置网页登录密码（8–128 字符）", AutoSize = true,
                Location = new Point(36, 195), ForeColor = Color.FromArgb(20, 44, 65) };
            setup.Controls.Add(pwLabel);
            password.Location = new Point(36, 228);
            password.Width = 270;
            password.UseSystemPasswordChar = true;
            setup.Controls.Add(password);
            passwordAgain.Location = new Point(326, 228);
            passwordAgain.Width = 270;
            passwordAgain.UseSystemPasswordChar = true;
            setup.Controls.Add(passwordAgain);
            var again = new Label { Text = "左侧输入密码，右侧再次输入。密码不会写入命令行或日志。",
                AutoSize = true, Location = new Point(36, 267), ForeColor = Color.FromArgb(65, 90, 108) };
            setup.Controls.Add(again);

            startButton.Text = "检查并启动中心";
            startButton.SetBounds(36, 312, 190, 43);
            startButton.BackColor = Color.FromArgb(30, 104, 143);
            startButton.ForeColor = Color.White;
            startButton.FlatStyle = FlatStyle.Flat;
            startButton.FlatAppearance.BorderSize = 0;
            startButton.Click += async delegate { await StartCenter(); };
            setup.Controls.Add(startButton);
            var refresh = NewButton("重新检查", 244, 312, 115);
            refresh.Click += async delegate {
                RefreshStatus();
                if (await EnsurePrerequisitesAsync() && !browserReady) await InitializeBrowser();
            };
            setup.Controls.Add(refresh);
            log.Multiline = true;
            log.ReadOnly = true;
            log.ScrollBars = ScrollBars.Vertical;
            log.BackColor = Color.White;
            log.ForeColor = Color.FromArgb(40, 62, 78);
            log.SetBounds(36, 380, 760, 215);
            log.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom;
            setup.Controls.Add(log);
        }

        private static Button NewButton(string text, int x, int y, int width)
        {
            return new Button { Text = text, Location = new Point(x, y), Width = width, Height = 42,
                FlatStyle = FlatStyle.Flat, BackColor = Color.White, ForeColor = Color.FromArgb(20, 72, 105) };
        }

        private static void AddSideLabel(Panel panel, string text, int y, int size, bool bold, int height = 30)
        {
            panel.Controls.Add(new Label { Text = text, Location = new Point(20, y), Width = 215,
                Height = height, ForeColor = Color.White,
                Font = new Font("Microsoft YaHei UI", size, bold ? FontStyle.Bold : FontStyle.Regular) });
        }

        private static void AddSideButton(Panel panel, string text, int y, EventHandler click)
        {
            var button = new Button { Text = text, TextAlign = ContentAlignment.MiddleLeft,
                Location = new Point(12, y), Width = 226, Height = 42,
                BackColor = Color.FromArgb(28, 65, 88), ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat, Font = new Font("Microsoft YaHei UI", 10F) };
            button.FlatAppearance.BorderSize = 0;
            button.Click += click;
            panel.Controls.Add(button);
        }

        private async Task InitializeBrowser()
        {
            if (browserReady) return;
            try {
                Directory.CreateDirectory(Path.Combine(localState, "WebView2"));
                var environment = await CoreWebView2Environment.CreateAsync(
                    null, Path.Combine(localState, "WebView2"));
                await browser.EnsureCoreWebView2Async(environment);
                browser.CoreWebView2.NavigationStarting += delegate(object sender,
                    CoreWebView2NavigationStartingEventArgs args) {
                    Uri uri;
                    if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out uri)) return;
                    if (uri.Scheme == "file" || (uri.Host == "127.0.0.1" && uri.Port == 8765)) return;
                    args.Cancel = true;
                    OpenExternal(args.Uri);
                };
                browserReady = true;
                if (HealthReady()) OpenCenter();
            } catch (Exception ex) {
                Append("内嵌浏览器未能启动：" + ex.Message + "。可用左侧“中心本机地址”在系统浏览器打开。");
            }
        }

        private bool HealthReady()
        {
            try {
                var request = (HttpWebRequest)WebRequest.Create(CenterUrl + "healthz");
                request.Timeout = 1800;
                using (var response = (HttpWebResponse)request.GetResponse())
                using (var stream = new StreamReader(response.GetResponseStream()))
                    return response.StatusCode == HttpStatusCode.OK && stream.ReadToEnd().Contains("\"ok\": true");
            } catch { return false; }
        }

        private bool Installed()
        {
            return File.Exists(Path.Combine(localState, "installation.json"));
        }

        [DataContract]
        private sealed class SavedLocation
        {
            [DataMember(Name = "path")] public string Path;
        }

        [DataContract]
        private sealed class InstallationPointer
        {
            [DataMember(Name = "install_root")] public string InstallRoot;
        }

        private static T ReadJson<T>(string file) where T : class
        {
            try {
                using (var stream = File.OpenRead(file))
                    return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(stream);
            } catch { return null; }
        }

        private void RestoreDataLocation()
        {
            var installed = ReadJson<InstallationPointer>(Path.Combine(localState, "installation.json"));
            if (installed != null && !String.IsNullOrWhiteSpace(installed.InstallRoot)) {
                dataParent = Path.GetDirectoryName(installed.InstallRoot);
                folderLabel.Text = installed.InstallRoot;
                return;
            }
            var saved = ReadJson<SavedLocation>(Path.Combine(localState, "data_location.json"));
            if (saved != null && !String.IsNullOrWhiteSpace(saved.Path) && Directory.Exists(saved.Path)) {
                dataParent = saved.Path;
                folderLabel.Text = Path.Combine(dataParent, "CampusRiskCenter");
            }
        }

        private void SaveDataLocation()
        {
            try {
                Directory.CreateDirectory(localState);
                using (var stream = File.Create(Path.Combine(localState, "data_location.json")))
                    new DataContractJsonSerializer(typeof(SavedLocation)).WriteObject(stream,
                        new SavedLocation { Path = dataParent });
            } catch (Exception ex) { Append("保存数据位置失败：" + ex.Message); }
        }

        private async Task<bool> EnsurePrerequisitesAsync()
        {
            if (prerequisitesReady) return true;
            if (busy) return false;
            var script = Path.Combine(package, "bootstrap_prerequisites.ps1");
            if (!File.Exists(script)) { Append("缺少 bootstrap_prerequisites.ps1，请补齐应用文件。"); return false; }
            busy = true;
            startButton.Enabled = false;
            try {
                Append("正在检查 Python 3.11 和 WebView2；缺少时会自动下载并安装。请保持网络连接。");
                int exit = await Task.Run(() => RunLauncher(
                    "-NoProfile -ExecutionPolicy Bypass -File " + Quote(script), ""));
                if (exit == 0) {
                    prerequisitesReady = true;
                    Append("电脑运行环境已就绪。");
                    if (!Installed() && (!File.Exists(Path.Combine(package, "site", "center_config.json")) ||
                            !File.Exists(Path.Combine(package, "site", "site_manifest.json"))))
                        Append("电脑环境已完成；当前交付包尚缺设备接入配置，请联系安装人员补齐。");
                    return true;
                }
                if (exit == 10) {
                    var answer = MessageBox.Show("电脑运行环境已安装。现在重启应用以继续配置？",
                        "校园风险语言中心", MessageBoxButtons.YesNo, MessageBoxIcon.Information);
                    if (answer == DialogResult.Yes) Application.Restart();
                    else Append("请关闭后重新打开应用，继续选择数据目录并启动中心。");
                    return false;
                }
                Append("环境安装未完成。请检查网络或上方错误，然后点击“重新检查”。");
                return false;
            } catch (Exception ex) { Append("环境检查失败：" + ex.Message); return false; }
            finally { busy = false; startButton.Enabled = true; }
        }

        private void RefreshStatus()
        {
            bool ready = HealthReady();
            bool installed = Installed();
            bool site = File.Exists(Path.Combine(package, "site", "center_config.json")) &&
                File.Exists(Path.Combine(package, "site", "site_manifest.json"));
            bool python = HasPython311();
            log.Text = "中心本机服务：" + (ready ? "已就绪" : "未启动") + Environment.NewLine +
                "本应用安装记录：" + (installed ? "已存在" : "首次使用") + Environment.NewLine +
                "设备接入：" + (installed || site ? "已配置" : "待安装人员完成") + Environment.NewLine +
                "运行环境：" + (python ? "已检测到 Python" : "正在自动检查") + Environment.NewLine;
            if (installed) {
                var pointer = ReadJson<InstallationPointer>(Path.Combine(localState, "installation.json"));
                if (pointer != null && !String.IsNullOrWhiteSpace(pointer.InstallRoot))
                    folderLabel.Text = pointer.InstallRoot;
                chooseFolderButton.Text = "更改数据位置";
                password.Enabled = false;
                passwordAgain.Enabled = false;
            } else {
                chooseFolderButton.Text = "选择数据存储位置";
            }
        }

        private static bool HasPython311()
        {
            try {
                var privatePython = Path.Combine(Environment.GetFolderPath(
                    Environment.SpecialFolder.LocalApplicationData),
                    "CampusRiskCenter", "Python311", "python.exe");
                if (File.Exists(privatePython)) {
                    using (var local = Process.Start(new ProcessStartInfo {
                        FileName = privatePython,
                        Arguments = "-c \"import sys;print(str(sys.version_info[0])+'.'+str(sys.version_info[1]))\"",
                        UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true })) {
                        string found = local.StandardOutput.ReadToEnd().Trim();
                        local.WaitForExit(2500);
                        if (local.HasExited && local.ExitCode == 0 && found == "3.11") return true;
                    }
                }
                using (var process = Process.Start(new ProcessStartInfo {
                    FileName = "py.exe", Arguments = "-3.11 -c \"import sys;print(str(sys.version_info[0])+'.'+str(sys.version_info[1]))\"",
                    UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true })) {
                    string version = process.StandardOutput.ReadToEnd().Trim();
                    process.WaitForExit(2500);
                    return process.HasExited && process.ExitCode == 0 && version == "3.11";
                }
            } catch { return false; }
        }

        private static string GetTailscaleIp()
        {
            const string executable = @"C:\Program Files\Tailscale\tailscale.exe";
            if (!File.Exists(executable)) return "";
            try {
                using (var process = Process.Start(new ProcessStartInfo {
                    FileName = executable, Arguments = "ip -4", UseShellExecute = false,
                    CreateNoWindow = true, RedirectStandardOutput = true })) {
                    string ip = process.StandardOutput.ReadToEnd().Trim();
                    process.WaitForExit(2500);
                    return process.HasExited && process.ExitCode == 0 && ip.StartsWith("100.") ? ip : "";
                }
            } catch { return ""; }
        }

        [DataContract]
        private sealed class DeviceManifest
        {
            [DataMember(Name = "device_ids")] public string[] DeviceIds;
            [DataMember(Name = "board_ips")] public string[] BoardIps;
        }

        private DeviceManifest LoadDevices()
        {
            string[] candidates = {
                Path.Combine(package, "site", "site_manifest.json"),
                Path.Combine(package, "config", "site_manifest.json"),
                Path.Combine(package, "preview_devices.json")
            };
            foreach (string file in candidates) {
                if (!File.Exists(file)) continue;
                try {
                    using (var stream = File.OpenRead(file)) {
                        var serializer = new DataContractJsonSerializer(typeof(DeviceManifest));
                        var result = (DeviceManifest)serializer.ReadObject(stream);
                        if (result != null && result.DeviceIds != null && result.BoardIps != null &&
                            result.DeviceIds.Length == result.BoardIps.Length) return result;
                    }
                } catch { }
            }
            return null;
        }

        private async Task RefreshDevicesAsync()
        {
            if (deviceProbeRunning || IsDisposed) return;
            deviceProbeRunning = true;
            try {
                DeviceManifest devices = LoadDevices();
                var checks = new Task<bool>[deviceLabels.Length];
                for (int i = 0; i < deviceLabels.Length; i++) {
                    string name = devices != null && i < devices.DeviceIds.Length ? devices.DeviceIds[i] : "设备" + (i + 1);
                    string ip = devices != null && i < devices.BoardIps.Length ? devices.BoardIps[i] : "";
                    if (String.IsNullOrEmpty(ip)) {
                        SetDeviceStatus(i, name, "未配置", false);
                        continue;
                    }
                    SetDeviceStatus(i, name, "检查中", false);
                    checks[i] = ProbeDeviceAsync(ip);
                }
                for (int i = 0; i < checks.Length; i++) {
                    if (checks[i] == null) continue;
                    bool online = await checks[i];
                    if (!IsDisposed) SetDeviceStatus(i, devices.DeviceIds[i], online ? "在线" : "离线", online);
                }
            } finally { deviceProbeRunning = false; }
        }

        private void SetDeviceStatus(int index, string name, string state, bool online)
        {
            var label = deviceLabels[index];
            label.Text = "● " + name + "  " + state;
            label.ForeColor = online ? Color.FromArgb(25, 122, 76) : Color.FromArgb(110, 124, 135);
            label.BackColor = online ? Color.FromArgb(230, 246, 237) : Color.FromArgb(239, 242, 244);
        }

        private static async Task<bool> ProbeDeviceAsync(string ip)
        {
            IPAddress address;
            if (!IPAddress.TryParse(ip, out address)) return false;
            using (var client = new TcpClient()) {
                try {
                    Task connect = client.ConnectAsync(address, 22);
                    return await Task.WhenAny(connect, Task.Delay(1400)) == connect &&
                        !connect.IsFaulted && client.Connected;
                } catch { return false; }
            }
        }

        private void ShowSetup()
        {
            setup.Visible = true;
            setup.BringToFront();
        }

        private void ShowBrowser(string url)
        {
            if (!browserReady) { ShowSetup(); Append("WebView2 尚未就绪。"); return; }
            setup.Visible = false;
            browser.Visible = true;
            browser.BringToFront();
            browser.Source = new Uri(url);
        }

        private void OpenCenter()
        {
            if (HealthReady()) ShowBrowser(CenterUrl);
            else { ShowSetup(); RefreshStatus(); Append("中心尚未启动；请先在本页完成配置并点击“检查并启动中心”。"); }
        }

        private void OpenGuide()
        {
            var file = Path.Combine(package, "操作指引.html");
            if (File.Exists(file)) ShowBrowser(new Uri(file).AbsoluteUri);
            else { ShowSetup(); Append("操作指引文件缺失：" + file); }
        }

        private static void OpenExternal(string url)
        {
            try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); }
            catch (Exception ex) { MessageBox.Show("无法打开：" + ex.Message, "校园风险语言中心"); }
        }

        private async Task StartCenter()
        {
            if (busy) return;
            if (!Installed() && !File.Exists(Path.Combine(package, "site", "center_config.json")) && HealthReady()) {
                if (!browserReady) await InitializeBrowser();
                OpenCenter();
                return;
            }
            if (!await EnsurePrerequisitesAsync()) return;
            if (!browserReady) await InitializeBrowser();
            var launcher = Path.Combine(package, "launcher.ps1");
            if (!File.Exists(launcher)) { Append("缺少 launcher.ps1，请联系交付人员补齐应用文件。"); return; }
            bool first = !Installed();
            string hash = "";
            if (first) {
                if (!File.Exists(Path.Combine(package, "site", "center_config.json")) ||
                        !File.Exists(Path.Combine(package, "site", "site_manifest.json"))) {
                    Append("当前交付包尚缺设备接入配置，请联系安装人员补齐。已选数据位置会保留。");
                    return;
                }
                if (dataParent.Length == 0) { Append("请先选择数据存储位置。"); return; }
                if (password.Text != passwordAgain.Text || password.Text.Length < 8 || password.Text.Length > 128) {
                    Append("网页登录密码需为 8–128 字符，并且两次输入一致。"); return;
                }
                hash = HashPassword(password.Text);
                password.Clear(); passwordAgain.Clear();
            }
            busy = true;
            startButton.Enabled = false;
            Append("正在检查中心环境并启动；首次安装可能需要几分钟。请保持窗口打开。 ");
            string arguments = "-NoProfile -ExecutionPolicy Bypass -File " + Quote(launcher) + " -NoBrowser";
            if (first) arguments += " -DataParent " + Quote(dataParent) + " -PasswordHashFromStdin";
            try {
                int exit = await Task.Run(() => RunLauncher(arguments, hash));
                if (exit == 0 && HealthReady()) { Append("中心服务已就绪。"); OpenCenter(); }
                else Append("中心尚未就绪。请查看上方错误；配置和已有录音未被清除。");
            } catch (Exception ex) { Append("启动失败：" + ex.Message); }
            finally { busy = false; startButton.Enabled = true; }
        }

        private int RunLauncher(string arguments, string hash)
        {
            var info = new ProcessStartInfo {
                FileName = "powershell.exe", Arguments = arguments,
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            using (var process = new Process { StartInfo = info }) {
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (e.Data != null) Append(e.Data);
                };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (e.Data != null) Append("错误：" + e.Data);
                };
                process.Start();
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                if (hash.Length > 0) process.StandardInput.WriteLine(hash);
                process.StandardInput.Close();
                process.WaitForExit();
                return process.ExitCode;
            }
        }

        private void Append(string message)
        {
            if (InvokeRequired) { BeginInvoke(new Action<string>(Append), message); return; }
            if (log.TextLength > 24000) log.Text = log.Text.Substring(log.TextLength - 16000);
            log.AppendText(Environment.NewLine + message + Environment.NewLine);
        }

        private static string Quote(string value)
        {
            return "\"" + value.Replace("\"", "\"\"") + "\"";
        }

        private static string HashPassword(string secret)
        {
            var salt = new byte[16];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(salt);
            using (var derive = new Rfc2898DeriveBytes(secret, salt, 600000, HashAlgorithmName.SHA256)) {
                return "pbkdf2_sha256$600000$" + Hex(salt) + "$" + Hex(derive.GetBytes(32));
            }
        }

        private static string Hex(byte[] bytes)
        {
            var result = new StringBuilder(bytes.Length * 2);
            foreach (byte b in bytes) result.Append(b.ToString("x2"));
            return result.ToString();
        }
    }

    // Windows 文件资源管理器式文件夹选择窗口。
    internal static class ModernFolderPicker
    {
        private const uint PickFolders = 0x20;
        private const uint ForceFileSystem = 0x40;
        private const uint PathMustExist = 0x800;
        private const uint FileSystemPath = 0x80058000;

        [ComImport, Guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")]
        private class NativeOpenDialog { }

        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
         Guid("D57C7288-D4AD-4768-BE02-9D969532D960")]
        private interface IFileOpenDialog
        {
            [PreserveSig] int Show(IntPtr owner);
            void SetFileTypes(uint count, IntPtr filters);
            void SetFileTypeIndex(uint index);
            void GetFileTypeIndex(out uint index);
            void Advise(IntPtr events, out uint cookie);
            void Unadvise(uint cookie);
            void SetOptions(uint options);
            void GetOptions(out uint options);
            void SetDefaultFolder(IntPtr folder);
            void SetFolder(IntPtr folder);
            void GetFolder(out IntPtr folder);
            void GetCurrentSelection(out IntPtr selection);
            void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
            void GetFileName(out IntPtr name);
            void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
            void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void GetResult(out IShellItem result);
            void AddPlace(IntPtr item, int placement);
            void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string extension);
            void Close(int result);
            void SetClientGuid(ref Guid guid);
            void ClearClientData();
            void SetFilter(IntPtr filter);
        }

        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
         Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")]
        private interface IShellItem
        {
            void BindToHandler(IntPtr context, ref Guid handlerId, ref Guid interfaceId, out IntPtr handler);
            void GetParent(out IShellItem parent);
            void GetDisplayName(uint nameType, out IntPtr name);
            void GetAttributes(uint mask, out uint attributes);
            void Compare(IShellItem other, uint hint, out int order);
        }

        internal static string SelectFolder(IntPtr owner)
        {
            IFileOpenDialog dialog = null;
            IShellItem selected = null;
            IntPtr name = IntPtr.Zero;
            try {
                dialog = (IFileOpenDialog)new NativeOpenDialog();
                uint options;
                dialog.GetOptions(out options);
                dialog.SetOptions(options | PickFolders | ForceFileSystem | PathMustExist);
                dialog.SetTitle("选择数据存储位置");
                if (dialog.Show(owner) != 0) return null;
                dialog.GetResult(out selected);
                selected.GetDisplayName(FileSystemPath, out name);
                return Marshal.PtrToStringUni(name);
            } finally {
                if (name != IntPtr.Zero) Marshal.FreeCoTaskMem(name);
                if (selected != null) Marshal.ReleaseComObject(selected);
                if (dialog != null) Marshal.ReleaseComObject(dialog);
            }
        }
    }
}
