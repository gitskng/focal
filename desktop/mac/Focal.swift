import Cocoa
import WebKit

private let focalShellVersion = 3

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var windows: [FocalWindow] = []
    private var sshProcess: Process?
    private(set) var activeURL: URL?

    private var mode: String {
        get { UserDefaults.standard.string(forKey: "FocalMode") ?? "url" }
        set { UserDefaults.standard.set(newValue, forKey: "FocalMode") }
    }
    private var serverURLString: String {
        get { UserDefaults.standard.string(forKey: "FocalServerURL") ?? "" }
        set { UserDefaults.standard.set(newValue, forKey: "FocalServerURL") }
    }
    private var sshTarget: String {
        get { UserDefaults.standard.string(forKey: "FocalSSHTarget") ?? "" }
        set { UserDefaults.standard.set(newValue, forKey: "FocalSSHTarget") }
    }
    private var sshRemotePort: Int {
        get {
            let p = UserDefaults.standard.integer(forKey: "FocalSSHRemotePort")
            return p > 0 ? p : 8765
        }
        set { UserDefaults.standard.set(newValue, forKey: "FocalSSHRemotePort") }
    }

    private var frontWorkspace: FocalWindow? {
        let key = NSApp.keyWindow ?? NSApp.mainWindow
        return windows.first { $0.window === key } ?? windows.last
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMenus()
        openWindow()
        connectAndLoad()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { openWindow() }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopSSH()
    }

    private func stopSSH() {
        if let proc = sshProcess, proc.isRunning {
            proc.terminate()
        }
        sshProcess = nil
    }

    private func freeLocalPort() -> Int {
        let sock = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard sock >= 0 else { return 18765 }
        defer { _ = Darwin.close(sock) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let bindRes = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindRes == 0 else { return 18765 }
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.getsockname(sock, $0, &len)
            }
        }
        return Int(UInt16(bigEndian: addr.sin_port))
    }

    private func connectAndLoad() {
        stopSSH()
        if mode == "ssh" {
            if sshTarget.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                showConnectionSettings(errorText: nil)
                return
            }
            let localPort = freeLocalPort()
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            proc.arguments = [
                "-o", "BatchMode=yes",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ServerAliveInterval=30",
                "-N",
                "-L", "127.0.0.1:\(localPort):127.0.0.1:\(sshRemotePort)",
                sshTarget
            ]
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
            proc.environment = env
            do {
                try proc.run()
                sshProcess = proc
            } catch {
                showConnectionSettings(errorText: "Could not start SSH tunnel: \(error.localizedDescription)")
                return
            }
            let targetURL = URL(string: "http://127.0.0.1:\(localPort)/")!
            DispatchQueue.global(qos: .userInitiated).async {
                let deadline = Date().addingTimeInterval(10.0)
                while Date() < deadline && proc.isRunning {
                    if self.canConnect(port: localPort) {
                        DispatchQueue.main.async {
                            self.activeURL = targetURL
                            self.windows.forEach { $0.load(url: targetURL) }
                        }
                        return
                    }
                    Thread.sleep(forTimeInterval: 0.12)
                }
                DispatchQueue.main.async {
                    self.showConnectionSettings(errorText: "SSH tunnel to \(self.sshTarget) (port \(self.sshRemotePort)) did not respond. Check VPN/SSH keys or switch to Direct URL.")
                }
            }
        } else {
            if serverURLString.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                showConnectionSettings(errorText: nil)
                return
            }
            guard let url = URL(string: serverURLString), url.scheme != nil else {
                showConnectionSettings(errorText: "Invalid server URL: \(serverURLString)")
                return
            }
            activeURL = url
            windows.forEach { $0.load(url: url) }
        }
    }

    private func canConnect(port: Int) -> Bool {
        let sock = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard sock >= 0 else { return false }
        defer { _ = Darwin.close(sock) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = UInt16(port).bigEndian
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let rc = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return rc == 0
    }

    @objc func openWindow() {
        let w = FocalWindow(delegate: self, first: windows.isEmpty)
        windows.append(w)
        w.window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        if let url = activeURL {
            w.load(url: url)
        }
    }

    func windowClosed(_ w: FocalWindow) {
        windows.removeAll { $0 === w }
        if windows.isEmpty {
            NSApp.terminate(nil)
        }
    }

    @objc func reloadPage() { frontWorkspace?.web.reload() }
    @objc func newItem() { sendJS("focal-new") }
    @objc func focusFilter() { sendJS("focal-find") }
    @objc func navToday() { sendNav("today") }
    @objc func navExperiments() { sendNav("experiments") }
    @objc func navProjects() { sendNav("projects") }
    @objc func navLcm() { sendNav("lcm") }
    @objc func navProtocols() { sendNav("protocols") }
    @objc func openSettings() { showConnectionSettings(errorText: nil) }

    private func sendJS(_ type: String) {
        frontWorkspace?.web.evaluateJavaScript("window.postMessage({type:'\(type)'}, '*')")
    }
    private func sendNav(_ view: String) {
        frontWorkspace?.web.evaluateJavaScript("window.postMessage({type:'focal-nav', view:'\(view)'}, '*')")
    }

    func selfUpdateShell() {
        guard let url = activeURL, var comps = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return }
        comps.path = "/mac-install.sh"
        comps.query = nil
        guard let scriptURL = comps.url?.absoluteString else { return }
        let appPath = Bundle.main.bundlePath
        DispatchQueue.global(qos: .userInitiated).async {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/bin/bash")
            proc.arguments = ["-c", "curl -fsSL '\(scriptURL)' | bash && open -n '\(appPath)'"]
            try? proc.run()
            proc.waitUntilExit()
            if proc.terminationStatus == 0 {
                DispatchQueue.main.async { NSApp.terminate(nil) }
            }
        }
    }

    func showConnectionSettings(errorText: String?) {
        let alert = NSAlert()
        alert.messageText = "Connect to Focal Server"
        alert.informativeText = (errorText != nil ? "⚠️ \(errorText!)\n\n" : "") +
            "Enter your Focal server URL (over VPN / Tailscale / LAN) or connect automatically via SSH."
        alert.addButton(withTitle: "Connect")
        alert.addButton(withTitle: "Cancel")

        let stack = NSStackView(frame: NSRect(x: 0, y: 0, width: 360, height: 118))
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8

        let modePopup = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 360, height: 26), pullsDown: false)
        modePopup.addItems(withTitles: ["Direct Server URL (VPN / Tailscale)", "Automatic SSH Tunnel"])
        modePopup.selectItem(at: mode == "ssh" ? 1 : 0)

        let urlField = NSTextField(string: serverURLString)
        urlField.placeholderString = "http://your-server:8765"
        urlField.frame = NSRect(x: 0, y: 0, width: 360, height: 24)

        let sshField = NSTextField(string: sshTarget)
        sshField.placeholderString = "user@your-server"
        sshField.frame = NSRect(x: 0, y: 0, width: 260, height: 24)

        let portField = NSTextField(string: "\(sshRemotePort)")
        portField.placeholderString = "8765"
        portField.frame = NSRect(x: 0, y: 0, width: 88, height: 24)

        let sshRow = NSStackView(views: [sshField, portField])
        sshRow.orientation = .horizontal
        sshRow.spacing = 8

        stack.addArrangedSubview(modePopup)
        stack.addArrangedSubview(urlField)
        stack.addArrangedSubview(sshRow)

        urlField.widthAnchor.constraint(equalToConstant: 360).isActive = true
        sshField.widthAnchor.constraint(equalToConstant: 264).isActive = true
        portField.widthAnchor.constraint(equalToConstant: 88).isActive = true

        alert.accessoryView = stack
        if alert.runModal() == .alertFirstButtonReturn {
            mode = modePopup.indexOfSelectedItem == 1 ? "ssh" : "url"
            let u = urlField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if !u.isEmpty { serverURLString = u }
            let s = sshField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if !s.isEmpty { sshTarget = s }
            if let p = Int(portField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)), p > 0 {
                sshRemotePort = p
            }
            connectAndLoad()
        }
    }

    private func installMenus() {
        let bar = NSMenu()
        NSApp.mainMenu = bar
        func menu(_ title: String) -> NSMenu {
            let m = NSMenu(title: title)
            bar.addItem(withTitle: title, action: nil, keyEquivalent: "").submenu = m
            return m
        }

        let app = menu("Focal")
        app.addItem(withTitle: "About Focal", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(withTitle: "Server Connection…", action: #selector(openSettings), keyEquivalent: ",").target = self
        app.addItem(.separator())
        app.addItem(withTitle: "Hide Focal", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Quit Focal", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let file = menu("File")
        file.addItem(withTitle: "New Action", action: #selector(newItem), keyEquivalent: "n").target = self
        let nw = file.addItem(withTitle: "New Window", action: #selector(openWindow), keyEquivalent: "N")
        nw.keyEquivalentModifierMask = [.command, .shift]
        nw.target = self
        file.addItem(withTitle: "Reload", action: #selector(reloadPage), keyEquivalent: "r").target = self
        file.addItem(.separator())
        file.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")

        let edit = menu("Edit")
        for (lbl, sel, key) in [("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), ("Cut", "cut:", "x"),
                                ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.addItem(withTitle: lbl, action: Selector(sel), keyEquivalent: key)
        }
        edit.addItem(.separator())
        edit.addItem(withTitle: "Filter…", action: #selector(focusFilter), keyEquivalent: "f").target = self

        let nav = menu("Navigate")
        nav.addItem(withTitle: "Today", action: #selector(navToday), keyEquivalent: "1").target = self
        nav.addItem(withTitle: "Experiments", action: #selector(navExperiments), keyEquivalent: "2").target = self
        nav.addItem(withTitle: "Projects", action: #selector(navProjects), keyEquivalent: "3").target = self
        nav.addItem(withTitle: "RNA-Seq", action: #selector(navLcm), keyEquivalent: "4").target = self
        nav.addItem(withTitle: "Protocols", action: #selector(navProtocols), keyEquivalent: "5").target = self

        let win = menu("Window")
        NSApp.windowsMenu = win
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        let full = win.addItem(withTitle: "Toggle Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        full.keyEquivalentModifierMask = [.control, .command]
    }
}

final class FocalWindow: NSObject, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    unowned let appDelegate: AppDelegate
    let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 1180, height: 780),
        styleMask: [.titled, .resizable, .closable, .miniaturizable],
        backing: .buffered,
        defer: false
    )
    let web: WKWebView
    private let spinner = NSProgressIndicator()

    init(delegate: AppDelegate, first: Bool) {
        self.appDelegate = delegate
        let cfg = WKWebViewConfiguration()
        let script = WKUserScript(
            source: "window.__FOCAL_DESKTOP__={platform:'mac',shellVersion:\(focalShellVersion)};",
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        )
        cfg.userContentController.addUserScript(script)
        web = WKWebView(frame: .zero, configuration: cfg)
        super.init()
        web.configuration.userContentController.add(self, name: "focalShell")

        web.navigationDelegate = self
        web.uiDelegate = self
        web.frame = window.contentView!.bounds
        web.autoresizingMask = [.width, .height]
        window.contentView!.addSubview(web)

        spinner.style = .spinning
        spinner.isDisplayedWhenStopped = false
        spinner.translatesAutoresizingMaskIntoConstraints = false
        window.contentView!.addSubview(spinner)
        NSLayoutConstraint.activate([
            spinner.centerXAnchor.constraint(equalTo: web.centerXAnchor),
            spinner.centerYAnchor.constraint(equalTo: web.centerYAnchor),
        ])
        spinner.startAnimation(nil)

        window.title = "Focal"
        window.minSize = NSSize(width: 480, height: 420)
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.center()
        if first { window.setFrameAutosaveName("FocalMainWindow") }
    }

    func load(url: URL) {
        spinner.startAnimation(nil)
        web.load(URLRequest(url: url))
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "focalShell", let action = message.body as? String, action == "update" {
            appDelegate.selfUpdateShell()
        }
    }

    func windowWillClose(_ notification: Notification) {
        appDelegate.windowClosed(self)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        spinner.stopAnimation(nil)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        spinner.stopAnimation(nil)
        appDelegate.showConnectionSettings(errorText: error.localizedDescription)
    }

    // Native Finder file picker for CSV Import (<input type="file">)
    func webView(_ webView: WKWebView,
                 runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    // Hand off .csv and .ics downloads to macOS default download/save flow via workspace browser or save panel
    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = navigationAction.request.url,
           url.path.hasSuffix(".csv") || url.path.hasSuffix(".ics") {
            downloadFile(from: url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    private func downloadFile(from url: URL) {
        let fallbackName = url.path.hasSuffix(".ics") ? "focal_calendar.ics" : "focal_rnaseq_export.csv"
        web.configuration.websiteDataStore.httpCookieStore.getAllCookies { cookies in
            let sessionCfg = URLSessionConfiguration.ephemeral
            let jar = HTTPCookieStorage()
            cookies.forEach { jar.setCookie($0) }
            sessionCfg.httpCookieStorage = jar
            URLSession(configuration: sessionCfg).dataTask(with: url) { data, _, _ in
                guard let data = data else { return }
                DispatchQueue.main.async {
                    let save = NSSavePanel()
                    save.nameFieldStringValue = fallbackName
                    save.beginSheetModal(for: self.window) { res in
                        if res == .OK, let dest = save.url {
                            try? data.write(to: dest)
                        }
                    }
                }
            }.resume()
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
