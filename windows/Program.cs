using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace ClaudeHelm;

static class Program
{
    static readonly string BaseDir = AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
    public static readonly string Port = string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("CLAUDE_HELM_PORT"))
        ? "8765" : Environment.GetEnvironmentVariable("CLAUDE_HELM_PORT");
    static readonly string BaseUrl = $"http://127.0.0.1:{Port}";
    static readonly string InstanceToken = Guid.NewGuid().ToString("N");
    static Process _server;
    static readonly object LogLock = new();

    [STAThread]
    static void Main()
    {
        ApplicationConfiguration.Initialize();
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException += (s, e) => Log("ui", e.Exception?.ToString() ?? "unknown");
        using var form = new MainForm();
        Application.Run(form);
        StopServer();
    }

    public static void Log(string tag, string line)
    {
        try
        {
            var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config", "claude-local-view");
            Directory.CreateDirectory(dir);
            lock (LogLock)
                File.AppendAllText(Path.Combine(dir, "server.log"),
                    $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} [{tag}] {line}\n", Encoding.UTF8);
        }
        catch { }
    }

    public static string BaseAddress => BaseUrl;
    public static string Token => InstanceToken;

    public static void StartServer()
    {
        if (_server != null) return;
        var exe = Path.Combine(BaseDir, "ccview-server.exe");
        if (!File.Exists(exe))
        {
            Log("app", "missing ccview-server.exe next to Claude Helm.exe: " + exe);
            return;
        }
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = exe,
                Arguments = $"--port {Port}",
                WorkingDirectory = BaseDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };
            foreach (string key in psi.Environment.Keys.ToList())
            {
                var ku = key.ToUpperInvariant();
                if (ku.StartsWith("_PYI_") || ku.StartsWith("_MEIPASS") || ku == "PYTHONHOME" || ku == "PYTHONPATH")
                    psi.Environment.Remove(key);
            }
            psi.Environment["CCVIEW_FROM_DESKTOP_APP"] = "1";
            psi.Environment["CCVIEW_NO_OPEN"] = "1";
            psi.Environment["CLAUDE_HELM_APP_PID"] = Environment.ProcessId.ToString();
            psi.Environment["CLAUDE_HELM_INSTANCE_TOKEN"] = InstanceToken;
            var verFile = Path.Combine(BaseDir, "VERSION");
            if (File.Exists(verFile))
            {
                var v = File.ReadAllText(verFile).Trim().Split(' ')[0];
                if (v.Length > 0) psi.Environment["CLAUDE_HELM_APP_VERSION"] = v;
            }
            var p = Process.Start(psi);
            if (p == null) return;
            _server = p;
            p.OutputDataReceived += (s, e) => { if (e.Data != null) Log("server", e.Data); };
            p.ErrorDataReceived += (s, e) => { if (e.Data != null) Log("server", e.Data); };
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
        }
        catch (Exception e)
        {
            Log("app", "start server failed: " + e);
        }
    }

    static void StopServer()
    {
        var p = _server;
        _server = null;
        if (p == null) return;
        try
        {
            if (!p.HasExited)
            {
                p.Kill();
                p.WaitForExit(3000);
            }
        }
        catch { }
    }
}

class MainForm : Form
{
    readonly WebView2 _web = new() { Dock = DockStyle.Fill };
    readonly Label _loading = new()
    {
        Dock = DockStyle.Fill,
        Text = "正在启动 Claude Helm 本地服务…",
        TextAlign = ContentAlignment.MiddleCenter,
        Font = new Font("Microsoft YaHei UI", 11f),
        ForeColor = Color.FromArgb(0x33, 0x41, 0x55),
    };
    readonly HttpClient _http = new() { Timeout = TimeSpan.FromSeconds(2) };

    public MainForm()
    {
        Text = "Claude Helm";
        Width = 1320;
        Height = 860;
        MinimumSize = new Size(960, 620);
        StartPosition = FormStartPosition.CenterScreen;
        Controls.Add(_web);
        Controls.Add(_loading);
        Shown += async (s, e) => await InitAsync();
    }

    async Task InitAsync()
    {
        var userData = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ClaudeHelm", "WebView2");
        CoreWebView2Environment env = null;
        try
        {
            env = await CoreWebView2Environment.CreateAsync(null, userData);
        }
        catch (Exception e)
        {
            Program.Log("webview2", "create env failed: " + e);
        }
        try
        {
            if (env != null) await _web.EnsureCoreWebView2Async(env);
            else await _web.EnsureCoreWebView2Async();
        }
        catch (Exception e)
        {
            _loading.Text = "未找到 Microsoft Edge WebView2 运行时。\n\n请安装「Microsoft Edge WebView2 Runtime」（Win10/11 通常已自带）后重新打开 Claude Helm。\n\n" + e.Message;
            Program.Log("webview2", "init failed: " + e);
            return;
        }

        var core = _web.CoreWebView2;
        core.Settings.IsStatusBarEnabled = false;
        core.Settings.AreDevToolsEnabled = true;
        core.NewWindowRequested += (s, e) =>
        {
            e.Handled = true;
            var uri = e.Uri ?? "";
            if (uri.StartsWith(Program.BaseAddress, StringComparison.OrdinalIgnoreCase))
            {
                core.Navigate(uri);
            }
            else if (uri.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || uri.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
            {
                try { Process.Start(new ProcessStartInfo(uri) { UseShellExecute = true }); } catch { }
            }
        };
        await core.AddScriptToExecuteOnDocumentCreatedAsync(
            "window.webkit = window.webkit || { messageHandlers: { helm: { postMessage: function(o) {" +
            "  try { window.chrome.webview.postMessage(JSON.stringify(o)); } catch (e) {} } } } };");
        core.WebMessageReceived += (s, e) =>
        {
            try
            {
                var raw = e.TryGetWebMessageAsString();
                using var doc = JsonDocument.Parse(raw);
                if (doc.RootElement.TryGetProperty("action", out var act) && act.GetString() == "quit")
                    BeginInvoke(new Action(Close));
            }
            catch { }
        };

        var ok = await WaitForServerAsync();
        if (!ok)
        {
            _loading.Text = $"无法连接本实例的本地服务 {Program.BaseAddress}\n（端口 {Program.Port} 可能被其他程序占用）\n\n日志：~/.config/claude-local-view/server.log";
            return;
        }
        _loading.Visible = false;
        core.Navigate(Program.BaseAddress + "/");
    }

    async Task<bool> WaitForServerAsync()
    {
        // 已有本软件服务在监听该端口时不另起进程，直接复用
        if (await ProbeTokenAsync() != 0) return true;
        Program.StartServer();
        for (int i = 0; i < 100; i++)
        {
            var r = await ProbeTokenAsync();
            if (r == 1) return true;
            if (r == 2)
            {
                // 200 但 token 不同：端口被另一个 Claude Helm 实例占用 → 直接复用那个实例
                return true;
            }
            await Task.Delay(200);
        }
        return false;
    }

    // 1 = 本实例 token 匹配；2 = 有响应但 token 不匹配；0 = 未就绪
    async Task<int> ProbeTokenAsync()
    {
        try
        {
            var txt = await _http.GetStringAsync(Program.BaseAddress + "/api/diagnostics");
            using var doc = JsonDocument.Parse(txt);
            if (doc.RootElement.TryGetProperty("instance_token", out var tok) && tok.GetString() == Program.Token)
                return 1;
            return 2;
        }
        catch
        {
            return 0;
        }
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        base.OnFormClosed(e);
        try { _web.Dispose(); } catch { }
    }
}
