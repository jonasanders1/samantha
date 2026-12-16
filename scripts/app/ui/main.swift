// Orbit.app: starts the brain (`python -m orbit.menubar`) as a child process, as launcher.c did, and draws
// its UI natively. Spawning a child (instead of exec) keeps Orbit.app the "responsible" process, so macOS asks
// for Microphone, Accessibility and Automation in Orbit's name and remembers the answers.
//
// The brain gets one end of a socket pair as ORBIT_UI_FD. Its first message says which UI draws: "swift" (this
// app shows the menu bar icon and windows) or "python" (the old PyObjC UI; this app stays invisible).
import AppKit
import Darwin

let ROOT = OrbitRoot.path  // Root.swift, written by scripts/build_app.sh

final class AppDelegate: NSObject, NSApplicationDelegate {
    var child: pid_t = 0
    var bridge: Bridge!
    var status: StatusBar?
    var live: LiveWindow?
    var cards: CardsWindow?
    var guide: GuideOverlay?
    var companion: Companion?
    var markers: Markers?
    var pill: Pill?
    var signals: [DispatchSourceSignal] = []

    func applicationDidFinishLaunching(_ note: Notification) {
        var fds: [Int32] = [0, 0]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &fds) == 0 else { fatalError("socketpair") }
        let mine = fds[0], theirs = fds[1]
        _ = fcntl(mine, F_SETFD, FD_CLOEXEC)
        bridge = Bridge(fd: mine)
        bridge.handler = { [weak self] m in self?.handle(m) }
        bridge.start()
        if ProcessInfo.processInfo.environment["ORBIT_KEYSEEN"] != nil {  // dev: does the keyboard reach us?
            NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
                self?.bridge.send(["t": "keyseen", "code": Int(e.keyCode)]); return e
            }
        }
        spawn(uiFD: theirs)
        close(theirs)
    }

    private func spawn(uiFD: Int32) {
        let root = ROOT
        let python = root + "/.venv/bin/python"
        let env = ProcessInfo.processInfo.environment
        let logPath = env["ORBIT_LOGFILE"] ?? root + "/logs/orbit.log"  // dev: scripts/ui_demo.py
        guard chdir(root) == 0 else { perror("chdir"); exit(1) }
        setenv("PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", 1)
        setenv("PYTHONUNBUFFERED", "1", 1)
        setenv("ORBIT_UI_FD", "3", 1)
        var fa: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&fa)
        var attr: posix_spawnattr_t?
        posix_spawnattr_init(&attr)
        posix_spawnattr_setflags(&attr, Int16(POSIX_SPAWN_CLOEXEC_DEFAULT))  // only the fds below reach the brain
        let high = fcntl(uiFD, F_DUPFD, 20)  // never 3 itself, so the dup below always happens
        posix_spawn_file_actions_addopen(&fa, STDIN_FILENO, "/dev/null", O_RDONLY, 0)
        let fd = open(logPath, O_WRONLY | O_CREAT | O_APPEND, 0o644)
        if fd >= 0 {
            posix_spawn_file_actions_adddup2(&fa, fd, STDOUT_FILENO)
            posix_spawn_file_actions_adddup2(&fa, fd, STDERR_FILENO)
        }
        posix_spawn_file_actions_adddup2(&fa, high, 3)
        let args = [python, "-m", env["ORBIT_BRAIN"] ?? "orbit.menubar"]
        var argv: [UnsafeMutablePointer<CChar>?] = args.map { strdup($0) } + [nil]
        let err = posix_spawn(&child, python, &fa, &attr, &argv, environ)
        if fd >= 0 { close(fd) }
        close(high)
        if err != 0 { FileHandle.standardError.write("Orbit: cannot start \(python) (error \(err))\n".data(using: .utf8)!); exit(1) }
        // forward quit signals to the brain; when it exits, so does the app
        for sig in [SIGTERM, SIGINT, SIGHUP] {
            signal(sig, SIG_IGN)
            let s = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            s.setEventHandler { [weak self] in if let c = self?.child, c > 0 { kill(c, sig) } }
            s.resume()
            signals.append(s)
        }
        let pid = child
        Thread.detachNewThread {
            var status: Int32 = 0
            while waitpid(pid, &status, 0) < 0 {}
            let code = (status & 0x7f) == 0 ? (status >> 8) & 0xff : 1
            DispatchQueue.main.async { exit(code) }
        }
    }

    // -- messages from the brain ---------------------------------------------------------------------------
    func handle(_ msg: Msg) {
        var m = msg
        m["_start"] = Date().timeIntervalSince1970
        switch m.str("t") {
        case "hello":
            if m.str("ui") == "swift" && status == nil {
                status = StatusBar(bridge: bridge)
                live = LiveWindow(bridge: bridge)
                cards = CardsWindow(bridge: bridge)
                guide = GuideOverlay()
                companion = Companion()
                markers = Markers()
                pill = Pill(bridge: bridge)
            }
        case "state": status?.setState(m.str("state"), effort: m.str("effort"))
        case "level": status?.level = m.num("v"); live?.level(m.num("v"))
        case "menu": status?.setMenu(m.list("items"))
        case "mic": status?.mic.update(m)
        case "live":
            live?.show(m)
            if status?.state == "thinking" && status?.effort != m.str("effort") { status?.setState("thinking", effort: m.str("effort")) }
        case "type_box": live?.typeBox(m.bool("on"))
        case "ask": cards?.ask(m)
        case "ask_hide": cards?.hideQuestion()
        case "info": cards?.info(m)
        case "tasks": cards?.tasks(m)
        case "guide": guide?.show(m)
        case "guide_clear": guide?.clear()
        case "companion": companion?.update(m)
        case "ring": markers?.showRing(m)
        case "grip": markers?.showGrip(m)
        case "grip_hide": markers?.hideGrip()
        case "pill": pill?.show(m)
        case "pill_hide": pill?.hide()
        case "quit": NSApp.terminate(nil)
        case "probe":  // dev: who has the keyboard (scripts/ui_demo.py, typing checks)
            let w = live?.win
            bridge.send(["t": "probe", "key": w?.isKeyWindow ?? false, "active": NSApp.isActive,
                         "responder": w?.firstResponder.map { String(describing: type(of: $0)) } ?? "none",
                         "typing": live?.model.typing ?? false, "draft": live?.model.draft ?? "",
                         "alpha": Double(w?.alphaValue ?? 0), "onscreen": w?.isVisible ?? false])
        case "snapshot":
            let views: [String: NSView?] = ["live": live?.host, "cards": cards?.host, "guide": guide?.view,
                                            "companion": companion?.view, "pill": pill?.view]
            let view: NSView? = views[m.str("which")] ?? nil
            if let v = view { snapshot(v, m.str("path")) }
        default: break
        }
        // timed after SwiftUI has applied the update (it does so at the end of this run loop turn)
        if m["event"] != nil { DispatchQueue.main.async { [bridge] in bridge?.drawn(m) } }
    }

    /// The view as a PNG at 2x on Orbit's background (screenshots without screen-recording permission).
    func snapshot(_ v: NSView, _ path: String) {
        let b = v.bounds
        guard b.width > 0, b.height > 0,
              let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(b.width * 2), pixelsHigh: Int(b.height * 2),
                                         bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                         colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else {
            print("[snapshot] nothing to draw: \(b)"); return
        }
        rep.size = b.size
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        Brand.ns("bg").setFill()
        b.fill()
        NSGraphicsContext.restoreGraphicsState()
        v.cacheDisplay(in: b, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }

    func applicationWillTerminate(_ note: Notification) {
        if child > 0 { kill(child, SIGTERM) }
    }
}

// One-shot location lookups for the brain (Location.swift): answer and exit, no UI and no brain.
switch CommandLine.arguments.dropFirst().first {
case "--locate":
    NSApplication.shared.setActivationPolicy(.accessory)  // an app context for macOS's Allow prompt; no windows
    exit(Locator.run())
case "--location-status": exit(Locator.status())
default: break
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
