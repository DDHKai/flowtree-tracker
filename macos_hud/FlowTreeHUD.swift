import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var statusItem: NSStatusItem!
    private var panel: NSPanel!
    private var webView: WKWebView!
    private var pinButton: NSButton!
    private var isPinned: Bool = true
    private var isCompact: Bool = true
    private var serverProcess: Process?
    private var pollTimer: Timer?

    private let port = 18765
    private var baseURL: URL { URL(string: "http://127.0.0.1:\(port)")! }

    private func resolveProjectDir() -> URL {
        if let env = ProcessInfo.processInfo.environment["FLOWTREE_DIR"], !env.isEmpty {
            return URL(fileURLWithPath: env)
        }
        // 默认假设 FlowTree HUD.app 位于项目根目录或 macos_hud 目录
        let bundleDir = Bundle.main.bundleURL.deletingLastPathComponent()
        if FileManager.default.fileExists(atPath: bundleDir.appendingPathComponent("backend/cli.py").path) {
            return bundleDir
        }
        let parentDir = bundleDir.deletingLastPathComponent()
        if FileManager.default.fileExists(atPath: parentDir.appendingPathComponent("backend/cli.py").path) {
            return parentDir
        }
        return bundleDir
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        setupMainMenu()
        ensureBackendRunning()
        setupStatusItem()
        setupFloatingPanel()
        loadDashboardWithRetry(attemptsLeft: 15)
        startStatusPolling()
        showPanel()
    }

    // MARK: - 注册标准编辑菜单，确保 WKWebView 内 Cmd+A/C/V/X/Z 快捷键全部可用
    private func setupMainMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "退出 FlowTree HUD", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        let redoItem = NSMenuItem(title: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(redoItem)
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }

    func applicationWillTerminate(_ notification: Notification) {
        pollTimer?.invalidate()
        if let proc = serverProcess, proc.isRunning {
            proc.terminate()
        }
    }

    // MARK: - 静默托管本地后台服务（告别终端黑框）
    private func ensureBackendRunning() {
        let projectDir = resolveProjectDir()
        let cliPath = projectDir.appendingPathComponent("backend/cli.py").path
        let regPath = projectDir.appendingPathComponent("registry.json").path
        guard FileManager.default.fileExists(atPath: cliPath) else { return }

        // 先探测 18765 是否已有 v2.0 服务在线
        var alreadyRunning = false
        let sem = DispatchSemaphore(value: 0)
        var req = URLRequest(url: baseURL.appendingPathComponent("api/projects"))
        req.timeoutInterval = 0.6
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                alreadyRunning = true
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 0.8)
        if alreadyRunning { return }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        proc.arguments = [cliPath, "serve", "--registry", regPath, "--port", "\(port)"]
        proc.currentDirectoryURL = projectDir
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            self.serverProcess = proc
        } catch {
            NSLog("FlowTree HUD: failed to launch backend: \(error)")
        }
    }

    // MARK: - 顶部菜单栏常驻图标
    private func setupStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let btn = statusItem.button {
            btn.title = "🌳"
            btn.toolTip = "FlowTree · 点击显示/隐藏悬浮窗，右键打开菜单"
            btn.target = self
            btn.action = #selector(handleStatusClick(_:))
            btn.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
    }

    @objc private func handleStatusClick(_ sender: NSStatusBarButton) {
        guard let event = NSApp.currentEvent else {
            togglePanel()
            return
        }
        if event.type == .rightMouseUp || event.modifierFlags.contains(.control) {
            showContextMenu()
        } else {
            togglePanel()
        }
    }

    private func showContextMenu() {
        let menu = NSMenu()
        menu.addItem(withTitle: panel.isVisible ? "隐藏悬浮窗" : "显示悬浮窗", action: #selector(togglePanel), keyEquivalent: "")
        menu.addItem(NSMenuItem.separator())

        let pinItem = NSMenuItem(title: "📌 始终置顶（Always on Top）", action: #selector(togglePin), keyEquivalent: "")
        pinItem.state = isPinned ? .on : .off
        menu.addItem(pinItem)

        menu.addItem(withTitle: "📱 紧凑挂起模式（右侧小窗）", action: #selector(switchToCompact), keyEquivalent: "")
        menu.addItem(withTitle: "🖥 宽屏脑图模式（大窗居中）", action: #selector(switchToWide), keyEquivalent: "")
        menu.addItem(NSMenuItem.separator())

        menu.addItem(withTitle: "🌐 在默认浏览器打开", action: #selector(openInBrowser), keyEquivalent: "")
        menu.addItem(withTitle: "🔄 刷新看板", action: #selector(reloadWeb), keyEquivalent: "")
        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "退出 FlowTree HUD", action: #selector(quitApp), keyEquivalent: "q")

        statusItem.menu = menu
        statusItem.button?.performClick(nil)
        statusItem.menu = nil
    }

    // MARK: - 置顶悬浮窗构建
    private func setupFloatingPanel() {
        let rect = compactFrame()
        panel = NSPanel(
            contentRect: rect,
            styleMask: [.titled, .closable, .resizable, .miniaturizable, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.title = "FlowTree · 实时进度挂起窗"
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        panel.minSize = NSSize(width: 360, height: 480)

        let root = NSView(frame: NSRect(origin: .zero, size: rect.size))
        root.autoresizingMask = [.width, .height]

        // 顶部原生快捷栏
        let barHeight: CGFloat = 34
        let bar = NSView(frame: NSRect(x: 0, y: rect.height - barHeight, width: rect.width, height: barHeight))
        bar.autoresizingMask = [.width, .minYMargin]
        bar.wantsLayer = true
        bar.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor

        pinButton = makeToolbarButton(title: "📌 已置顶", action: #selector(togglePin), x: 8)
        let compactBtn = makeToolbarButton(title: "📱 紧凑", action: #selector(switchToCompact), x: 96)
        let wideBtn = makeToolbarButton(title: "🖥 宽屏", action: #selector(switchToWide), x: 164)
        let reloadBtn = makeToolbarButton(title: "🔄", action: #selector(reloadWeb), x: 232, width: 32)
        let browserBtn = makeToolbarButton(title: "🌐 浏览器", action: #selector(openInBrowser), x: 270, width: 78)

        [pinButton!, compactBtn, wideBtn, reloadBtn, browserBtn].forEach { bar.addSubview($0) }

        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        webView = WKWebView(frame: NSRect(x: 0, y: 0, width: rect.width, height: rect.height - barHeight), configuration: config)
        webView.autoresizingMask = [.width, .height]

        root.addSubview(webView)
        root.addSubview(bar)
        panel.contentView = root
    }

    private func makeToolbarButton(title: String, action: Selector, x: CGFloat, width: CGFloat = 64) -> NSButton {
        let btn = NSButton(frame: NSRect(x: x, y: 5, width: max(width, title.count > 4 ? 82 : width), height: 24))
        btn.title = title
        btn.bezelStyle = .rounded
        btn.controlSize = .small
        btn.font = NSFont.systemFont(ofSize: 11, weight: .medium)
        btn.target = self
        btn.action = action
        return btn
    }

    private func activeScreenFrame() -> NSRect {
        return (panel?.screen ?? NSScreen.main)?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
    }

    private func compactFrame() -> NSRect {
        let screen = activeScreenFrame()
        let w: CGFloat = min(max(round(screen.width * 0.28), 440), min(520, screen.width - 32))
        let h: CGFloat = min(max(round(screen.height * 0.84), 620), screen.height - 32)
        let x = screen.maxX - w - 16
        let y = screen.maxY - h - 16
        return NSRect(x: x, y: y, width: w, height: h)
    }

    private func wideFrame() -> NSRect {
        let screen = activeScreenFrame()
        let w: CGFloat = min(max(round(screen.width * 0.80), 960), screen.width - 64)
        let h: CGFloat = min(max(round(screen.height * 0.86), 680), screen.height - 48)
        let x = screen.midX - w / 2
        let y = screen.midY - h / 2
        return NSRect(x: x, y: y, width: w, height: h)
    }

    private func loadDashboardWithRetry(attemptsLeft: Int) {
        var req = URLRequest(url: baseURL.appendingPathComponent("api/projects"))
        req.timeoutInterval = 0.8
        URLSession.shared.dataTask(with: req) { [weak self] _, resp, _ in
            guard let self = self else { return }
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                DispatchQueue.main.async {
                    self.webView.load(URLRequest(url: self.baseURL))
                }
            } else if attemptsLeft > 0 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                    self.loadDashboardWithRetry(attemptsLeft: attemptsLeft - 1)
                }
            } else {
                DispatchQueue.main.async {
                    self.webView.load(URLRequest(url: self.baseURL))
                }
            }
        }.resume()
    }

    // MARK: - 菜单栏实时黄灯/红灯角标轮询
    private func startStatusPolling() {
        pollStatusOnce()
        pollTimer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            self?.pollStatusOnce()
        }
    }

    private func pollStatusOnce() {
        var req = URLRequest(url: baseURL.appendingPathComponent("api/projects"))
        req.timeoutInterval = 1.5
        URLSession.shared.dataTask(with: req) { [weak self] data, _, _ in
            guard let self = self, let data = data,
                  let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let projects = json["projects"] as? [[String: Any]] else { return }
            var prog = 0
            var blocked = 0
            var pending = 0
            for p in projects {
                guard (p["sync_enabled"] as? Bool) != false,
                      (p["archived"] as? Bool) != true,
                      let stats = p["stats"] as? [String: Any] else { continue }
                prog += stats["in_progress"] as? Int ?? 0
                blocked += stats["blocked"] as? Int ?? 0
                pending += stats["pending_handoffs"] as? Int ?? 0
            }
            var parts: [String] = ["🌳"]
            if prog > 0 { parts.append("🟡\(prog)") }
            if blocked > 0 { parts.append("🔴\(blocked)") }
            if pending > 0 { parts.append("📩\(pending)") }
            let title = parts.joined(separator: " ")
            DispatchQueue.main.async {
                self.statusItem.button?.title = title
            }
        }.resume()
    }

    // MARK: - 交互动作
    @objc private func togglePanel() {
        if panel.isVisible {
            panel.orderOut(nil)
        } else {
            showPanel()
        }
    }

    private func showPanel() {
        panel.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
        if webView.url == nil || webView.url?.host != "127.0.0.1" {
            loadDashboardWithRetry(attemptsLeft: 15)
        }
    }

    @objc private func togglePin() {
        isPinned.toggle()
        panel.level = isPinned ? .floating : .normal
        panel.isFloatingPanel = isPinned
        pinButton.title = isPinned ? "📌 已置顶" : "📌 未置顶"
    }

    @objc private func switchToCompact() {
        isCompact = true
        panel.setFrame(compactFrame(), display: true, animate: true)
        showPanel()
    }

    @objc private func switchToWide() {
        isCompact = false
        panel.setFrame(wideFrame(), display: true, animate: true)
        showPanel()
    }

    @objc private func reloadWeb() {
        webView.load(URLRequest(url: baseURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5))
        pollStatusOnce()
    }

    @objc private func openInBrowser() {
        NSWorkspace.shared.open(baseURL)
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // 点红叉仅隐藏到菜单栏，随时点 🌳 秒回
        panel.orderOut(nil)
        return false
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
