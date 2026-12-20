import Cocoa
import WebKit

class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var webView: WKWebView!
    var serverProcess: Process?
    var loadTries = 0
    let appPort: String = ProcessInfo.processInfo.environment["CLAUDE_HELM_PORT"] ?? "8765"
    var baseURL: String { "http://127.0.0.1:\(appPort)" }
    let instanceToken = UUID().uuidString

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        setupMenu()

        let visible = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
        let w = min(1320, visible.width - 80)
        let h = min(860, visible.height - 60)
        let frame = NSRect(x: visible.midX - w / 2, y: visible.midY - h / 2, width: w, height: h)
        window = NSWindow(contentRect: frame,
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Claude Helm"
        window.minSize = NSSize(width: 960, height: 620)
        window.isReleasedWhenClosed = false
        window.center()

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.userContentController.add(self, name: "helm")
        webView = WKWebView(frame: window.contentView!.bounds, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        window.contentView?.addSubview(webView)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        startServerIfNeeded()
        waitForServer()
    }

    // 关闭窗口不退出：后端（8787 路由代理、定时任务调度、窗口监控）继续在后台运行。
    // 真正退出请用 ⌘Q / 菜单「退出 Claude Helm」，此时 applicationWillTerminate 会结束服务进程。
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            showMainWindow()
        }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let p = serverProcess, p.isRunning { p.terminate() }
    }

    @objc func showMainWindow() {
        window.deminiaturize(nil)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc func closeMainWindow() {
        window.performClose(nil)
    }

    func setupMenu() {
        let mainMenu = NSMenu()

        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 Claude Helm",
                        action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "隐藏 Claude Helm",
                        action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "退出 Claude Helm",
                        action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: Selector(("cut:")), keyEquivalent: "x")
        editMenu.addItem(withTitle: "复制", action: Selector(("copy:")), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: Selector(("paste:")), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: Selector(("selectAll:")), keyEquivalent: "a")
        editItem.submenu = editMenu

        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "显示")
        let reloadItem = NSMenuItem(title: "重新载入", action: #selector(reloadPage), keyEquivalent: "r")
        reloadItem.target = self
        viewMenu.addItem(reloadItem)
        viewItem.submenu = viewMenu

        let winItem = NSMenuItem()
        mainMenu.addItem(winItem)
        let winMenu = NSMenu(title: "窗口")
        let openItem = NSMenuItem(title: "打开主窗口", action: #selector(showMainWindow), keyEquivalent: "0")
        openItem.target = self
        winMenu.addItem(openItem)
        let closeItem = NSMenuItem(title: "关闭窗口", action: #selector(closeMainWindow), keyEquivalent: "w")
        closeItem.target = self
        winMenu.addItem(closeItem)
        winMenu.addItem(NSMenuItem.separator())
        winMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winItem.submenu = winMenu

        NSApp.mainMenu = mainMenu
    }

    @objc func reloadPage() {
        webView?.reload()
    }

    func startServerIfNeeded() {
        guard let res = Bundle.main.resourceURL else { return }
        let exe = res.appendingPathComponent("server/ccview-server")
        guard FileManager.default.isExecutableFile(atPath: exe.path) else { return }
        let p = Process()
        p.executableURL = exe
        p.arguments = ["--port", appPort]
        var env = ProcessInfo.processInfo.environment
        env["CCVIEW_FROM_DESKTOP_APP"] = "1"
        env["CCVIEW_NO_OPEN"] = "1"   // 由原生窗口承载界面，服务端不要再弹浏览器标签页
        env["CLAUDE_HELM_APP_BUNDLE"] = Bundle.main.bundleURL.path
        env["CLAUDE_HELM_APP_PID"] = String(ProcessInfo.processInfo.processIdentifier)
        env["CLAUDE_HELM_INSTANCE_TOKEN"] = instanceToken
        if let ver = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String {
            env["CLAUDE_HELM_APP_VERSION"] = ver
        }
        p.environment = env
        let logDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/claude-local-view")
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logURL = logDir.appendingPathComponent("server.log")
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        if let fh = try? FileHandle(forWritingTo: logURL) {
            fh.seekToEndOfFile()
            p.standardOutput = fh
            p.standardError = fh
        }
        do {
            try p.run()
            serverProcess = p
        } catch {
            // 端口可能已由本软件其它实例占用；下面仍会尝试连接
        }
    }

    func waitForServer() {
        loadTries = 60
        pollServer()
    }

    func pollServer() {
        guard let url = URL(string: baseURL + "/api/diagnostics") else { return }
        var req = URLRequest(url: url)
        req.timeoutInterval = 0.8
        req.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        let expectedToken = instanceToken
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            var ok = (resp as? HTTPURLResponse)?.statusCode == 200
            if ok, let d = data,
               let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                ok = (obj["instance_token"] as? String) == expectedToken
            } else {
                ok = false
            }
            DispatchQueue.main.async {
                if ok {
                    self.loadMainPage()
                } else if self.loadTries > 0 {
                    self.loadTries -= 1
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { self.pollServer() }
                } else {
                    self.showError("无法连接本实例的本地服务 \(self.baseURL)（端口 8765 可能被其他实例占用）")
                }
            }
        }.resume()
    }

    func loadMainPage() {
        if let url = URL(string: baseURL) {
            webView.load(URLRequest(url: url))
        }
    }

    func showError(_ msg: String) {
        let html = "<html><body style='font-family:-apple-system;padding:40px;color:#333'><h3>Claude Helm</h3><p>\(msg)</p><p>请检查端口 8765 是否被占用，或查看 ~/.config/claude-local-view/server.log</p></body></html>"
        webView.loadHTMLString(html, baseURL: nil)
    }

    // MARK: - WKScriptMessageHandler (页内按钮触发 App 优雅退出，供自动更新替换应用包)
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "helm", message.frameInfo.isMainFrame else { return }
        if let pageURL = message.webView?.url,
           pageURL.scheme == "http", pageURL.host == "127.0.0.1",
           pageURL.port == (Int(appPort) ?? 8765) {
            // 仅信任本机 8765 的本页主框架
        } else {
            return
        }
        if let body = message.body as? [String: Any],
           let action = body["action"] as? String, action == "quit" {
            DispatchQueue.main.async { NSApp.terminate(nil) }
        }
    }

    // MARK: - WKUIDelegate (JS alert / confirm / prompt)
    func webView(_ webView: WKWebView,
                 runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "Claude Helm"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        if let w = webView.window {
            alert.beginSheetModal(for: w) { _ in completionHandler() }
        } else {
            alert.runModal()
            completionHandler()
        }
    }

    func webView(_ webView: WKWebView,
                 runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "Claude Helm"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        if let w = webView.window {
            alert.beginSheetModal(for: w) { resp in
                completionHandler(resp == .alertFirstButtonReturn)
            }
        } else {
            completionHandler(alert.runModal() == .alertFirstButtonReturn)
        }
    }

    func webView(_ webView: WKWebView,
                 runJavaScriptTextInputPanelWithPrompt prompt: String,
                 defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (String?) -> Void) {
        completionHandler(defaultText)
    }

    func webView(_ webView: WKWebView,
                 createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if navigationAction.targetFrame == nil, let url = navigationAction.request.url {
            webView.load(URLRequest(url: url))
        }
        return nil
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
