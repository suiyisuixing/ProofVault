import AppKit
import Darwin
import UniformTypeIdentifiers
import WebKit

private let preferredPort: UInt16 = 18765
private let loopbackHost = "127.0.0.1"

private func availableLoopbackPort(_ desired: UInt16) -> UInt16? {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { return nil }
    defer { close(fd) }
    var reuse: Int32 = 1
    guard setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout.size(ofValue: reuse))) == 0 else { return nil }

    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET)
    address.sin_port = desired.bigEndian
    address.sin_addr = in_addr(s_addr: inet_addr(loopbackHost))
    var length = socklen_t(MemoryLayout<sockaddr_in>.size)
    let bound = withUnsafeMutablePointer(to: &address) { pointer in
        pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { socketAddress in
            bind(fd, socketAddress, length) == 0 && listen(fd, 1) == 0 && getsockname(fd, socketAddress, &length) == 0
        }
    }
    return bound ? UInt16(bigEndian: address.sin_port) : nil
}

private func applicationDataDirectory() -> URL {
    let manager = FileManager.default
    if let override = ProcessInfo.processInfo.environment["PROOFVAULT_DATA_DIR"], !override.isEmpty {
        return URL(fileURLWithPath: (override as NSString).expandingTildeInPath, isDirectory: true)
    }
    let home = manager.homeDirectoryForCurrentUser
    let location = home.appendingPathComponent("Library/Application Support/ProofVault", isDirectory: true)
    let legacy = home.appendingPathComponent(".proofvault", isDirectory: true)
    if !manager.fileExists(atPath: location.appendingPathComponent("proofvault.db").path),
       manager.fileExists(atPath: legacy.appendingPathComponent("proofvault.db").path) {
        return legacy
    }
    return location
}

private enum StartupError: LocalizedError {
    case resourcesMissing
    case noPort
    case processExited(Int32)
    case timeout

    var errorDescription: String? {
        switch self {
        case .resourcesMissing: return "安装包内缺少内置引擎或界面资源。"
        case .noPort: return "无法取得本地回环端口。"
        case .processExited(let status): return "内置引擎提前退出（退出码 \(status)）。"
        case .timeout: return "本地引擎或界面在 15 秒内未就绪。"
        }
    }
}

private struct HealthResponse: Decodable {
    let status: String
    let version: String
    let buildId: String?
}

