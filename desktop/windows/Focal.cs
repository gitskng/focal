using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("Focal")]
[assembly: AssemblyProduct("Focal")]
[assembly: AssemblyVersion("0.7.3.0")]

static class Program
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetDllDirectory(string lpPathName);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibrary(string lpFileName);

    [STAThread]
    static int Main()
    {
        try {
            BootstrapEmbeddedRuntime();
            return RunFocalApp();
        } catch (Exception ex) {
            MessageBox.Show(ex.Message, "Focal", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    static void BootstrapEmbeddedRuntime()
    {
        AppDomain.CurrentDomain.AssemblyResolve += OnResolveAssembly;
        Assembly self = Assembly.GetExecutingAssembly();
        using (Stream s = self.GetManifestResourceStream("WebView2Loader.dll")) {
            if (s == null) return;
            string rtDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                @"Focal\runtime\1.0.2903.40");
            Directory.CreateDirectory(rtDir);
            string loaderPath = Path.Combine(rtDir, "WebView2Loader.dll");
            bool needWrite = !File.Exists(loaderPath);
            if (!needWrite) {
                try {
                    needWrite = new FileInfo(loaderPath).Length != s.Length;
                } catch (IOException) { }
            }
            if (needWrite) {
                try {
                    using (FileStream fs = new FileStream(loaderPath, FileMode.Create, FileAccess.Write, FileShare.Read)) {
                        s.CopyTo(fs);
                    }
                } catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            SetDllDirectory(rtDir);
            LoadLibrary(loaderPath);
        }
    }

    static Assembly OnResolveAssembly(object sender, ResolveEventArgs args)
    {
        string shortName = new AssemblyName(args.Name).Name;
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream(shortName + ".dll")) {
            if (s == null) return null;
            byte[] raw = new byte[s.Length];
            int offset = 0;
            while (offset < raw.Length) {
                int n = s.Read(raw, offset, raw.Length - offset);
                if (n <= 0) break;
                offset += n;
            }
            return Assembly.Load(raw);
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int RunFocalApp()
    {
        return FocalApp.RunMain();
    }
}

sealed class FocalApp : ApplicationContext
{
    public static readonly string DataDir = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Focal");
    static readonly string ConfigPath = Path.Combine(DataDir, "connection.cfg");
    const string InstanceName = @"Local\local.lab.focal.desktop";

    readonly List<FocalWindow> windows = new List<FocalWindow>();
    readonly EventWaitHandle activateSignal;
    readonly System.Windows.Forms.Timer pollTimer = new System.Windows.Forms.Timer { Interval = 300 };
    Task<CoreWebView2Environment> webEnvTask;
    Process sshProcess;

    public string Mode = "url";
    public string ServerUrl = "";
    public string SshTarget = "";
    public int SshRemotePort = 8765;
    public Uri ActiveUri;

    public static int RunMain()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Directory.CreateDirectory(DataDir);
        bool first;
        using (var sig = new EventWaitHandle(false, EventResetMode.AutoReset, InstanceName, out first)) {
            if (!first) {
                sig.Set();
                return 0;
            }
            using (var ctx = new FocalApp(sig)) {
                ctx.Start();
                Application.Run(ctx);
            }
        }
        return 0;
    }

    FocalApp(EventWaitHandle sig)
    {
        activateSignal = sig;
        LoadConfig();
    }

    void LoadConfig()
    {
        if (!File.Exists(ConfigPath)) return;
        try {
            foreach (string raw in File.ReadAllLines(ConfigPath)) {
                int eq = raw.IndexOf('=');
                if (eq <= 0) continue;
                string k = raw.Substring(0, eq).Trim();
                string v = raw.Substring(eq + 1).Trim();
                if (k == "mode" && (v == "url" || v == "ssh")) Mode = v;
                else if (k == "url" && v.Length > 0) ServerUrl = v;
                else if (k == "ssh" && v.Length > 0) SshTarget = v;
                else if (k == "port") {
                    int p;
                    if (int.TryParse(v, out p) && p > 0) SshRemotePort = p;
                }
            }
        } catch (IOException) { }
    }

    public void SaveConfig()
    {
        try {
            File.WriteAllLines(ConfigPath, new string[] {
                "mode=" + Mode,
                "url=" + ServerUrl,
                "ssh=" + SshTarget,
                "port=" + SshRemotePort.ToString()
            });
        } catch (IOException) { }
    }

    public Task<CoreWebView2Environment> GetBrowserEnvironment()
    {
        if (webEnvTask == null) {
            string profile = Path.Combine(DataDir, "Profile");
            Directory.CreateDirectory(profile);
            webEnvTask = CoreWebView2Environment.CreateAsync(null, profile);
        }
        return webEnvTask;
    }

    public void Start()
    {
        OpenWindow(null);
        pollTimer.Tick += OnPoll;
        pollTimer.Start();
        ConnectAndLoad();
    }

    void OnPoll(object sender, EventArgs e)
    {
        if (windows.Count == 0) return;
        if (activateSignal.WaitOne(0)) {
            FocalWindow top = windows[windows.Count - 1];
            if (top.WindowState == FormWindowState.Minimized) top.WindowState = FormWindowState.Normal;
            top.Activate();
        }
    }

    public void OpenWindow(FocalWindow source)
    {
        var win = new FocalWindow(this);
        if (source != null) {
            win.StartPosition = FormStartPosition.Manual;
            win.Bounds = new Rectangle(source.Left + 28, source.Top + 28, source.Width, source.Height);
        }
        windows.Add(win);
        win.Activated += delegate {
            windows.Remove(win);
            windows.Add(win);
        };
        win.FormClosed += delegate {
            windows.Remove(win);
            if (windows.Count == 0) {
                pollTimer.Stop();
                StopSsh();
                ExitThread();
            }
        };
        win.Show();
        if (ActiveUri != null) win.NavigateTo(ActiveUri);
    }

    void StopSsh()
    {
        if (sshProcess != null) {
            try {
                if (!sshProcess.HasExited) sshProcess.Kill();
            } catch (Exception) { }
            sshProcess.Dispose();
            sshProcess = null;
        }
    }

    static int GetFreeLoopbackPort()
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        int port = ((IPEndPoint)listener.LocalEndpoint).Port;
        listener.Stop();
        return port;
    }

    static bool CanConnectLoopback(int port)
    {
        try {
            using (var client = new TcpClient()) {
                IAsyncResult ar = client.BeginConnect("127.0.0.1", port, null, null);
                bool ok = ar.AsyncWaitHandle.WaitOne(250);
                if (!ok) return false;
                client.EndConnect(ar);
                return true;
            }
        } catch (Exception) {
            return false;
        }
    }

    public async void ConnectAndLoad()
    {
        StopSsh();
        if (Mode == "ssh") {
            if (SshTarget.Trim().Length == 0) {
                ShowSettingsDialog(windows.Count > 0 ? windows[windows.Count - 1] : null, null);
                return;
            }
            int localPort = GetFreeLoopbackPort();
            string forward = string.Format("127.0.0.1:{0}:127.0.0.1:{1}", localPort, SshRemotePort);
            var psi = new ProcessStartInfo {
                FileName = "ssh.exe",
                Arguments = string.Format("-o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -N -L {0} {1}", forward, SshTarget),
                UseShellExecute = false,
                CreateNoWindow = true
            };
            try {
                sshProcess = Process.Start(psi);
            } catch (Exception ex) {
                ShowSettingsDialog(windows.Count > 0 ? windows[windows.Count - 1] : null,
                    "Could not launch ssh.exe: " + ex.Message);
                return;
            }

            bool ready = await Task.Run<bool>((Func<bool>)delegate {
                var sw = Stopwatch.StartNew();
                while (sw.ElapsedMilliseconds < 10000) {
                    if (sshProcess == null || sshProcess.HasExited) return false;
                    if (CanConnectLoopback(localPort)) return true;
                    Thread.Sleep(120);
                }
                return false;
            });

            if (!ready) {
                ShowSettingsDialog(windows.Count > 0 ? windows[windows.Count - 1] : null,
                    "SSH tunnel to " + SshTarget + " (port " + SshRemotePort + ") did not connect. Check VPN/SSH keys or switch to Direct URL.");
                return;
            }
            ActiveUri = new Uri(string.Format("http://127.0.0.1:{0}/", localPort));
        } else {
            if (ServerUrl.Trim().Length == 0) {
                ShowSettingsDialog(windows.Count > 0 ? windows[windows.Count - 1] : null, null);
                return;
            }
            Uri parsed;
            if (!Uri.TryCreate(ServerUrl, UriKind.Absolute, out parsed) ||
                (parsed.Scheme != "http" && parsed.Scheme != "https")) {
                ShowSettingsDialog(windows.Count > 0 ? windows[windows.Count - 1] : null,
                    "Invalid server URL: " + ServerUrl);
                return;
            }
            ActiveUri = parsed;
        }

        foreach (FocalWindow w in windows.ToArray()) {
            w.NavigateTo(ActiveUri);
        }
    }

    public void TriggerSelfUpdate()
    {
        if (ActiveUri == null) return;
        string origin = ActiveUri.GetLeftPart(UriPartial.Authority);
        string psCmd = string.Format(
            "Start-Sleep -Milliseconds 900; [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; irm '{0}/win-install.ps1' | iex",
            origin);
        try {
            Process.Start(new ProcessStartInfo {
                FileName = "powershell.exe",
                Arguments = "-NoProfile -WindowStyle Hidden -Command \"" + psCmd + "\"",
                UseShellExecute = false,
                CreateNoWindow = true
            });
            StopSsh();
            Application.Exit();
        } catch (Exception ex) {
            MessageBox.Show("Self-update failed: " + ex.Message, "Focal", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    public void ShowSettingsDialog(IWin32Window owner, string errorMessage)
    {
        using (var dlg = new Form()) {
            dlg.Text = "Focal Server Connection";
            dlg.FormBorderStyle = FormBorderStyle.FixedDialog;
            dlg.StartPosition = owner != null ? FormStartPosition.CenterParent : FormStartPosition.CenterScreen;
            dlg.MaximizeBox = false;
            dlg.MinimizeBox = false;
            dlg.ClientSize = new Size(420, errorMessage != null ? 255 : 210);
            dlg.Font = SystemFonts.MessageBoxFont;

            int y = 14;
            if (errorMessage != null) {
                var errLbl = new Label {
                    Text = errorMessage,
                    ForeColor = Color.Firebrick,
                    Location = new Point(16, y),
                    Size = new Size(388, 38)
                };
                dlg.Controls.Add(errLbl);
                y += 44;
            }

            var modeLbl = new Label { Text = "Connection Mode:", Location = new Point(16, y + 4), Size = new Size(125, 22) };
            var modeBox = new ComboBox {
                DropDownStyle = ComboBoxStyle.DropDownList,
                Location = new Point(145, y),
                Size = new Size(258, 24)
            };
            modeBox.Items.Add("Direct URL (VPN / Tailscale)");
            modeBox.Items.Add("Automatic OpenSSH Tunnel");
            modeBox.SelectedIndex = Mode == "ssh" ? 1 : 0;
            dlg.Controls.Add(modeLbl);
            dlg.Controls.Add(modeBox);
            y += 36;

            var urlLbl = new Label { Text = "Server URL:", Location = new Point(16, y + 4), Size = new Size(125, 22) };
            var urlBox = new TextBox { Text = ServerUrl, Location = new Point(145, y), Size = new Size(258, 24) };
            dlg.Controls.Add(urlLbl);
            dlg.Controls.Add(urlBox);
            y += 36;

            var sshLbl = new Label { Text = "SSH Host & Port:", Location = new Point(16, y + 4), Size = new Size(125, 22) };
            var sshBox = new TextBox { Text = SshTarget, Location = new Point(145, y), Size = new Size(190, 24) };
            var portBox = new TextBox { Text = SshRemotePort.ToString(), Location = new Point(341, y), Size = new Size(62, 24) };
            dlg.Controls.Add(sshLbl);
            dlg.Controls.Add(sshBox);
            dlg.Controls.Add(portBox);
            y += 44;

            var btnOk = new Button { Text = "Connect", DialogResult = DialogResult.OK, Location = new Point(236, y), Size = new Size(80, 28) };
            var btnCancel = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel, Location = new Point(323, y), Size = new Size(80, 28) };
            dlg.AcceptButton = btnOk;
            dlg.CancelButton = btnCancel;
            dlg.Controls.Add(btnOk);
            dlg.Controls.Add(btnCancel);

            if (dlg.ShowDialog(owner) == DialogResult.OK) {
                Mode = modeBox.SelectedIndex == 1 ? "ssh" : "url";
                if (urlBox.Text.Trim().Length > 0) ServerUrl = urlBox.Text.Trim();
                if (sshBox.Text.Trim().Length > 0) SshTarget = sshBox.Text.Trim();
                int p;
                if (int.TryParse(portBox.Text.Trim(), out p) && p > 0) SshRemotePort = p;
                SaveConfig();
                ConnectAndLoad();
            }
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) {
            pollTimer.Dispose();
            StopSsh();
        }
        base.Dispose(disposing);
    }
}

sealed class FocalWindow : Form
{
    readonly FocalApp app;
    readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
    readonly Label loading = new Label {
        Text = "Connecting to Focal... (Press Ctrl+, for Server Settings)",
        Dock = DockStyle.Fill,
        TextAlign = ContentAlignment.MiddleCenter
    };
    Uri pendingUri;
    bool browserReady;
    bool fullScreen;
    FormWindowState prevWindowState;
    Rectangle prevBounds;
    Keys heldKey = Keys.None;

    public FocalWindow(FocalApp owner)
    {
        app = owner;
        Text = "Focal";
        Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        Rectangle area = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(1220, area.Width - 40), Math.Min(820, area.Height - 40));
        MinimumSize = new Size(480, 420);
        BackColor = Color.White;
        KeyPreview = true;
        Controls.Add(loading);
        Controls.Add(view);
        Shown += OnShown;
        KeyDown += OnShortcutKeyDown;
        KeyUp += delegate(object s, KeyEventArgs e) { if (heldKey == e.KeyCode) heldKey = Keys.None; };
    }

    async void OnShown(object sender, EventArgs e)
    {
        try {
            CoreWebView2Environment env = await app.GetBrowserEnvironment();
            if (IsDisposed) return;
            await view.EnsureCoreWebView2Async(env);
            if (IsDisposed) return;

            CoreWebView2 browser = view.CoreWebView2;
            browser.Settings.AreBrowserAcceleratorKeysEnabled = false;
            browser.Settings.IsStatusBarEnabled = false;
            await browser.AddScriptToExecuteOnDocumentCreatedAsync(
                "window.__FOCAL_DESKTOP__={platform:'windows',shellVersion:3};");
            browser.WebMessageReceived += delegate(object s, CoreWebView2WebMessageReceivedEventArgs we) {
                try {
                    if (we.TryGetWebMessageAsString() == "focal-update-shell") {
                        BeginInvoke((Action)delegate { app.TriggerSelfUpdate(); });
                    }
                } catch (ArgumentException) { }
            };
            browser.DocumentTitleChanged += delegate {
                string t = browser.DocumentTitle;
                Text = !string.IsNullOrEmpty(t) ? t : "Focal";
            };
            browser.NavigationCompleted += OnNavigationCompleted;

            view.KeyDown += OnShortcutKeyDown;
            view.KeyUp += delegate(object s, KeyEventArgs ke) { if (heldKey == ke.KeyCode) heldKey = Keys.None; };
            view.LostFocus += delegate { heldKey = Keys.None; };

            browserReady = true;
            if (pendingUri != null) {
                browser.Navigate(pendingUri.AbsoluteUri);
            }
        } catch (WebView2RuntimeNotFoundException) {
            MessageBox.Show(
                "Microsoft Edge WebView2 Runtime is required. Install it from Microsoft and reopen Focal.",
                "Focal", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
        } catch (Exception ex) {
            MessageBox.Show(ex.Message, "Focal", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    public void NavigateTo(Uri uri)
    {
        pendingUri = uri;
        if (browserReady && !IsDisposed && view.CoreWebView2 != null) {
            view.CoreWebView2.Navigate(uri.AbsoluteUri);
        }
    }

    void OnNavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs e)
    {
        if (IsDisposed) return;
        if (!e.IsSuccess) {
            if (e.WebErrorStatus == CoreWebView2WebErrorStatus.OperationCanceled) return;
            BeginInvoke((Action)delegate {
                app.ShowSettingsDialog(this,
                    "Could not reach Focal server (" + e.WebErrorStatus.ToString() + "). Ensure VPN is connected or configure SSH.");
            });
            return;
        }
        if (!loading.IsDisposed) loading.Visible = false;
        view.BringToFront();
        view.Focus();
    }

    void OnShortcutKeyDown(object sender, KeyEventArgs e)
    {
        if (e.KeyData == Keys.F11) {
            e.Handled = true;
            if (heldKey == e.KeyCode) return;
            heldKey = e.KeyCode;
            BeginInvoke(new Action(ToggleFullScreen));
            return;
        }
        if (e.KeyData == Keys.F5 || e.KeyData == (Keys.Control | Keys.R)) {
            e.Handled = true;
            if (browserReady && view.CoreWebView2 != null) BeginInvoke((Action)delegate { view.CoreWebView2.Reload(); });
            return;
        }
        if (e.KeyData == (Keys.Control | Keys.Oemcomma)) {
            e.Handled = true;
            if (heldKey == e.KeyCode) return;
            heldKey = e.KeyCode;
            BeginInvoke((Action)delegate { app.ShowSettingsDialog(this, null); });
            return;
        }
        if (e.KeyData == (Keys.Control | Keys.Shift | Keys.N)) {
            e.Handled = true;
            if (heldKey == e.KeyCode) return;
            heldKey = e.KeyCode;
            BeginInvoke((Action)delegate { app.OpenWindow(this); });
            return;
        }
        if (e.KeyData == (Keys.Control | Keys.W)) {
            e.Handled = true;
            BeginInvoke(new Action(Close));
            return;
        }
        if (e.Control && !e.Shift && !e.Alt) {
            string js = null;
            if (e.KeyCode == Keys.N) js = "window.postMessage({type:'focal-new'}, '*')";
            else if (e.KeyCode == Keys.F) js = "window.postMessage({type:'focal-find'}, '*')";
            else if (e.KeyCode == Keys.D1) js = "window.postMessage({type:'focal-nav', view:'today'}, '*')";
            else if (e.KeyCode == Keys.D2) js = "window.postMessage({type:'focal-nav', view:'experiments'}, '*')";
            else if (e.KeyCode == Keys.D3) js = "window.postMessage({type:'focal-nav', view:'projects'}, '*')";
            else if (e.KeyCode == Keys.D4) js = "window.postMessage({type:'focal-nav', view:'lcm'}, '*')";
            else if (e.KeyCode == Keys.D5) js = "window.postMessage({type:'focal-nav', view:'protocols'}, '*')";

            if (js != null) {
                e.Handled = true;
                if (heldKey == e.KeyCode) return;
                heldKey = e.KeyCode;
                if (browserReady && view.CoreWebView2 != null) {
                    string script = js;
                    BeginInvoke((Action)delegate { view.CoreWebView2.ExecuteScriptAsync(script); });
                }
            }
        }
    }

    void ToggleFullScreen()
    {
        fullScreen = !fullScreen;
        if (fullScreen) {
            Screen scr = Screen.FromControl(this);
            prevWindowState = WindowState;
            WindowState = FormWindowState.Normal;
            prevBounds = Bounds;
            FormBorderStyle = FormBorderStyle.None;
            Bounds = scr.Bounds;
        } else {
            WindowState = FormWindowState.Normal;
            FormBorderStyle = FormBorderStyle.Sizable;
            Bounds = prevBounds;
            WindowState = prevWindowState;
        }
    }
}
