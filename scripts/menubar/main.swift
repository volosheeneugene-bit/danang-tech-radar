// Дананг Радар — иконка в меню-баре macOS.
//
// Показывает жив ли монитор (опросы/ошибки из /api/stats), открывает
// дашборд/аналитику/ленту и управляет launchd-сервисом com.danang.radar.
// Собирается scripts/install_desktop_app.sh одной командой swiftc.
// Код намеренно без зависимостей: только AppKit + Foundation.

import AppKit
import Foundation

let baseURL = "http://127.0.0.1:8090"
// Пути подставляет scripts/install_desktop_app.sh при сборке (sed-замена токенов),
// чтобы исходник был переносимым и не содержал чужих домашних каталогов.
let projectDir = "__DANANG_PROJECT_DIR__"
let serviceLabel = "com.danang.radar"
let servicePlist = "__DANANG_SERVICE_PLIST__"

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    var statusItem: NSStatusItem!
    let menu = NSMenu()
    var statusLines: [NSMenuItem] = []

    func applicationDidFinishLaunching(_: Notification) {
        // Не плодим две иконки, если приложение уже запущено.
        let myBundle = Bundle.main.bundleIdentifier ?? ""
        if !myBundle.isEmpty {
            for app in NSWorkspace.shared.runningApplications
            where app.bundleIdentifier == myBundle
                && app.processIdentifier != ProcessInfo.processInfo.processIdentifier
            {
                NSApp.terminate(nil)
                return
            }
        }

        NSApp.setActivationPolicy(.accessory) // без иконки в Dock

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.image = NSImage(
                systemSymbolName: "antenna.radiowaves.left.and.right",
                accessibilityDescription: "Дананг Радар"
            )
            button.toolTip = "Дананг Радар — монитор объявлений"
        }

        menu.delegate = self
        buildMenu()
        statusItem.menu = menu
        refresh()

        Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in
            self.refresh()
        }
    }

    // MARK: - Меню

    private func addItem(_ title: String, _ key: String, _ action: Selector) {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.target = self
        menu.addItem(item)
    }

    private func buildMenu() {
        menu.removeAllItems()

        let header = NSMenuItem(title: "📡 Дананг Радар", action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)

        statusLines = []
        for _ in 0 ..< 4 {
            let item = NSMenuItem(title: "…", action: nil, keyEquivalent: "")
            item.isEnabled = false
            menu.addItem(item)
            statusLines.append(item)
        }

        menu.addItem(NSMenuItem.separator())

        addItem("Открыть дашборд", "o", #selector(openDashboard))
        addItem("Открыть аналитику", "a", #selector(openAnalytics))
        addItem("Открыть проданное", "p", #selector(openSold))
        addItem("Открыть ленту уведомлений", "f", #selector(openFeed))

        menu.addItem(NSMenuItem.separator())

        addItem("Перезапустить монитор", "r", #selector(restartService))
        addItem("Остановить монитор", "s", #selector(stopService))
        addItem("Запустить монитор", "l", #selector(startService))
        addItem("Статус в терминале", "t", #selector(openTerminalStatus))

        menu.addItem(NSMenuItem.separator())

        // Выход только из этого меню; сам монитор (launchd) продолжит работу.
        addItem("Выйти из меню", "q", #selector(quit))
    }

    func menuWillOpen(_: NSMenu) {
        refresh()
    }

    // MARK: - Статус

    private func setLines(_ lines: [String]) {
        DispatchQueue.main.async {
            for (index, item) in self.statusLines.enumerated() {
                item.title = index < lines.count ? lines[index] : "—"
            }
        }
    }

    private func refresh() {
        guard let url = URL(string: "\(baseURL)/api/stats") else { return }
        let task = URLSession.shared.dataTask(with: url) { data, _, error in
            guard error == nil, let data,
                  let raw = try? JSONSerialization.jsonObject(with: data),
                  let stats = raw as? [String: Any]
            else {
                self.setLines([
                    "○ Монитор не отвечает",
                    "Остановлен, спит или Mac был выключен",
                    "Нажми «Запустить монитор» ниже",
                    "Или открой дашборд — он поднимет сервис",
                ])
                return
            }

            func num(_ key: String) -> Int {
                (stats[key] as? NSNumber)?.intValue ?? 0
            }
            let polls = num("polls_24h")
            let expected = max(num("expected_24h"), polls)
            let coverage = expected > 0 ? Int(round(100.0 * Double(polls) / Double(expected))) : 0
            let failed = num("polls_failed_24h")

            var lastPoll = "—"
            if let ms = stats["last_poll_at"] as? NSNumber, ms.intValue > 0 {
                let date = Date(timeIntervalSince1970: Double(ms.intValue) / 1000)
                let formatter = DateFormatter()
                formatter.dateFormat = "HH:mm"
                lastPoll = formatter.string(from: date)
            }

            self.setLines([
                "● Работает · опросов \(polls)/\(expected) (\(coverage)%)",
                "Ошибок за 24 ч: \(failed) · последний опрос: \(lastPoll)",
                "Лотов: \(num("total")) · снято: \(num("gone")) · магазинов: \(num("shops"))",
                "Моделей: \(num("models")) · с ценой: \(num("with_price")) · 🔥 выгодных: \(num("deals"))",
            ])
        }
        task.resume()
    }

    // MARK: - Действия

    private func openURL(_ path: String) {
        if let url = URL(string: baseURL + path) {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func openDashboard() { openURL("/") }
    @objc private func openAnalytics() { openURL("/analytics") }
    @objc private func openSold() { openURL("/sold") }
    @objc private func openFeed() { openURL("/feed") }

    private func runLaunchctl(_ arguments: [String]) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = arguments
        try? process.run()
        process.waitUntilExit()
    }

    private var uid: String {
        String(getuid())
    }

    @objc private func restartService() {
        runLaunchctl(["kickstart", "-k", "gui/\(uid)/\(serviceLabel)"])
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.refresh() }
    }

    @objc private func stopService() {
        runLaunchctl(["bootout", "gui/\(uid)/\(serviceLabel)"])
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.refresh() }
    }

    @objc private func startService() {
        runLaunchctl(["bootstrap", "gui/\(uid)", servicePlist])
        runLaunchctl(["kickstart", "-k", "gui/\(uid)/\(serviceLabel)"])
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.refresh() }
    }

    @objc private func openTerminalStatus() {
        let script =
            "tell application \"Terminal\" to do script \"cd '\(projectDir)' && ./scripts/status.sh\""
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        process.arguments = ["-e", script]
        try? process.run()
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }
}

let delegate = AppDelegate()
NSApplication.shared.delegate = delegate
NSApplication.shared.run()