@MainActor
final class ProofVaultDelegate: NSObject, NSApplicationDelegate, NSMenuItemValidation, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private enum WebCommand: String {
        case settings, search, sidebar, refresh
    }

    private let dataDirectory = applicationDataDirectory()
    private let viewPreferenceKeys = ["pv_theme", "pv_layout_v2", "pv_layout_v3", "pv_sidebar_width", "pv_sidebar_right", "pv_module_layout_v1"]
    private var viewPreferencesURL: URL { dataDirectory.appendingPathComponent("ui-preferences.json") }
    private var viewPreferences: [String: String] = [:]
    private var legacyPreferenceURL: URL?
    private var logURL: URL { dataDirectory.appendingPathComponent("engine.log") }
    private var window: NSWindow!
    private let container = NSView()
    private let splash = NSView()
    private let loadingLabel = NSTextField(labelWithString: "正在启动 ProofVault 本地核验引擎…")
    private let spinner = NSProgressIndicator()
    private var webView: WKWebView?
    private let uiTicket = (UUID().uuidString + UUID().uuidString).replacingOccurrences(of: "-", with: "")
    private var engine: Process?
    private var port: UInt16?
    private var launchTask: Task<Void, Never>?
    private var revealTask: Task<Void, Never>?
    private var startDeadline: TimeInterval = 0
    private var revealed = false
    private var startupFailed = false
    private var isTerminating = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenus()
        buildWindow()
        startDeadline = ProcessInfo.processInfo.systemUptime + 15
        launchTask = Task { [weak self] in await self?.launchEngine() }
    }

    private func buildWindow() {
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1380, height: 860),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered, defer: false
        )
        let trial = Bundle.main.object(forInfoDictionaryKey: "ProofVaultReleaseChannel") as? String == "trial"
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.1"
        window.title = "ProofVault \(version)" + (trial ? " 试用版" : "")
        window.minSize = NSSize(width: 980, height: 640)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.collectionBehavior.insert(.fullScreenPrimary)
        window.isReleasedWhenClosed = false
        window.contentView = container

        splash.wantsLayer = true
        splash.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        splash.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(splash)
        fill(splash, in: container)
        spinner.style = .spinning
        spinner.controlSize = .regular
        spinner.startAnimation(nil)
        loadingLabel.font = .systemFont(ofSize: 16, weight: .medium)
        let stack = NSStackView(views: [spinner, loadingLabel])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 15
        stack.translatesAutoresizingMaskIntoConstraints = false
        splash.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: splash.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: splash.centerYAnchor)
        ])
        window.center()
        if ProcessInfo.processInfo.environment["PROOFVAULT_OFFLINE"] != "1" {
            window.setFrameAutosaveName("ProofVaultMain")
        }
        window.makeKeyAndOrderFront(nil)
        if #available(macOS 14.0, *) {
            NSApp.activate()
        } else {
            NSApp.activate(ignoringOtherApps: true)
        }
    }

    private func fill(_ subview: NSView, in parent: NSView) {
        NSLayoutConstraint.activate([
            subview.leadingAnchor.constraint(equalTo: parent.leadingAnchor),
            subview.trailingAnchor.constraint(equalTo: parent.trailingAnchor),
            subview.topAnchor.constraint(equalTo: parent.topAnchor),
            subview.bottomAnchor.constraint(equalTo: parent.bottomAnchor)
        ])
    }

    private func buildMenus() {
        let bar = NSMenu()
        func addCommand(_ command: WebCommand, to menu: NSMenu, title: String, key: String,
                        modifiers: NSEvent.ModifierFlags = .command) {
            let item = menu.addItem(withTitle: title, action: #selector(runCommand(_:)), keyEquivalent: key)
            item.keyEquivalentModifierMask = modifiers
            item.representedObject = command
            item.target = self
        }
        let app = NSMenu(title: "ProofVault")
        let appItem = NSMenuItem()
        appItem.submenu = app
        bar.addItem(appItem)
        app.addItem(withTitle: "关于 ProofVault", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        addCommand(.settings, to: app, title: "设置…", key: ",")
        app.addItem(.separator())
        let services = NSMenu(title: "服务")
        app.addItem(withTitle: "服务", action: nil, keyEquivalent: "").submenu = services
        NSApp.servicesMenu = services
        app.addItem(.separator())
        app.addItem(withTitle: "隐藏 ProofVault", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = app.addItem(withTitle: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.option, .command]
        app.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "退出 ProofVault", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let file = NSMenu(title: "文件")
        bar.addItem(withTitle: "文件", action: nil, keyEquivalent: "").submenu = file
        file.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")

        let edit = NSMenu(title: "编辑")
        let editItem = NSMenuItem(title: "编辑", action: nil, keyEquivalent: "")
        editItem.submenu = edit
        bar.addItem(editItem)
        edit.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = edit.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        for (title, action, shortcut) in [
            ("剪切", "cut:", "x"), ("复制", "copy:", "c"), ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a")
        ] {
            edit.addItem(withTitle: title, action: Selector(action), keyEquivalent: shortcut)
        }
        edit.addItem(.separator())
        addCommand(.search, to: edit, title: "聚焦搜索框", key: "f", modifiers: [.option, .command])

        let view = NSMenu(title: "显示")
        bar.addItem(withTitle: "显示", action: nil, keyEquivalent: "").submenu = view
        addCommand(.sidebar, to: view, title: "显示或隐藏归档侧栏", key: "s", modifiers: [.control, .command])
        addCommand(.refresh, to: view, title: "刷新归档", key: "r")
        view.addItem(withTitle: "重新载入整个界面…", action: #selector(reloadPage), keyEquivalent: "").target = self
        view.addItem(.separator())
        let fullScreen = view.addItem(withTitle: "进入全屏幕", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fullScreen.keyEquivalentModifierMask = [.control, .command]

        let windows = NSMenu(title: "窗口")
        let windowItem = NSMenuItem(title: "窗口", action: nil, keyEquivalent: "")
        windowItem.submenu = windows
        bar.addItem(windowItem)
        windows.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windows.addItem(.separator())
        let showWindow = windows.addItem(withTitle: "显示 ProofVault", action: #selector(showMainWindow), keyEquivalent: "")
        showWindow.target = self
        NSApp.windowsMenu = windows
        NSApp.mainMenu = bar
    }

    private var readyPage: WKWebView? {
        guard revealed, !isTerminating, engine?.isRunning == true, window.attachedSheet == nil, let webView,
              !webView.isLoading, let url = webView.url, sameOrigin(url) else { return nil }
        return webView
    }

    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        if let command = menuItem.representedObject as? WebCommand {
            return readyPage != nil && (command == .settings || window.isKeyWindow)
        }
        if menuItem.action == #selector(reloadPage) {
            return !isTerminating && window?.isKeyWindow == true && window.attachedSheet == nil && (startupFailed || readyPage != nil)
        }
        return true
    }

    @objc private func runCommand(_ sender: NSMenuItem) {
        guard let command = sender.representedObject as? WebCommand, let page = readyPage else { return }
        if command == .settings { showMainWindow() }
        guard window.isKeyWindow else { return }
        page.evaluateJavaScript("""
            if (!document.querySelector('dialog[open]')) {
                window.dispatchEvent(new CustomEvent('proofvault:command', {detail: '\(command.rawValue)'}));
            }
            """, completionHandler: nil)
    }

    @objc private func reloadPage() {
        guard !isTerminating, window.isKeyWindow, window.attachedSheet == nil else { return }
        if startupFailed {
            confirmReload()
        } else if let page = readyPage {
            page.evaluateJavaScript("!document.querySelector('dialog[open]')") { [weak self] allowed, _ in
                guard let self, allowed as? Bool == true, self.window.isKeyWindow, self.readyPage === page else { return }
                self.confirmReload()
            }
        }
    }

    private func confirmReload() {
        let alert = NSAlert()
        alert.messageText = "重新载入整个界面？"
        alert.informativeText = "未保存的笔记、名单和设置将丢失。已保存的归档不受影响。"
        let reload = alert.addButton(withTitle: "重新载入")
        reload.hasDestructiveAction = true
        reload.keyEquivalent = ""
        alert.addButton(withTitle: "取消").keyEquivalent = "\u{1b}"
        alert.beginSheetModal(for: window) { [weak self] response in
            guard let self, response == .alertFirstButtonReturn, !self.isTerminating else { return }
            self.restartInterface()
        }
    }

    private func restartInterface() {
        startupFailed = false
        revealed = false
        revealTask?.cancel()
        revealTask = nil
        startDeadline = ProcessInfo.processInfo.systemUptime + 15
        loadingLabel.stringValue = "正在重新连接 ProofVault…"
        splash.isHidden = false
        spinner.startAnimation(nil)
        if let webView, let port, engine?.isRunning == true {
            requestEntryPage(webView, port: port)
        } else {
            if let engine, engine.isRunning { engine.terminate() }
            webView?.navigationDelegate = nil
            webView?.uiDelegate = nil
            webView?.removeFromSuperview()
            webView = nil
            port = nil
            launchTask = Task { [weak self] in await self?.launchEngine() }
        }
    }

    private func launchEngine() async {
        do {
            guard let resources = Bundle.main.resourceURL else { throw StartupError.resourcesMissing }
            let web = resources.appendingPathComponent("web", isDirectory: true)
            let executable = resources.appendingPathComponent("engine/proofvault-engine")
            guard FileManager.default.isExecutableFile(atPath: executable.path),
                  FileManager.default.fileExists(atPath: web.appendingPathComponent("index.html").path) else {
                throw StartupError.resourcesMissing
            }
            var chosen = availableLoopbackPort(preferredPort) ?? availableLoopbackPort(0)
            var retried = false
            while let candidate = chosen {
                let launchID = UUID().uuidString
                let child = try startEngine(executable, web: web, port: candidate, launchID: launchID)
                do {
                    try await waitForHealth(port: candidate, launchID: launchID, child: child)
                    try Task.checkCancellation()
                    port = candidate
                    showWebView(port: candidate)
                    return
                } catch StartupError.processExited(let status) {
                    // Reallocate if another process won the interval between probe and bind.
                    guard !retried, availableLoopbackPort(candidate) == nil else {
                        throw StartupError.processExited(status)
                    }
                    retried = true
                    chosen = availableLoopbackPort(0)
                }
            }
            throw StartupError.noPort
        } catch is CancellationError {
            return
        } catch {
            showFailure(error)
        }
    }

    private func startEngine(_ executable: URL, web: URL, port: UInt16, launchID: String) throws -> Process {
        let files = FileManager.default
        try files.createDirectory(at: dataDirectory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        if !files.fileExists(atPath: logURL.path) {
            _ = files.createFile(atPath: logURL.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        let log = try FileHandle(forWritingTo: logURL)
        defer { try? log.close() }
        try log.seekToEnd()
        let process = Process()
        process.executableURL = executable
        process.arguments = ["--port", String(port), "--web-dir", web.path, "--parent-pid", String(getpid()),
                             "--app-bundle", Bundle.main.bundleURL.path]
        var environment = ProcessInfo.processInfo.environment
        environment.removeValue(forKey: "PYTHONPATH")
        environment.removeValue(forKey: "PYTHONHOME")
        environment.removeValue(forKey: "VIRTUAL_ENV")
        environment.removeValue(forKey: "PROOFVAULT_VERSION")
        environment["PROOFVAULT_DATA_DIR"] = dataDirectory.path
        environment["PROOFVAULT_LAUNCH_ID"] = launchID
        environment["PROOFVAULT_UI_TICKET"] = uiTicket
        if environment["PROOFVAULT_CRAWL4AI_PYTHON"] == nil,
           let renderer = Bundle.main.object(forInfoDictionaryKey: "ProofVaultCrawl4AIPython") as? String,
           files.isExecutableFile(atPath: renderer) {
            environment["PROOFVAULT_CRAWL4AI_PYTHON"] = renderer
        }
        process.environment = environment
        process.currentDirectoryURL = dataDirectory
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = log
        process.standardError = log
        process.terminationHandler = { [weak self] child in
            Task { @MainActor in
                guard let self, self.engine === child, self.revealed, !self.isTerminating else { return }
                self.showFailure(StartupError.processExited(child.terminationStatus))
            }
        }
        try process.run()
        engine = process
        return process
    }

    private func waitForHealth(port: UInt16, launchID: String, child: Process) async throws {
        let url = URL(string: "http://\(loopbackHost):\(port)/api/v1/health")!
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.1"
        let buildID = Bundle.main.object(forInfoDictionaryKey: "ProofVaultBuildID") as? String
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 0.5
        config.timeoutIntervalForResource = 1
        config.connectionProxyDictionary = [:]
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        while ProcessInfo.processInfo.systemUptime < startDeadline {
            try Task.checkCancellation()
            guard child.isRunning else { throw StartupError.processExited(child.terminationStatus) }
            if let (data, response) = try? await session.data(from: url),
               let http = response as? HTTPURLResponse, http.statusCode == 200,
               http.value(forHTTPHeaderField: "X-ProofVault-Launch-ID") == launchID,
               let health = try? JSONDecoder().decode(HealthResponse.self, from: data),
               health.status == "ok", health.version == version,
               buildID == nil || health.buildId == buildID, child.isRunning {
                return
            }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        throw StartupError.timeout
    }

    private func showWebView(port: UInt16) {
        let configuration = WKWebViewConfiguration()
        let offline = ProcessInfo.processInfo.environment["PROOFVAULT_OFFLINE"] == "1"
        if offline {
            configuration.websiteDataStore = .nonPersistent()
        }
        let bridge = configuration.userContentController
        bridge.add(self, name: "saveFile")
        bridge.add(self, name: "quitForUpdate")
        bridge.add(self, name: "chooseDirectory")
        bridge.add(self, name: "saveViewPreference")
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(view, positioned: .below, relativeTo: splash)
        fill(view, in: container)
        webView = view
        if let data = try? Data(contentsOf: viewPreferencesURL),
           let stored = try? JSONDecoder().decode([String: String].self, from: data) {
            viewPreferences = stored.filter { viewPreferenceKeys.contains($0.key) }
        }
        if !offline, viewPreferences.isEmpty, port != preferredPort,
           let legacy = URL(string: "http://\(loopbackHost):\(preferredPort)/") {
            // Use WebKit's own origin storage without sending a request to the process occupying the port.
            legacyPreferenceURL = legacy
            view.loadSimulatedRequest(URLRequest(url: legacy), responseHTML: "<!doctype html><title>ProofVault</title>")
        } else {
            loadApplicationPage(view, port: port)
        }
    }

    private var preferenceKeysJS: String {
        "[" + viewPreferenceKeys.map { "'\($0)'" }.joined(separator: ",") + "]"
    }

    private func saveViewPreferences(_ values: [String: String]) {
        let filtered = values.filter { viewPreferenceKeys.contains($0.key) && $0.value.utf8.count <= 8192 }
        let merged = viewPreferences.merging(filtered) { _, new in new }
        guard merged != viewPreferences, let data = try? JSONEncoder().encode(merged) else { return }
        do {
            try data.write(to: viewPreferencesURL, options: .atomic)
            viewPreferences = merged
        } catch {
            NSLog("Unable to save ProofVault interface preferences: %@", error.localizedDescription)
        }
    }

    private func loadApplicationPage(_ view: WKWebView, port: UInt16) {
        legacyPreferenceURL = nil
        let origin = "http://\(loopbackHost):\(port)"
        let saved = (try? JSONEncoder().encode(viewPreferences)).map { String(decoding: $0, as: UTF8.self) } ?? "{}"
        view.configuration.userContentController.addUserScript(WKUserScript(
            source: """
            if (location.origin === "\(origin)") {
                window.__PROOFVAULT_MACOS__ = true;
                window.__PROOFVAULT_API_BASE__ = "\(origin)/api/v1";
                if (!sessionStorage.getItem("pv_view_bootstrapped")) {
                    window.__PROOFVAULT_TICKET__ = "\(uiTicket)";
                    for (const [key, value] of Object.entries(\(saved))) localStorage.setItem(key, value);
                    const legacy = Object.fromEntries(\(preferenceKeysJS).map(k => [k, localStorage.getItem(k)]).filter(([,v]) => v !== null));
                    window.webkit.messageHandlers.saveViewPreference.postMessage(legacy);
                    sessionStorage.setItem("pv_view_bootstrapped", "1");
                }
            }
            """,
            injectionTime: .atDocumentStart, forMainFrameOnly: true
        ))
        requestEntryPage(view, port: port)
    }

    private func requestEntryPage(_ view: WKWebView, port: UInt16) {
        // Prior trial builds used this same URL and may have cached an older entry page.
        let url = URL(string: "http://\(loopbackHost):\(port)/?desktop=1")!
        view.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if legacyPreferenceURL != nil, let port {
            let read = "Object.fromEntries(\(preferenceKeysJS).map(k => [k, localStorage.getItem(k)]).filter(([,v]) => v !== null))"
            webView.evaluateJavaScript(read) { [weak self] result, _ in
                guard let self, !self.isTerminating else { return }
                if let values = result as? [String: String] { self.saveViewPreferences(values) }
                self.loadApplicationPage(webView, port: port)
            }
            return
        }
        guard !revealed, revealTask == nil, !startupFailed else { return }
        revealTask = Task { [weak self] in
            guard let self else { return }
            let ready = "window.__PROOFVAULT_APP_READY__ === true"
            while !Task.isCancelled && ProcessInfo.processInfo.systemUptime < self.startDeadline {
                if let online = try? await webView.evaluateJavaScript(ready) as? Bool, online {
                    self.revealed = true
                    self.splash.isHidden = true
                    self.spinner.stopAnimation(nil)
                    self.window.makeFirstResponder(webView)
                    return
                }
                try? await Task.sleep(nanoseconds: 60_000_000)
            }
            if !Task.isCancelled { self.showFailure(StartupError.timeout) }
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if legacyPreferenceURL != nil, let port, !isTerminating {
            loadApplicationPage(webView, port: port)
            return
        }
        if !revealed && (error as NSError).code != NSURLErrorCancelled && !isTerminating {
            showFailure(error)
        }
    }

    private func sameOrigin(_ url: URL) -> Bool {
        guard let port else { return false }
        return url.scheme == "http" && url.host == loopbackHost && url.port == Int(port)
    }

    private func openExternal(_ url: URL) {
        if let scheme = url.scheme, ["https", "http", "obsidian"].contains(scheme) {
            NSWorkspace.shared.open(url)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else {
            decisionHandler(.cancel)
            return
        }
        if action.targetFrame == nil || sameOrigin(url) || url == legacyPreferenceURL {
            decisionHandler(.allow)
        } else {
            if action.navigationType == .linkActivated { openExternal(url) }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, action.targetFrame == nil {
            if sameOrigin(url) {
                webView.load(action.request)
            } else if action.navigationType == .linkActivated {
                openExternal(url)
            }
        }
        return nil
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let url = message.frameInfo.request.url, sameOrigin(url) else { return }
        if message.name == "saveViewPreference", let values = message.body as? [String: String] {
            saveViewPreferences(values)
            return
        }
        if message.name == "quitForUpdate" {
            Task { [weak self] in await self?.quitForUpdate() }
            return
        }
        if message.name == "chooseDirectory" {
            chooseDirectory(message.body)
            return
        }
        guard message.name == "saveFile",
              let payload = message.body as? [String: Any], let file = payload["filename"] as? String,
              let content = payload["content"] as? String, window.attachedSheet == nil else { return }
        let encoding = payload["encoding"] as? String ?? "utf-8"
        guard let export = ExportFile(filename: file, content: content, encoding: encoding) else { return }
        let panel = NSSavePanel()
        panel.title = "保存 ProofVault 导出"
        panel.nameFieldStringValue = export.filename
        panel.allowedContentTypes = [UTType(filenameExtension: export.fileExtension) ?? .plainText]
        panel.canCreateDirectories = true
        panel.beginSheetModal(for: window) { [weak self] response in
            guard response == .OK, let target = panel.url else { return }
            do {
                try export.write(to: target)
            } catch {
                let alert = NSAlert()
                alert.messageText = "保存导出失败"
                alert.informativeText = error.localizedDescription
                if let window = self?.window { alert.beginSheetModal(for: window) }
            }
        }
    }

    private func chooseDirectory(_ body: Any) {
        guard window.attachedSheet == nil else {
            reportDirectory("")
            return
        }
        let panel = NSOpenPanel()
        panel.title = "选择 Obsidian 知识库文件夹"
        panel.prompt = "选择文件夹"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        if let payload = body as? [String: Any], let path = payload["currentPath"] as? String,
           path.hasPrefix("/"), (try? URL(fileURLWithPath: path).resourceValues(forKeys: [.isDirectoryKey]).isDirectory) == true {
            panel.directoryURL = URL(fileURLWithPath: path, isDirectory: true)
        }
        panel.beginSheetModal(for: window) { [weak self] response in
            self?.reportDirectory(response == .OK ? panel.url?.path ?? "" : "")
        }
    }

    private func reportDirectory(_ path: String) {
        guard let webView, let origin = webView.url, sameOrigin(origin),
              let encoded = try? JSONEncoder().encode(path),
              let argument = String(data: encoded, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.__onProofVaultDirectoryChosen?.(\(argument))", completionHandler: nil)
    }

    private func quitForUpdate() async {
        guard !isTerminating, let port, let engine, engine.isRunning else { return }
        let url = URL(string: "http://\(loopbackHost):\(port)/api/v1/updater/status")!
        let options = URLSessionConfiguration.ephemeral
        options.timeoutIntervalForRequest = 2
        options.timeoutIntervalForResource = 3
        options.connectionProxyDictionary = [:]
        let session = URLSession(configuration: options)
        defer { session.invalidateAndCancel() }
        if let (data, response) = try? await session.data(from: url),
           (response as? HTTPURLResponse)?.statusCode == 200,
           let status = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           status["state"] as? String == "installing", status["installMode"] as? String == "self_replace",
           !isTerminating, engine.isRunning {
            isTerminating = true
            NSApp.terminate(nil)
        }
    }

    private func showFailure(_ error: Error) {
        startupFailed = true
        revealed = false
        spinner.stopAnimation(nil)
        splash.isHidden = false
        loadingLabel.stringValue = "ProofVault 内置引擎未就绪"
        guard window.attachedSheet == nil else { return }
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = "ProofVault 无法连接本地引擎"
        alert.informativeText = "\(error.localizedDescription)\n\n可从“显示”菜单选择“重新载入整个界面…”重试。\n\n日志位置\n\(logURL.path)"
        alert.addButton(withTitle: "确定")
        alert.beginSheetModal(for: window)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showMainWindow() }
        return true
    }

    @objc private func showMainWindow() {
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        isTerminating = true
        launchTask?.cancel()
        revealTask?.cancel()
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "saveFile")
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "quitForUpdate")
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "chooseDirectory")
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "saveViewPreference")
        if let engine, engine.isRunning { engine.terminate() }
    }
}

@main
@MainActor
struct ProofVault {
    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        let delegate = ProofVaultDelegate()
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
