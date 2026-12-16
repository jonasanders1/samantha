// The live window (bottom centre), as orbit/live_panel.py: your words while you speak, then Orbit's status
// and its reply as it says it. Floats over everything on every Space and never takes focus, except while you
// type to its (Cmd+Shift+Space turns the "You" line into a text field).
import AppKit
import SwiftUI

private let W: CGFloat = 520
private let PAD_X: CGFloat = 20
private let PAD_TOP: CGFloat = 18
private let PAD_BOTTOM: CGFloat = 14
private let EDGE: CGFloat = 18
private let TEXT_W = W - 2 * PAD_X
private let LINGER: Double = 90  // a finished answer stays this long (or until you act: a new request, Esc)
private let YOU_SIZE: CGFloat = 15
private let YOU_LINE_H: CGFloat = 20

final class LiveModel: ObservableObject {
    @Published var mode = "hidden"       // hidden | listening | thinking | responding | waiting
    @Published var you = ""
    @Published var stable = 0
    @Published var status = ""
    @Published var effort = "easy"
    @Published var reply: [String] = []
    @Published var started: Double = 0
    @Published var finished: Double = 0
    @Published var typing = false
    @Published var draft = ""
    @Published var now = Date().timeIntervalSince1970
    // bars
    @Published var history = [Double](repeating: 0, count: 12)
    @Published var phase: Double = 0
    var level: Double = 0
}

final class LivePanelWindow: NSPanel {
    var typing = false
    var onEscape: (() -> Void)?
    override var canBecomeKey: Bool { typing }
    override func cancelOperation(_ sender: Any?) { onEscape?() }
}

final class LiveWindow {
    let model = LiveModel()
    let win: LivePanelWindow
    let host: FitHostingView
    let bridge: Bridge
    var visible = false
    var previous: NSRunningApplication?
    let field = TypeTextField()
    var timer: Timer?
    var box = TypeBox()

    init(bridge: Bridge) {
        self.bridge = bridge
        win = LivePanelWindow(contentRect: NSRect(x: 0, y: 0, width: W + 2 * EDGE, height: 200),
                              styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        win.isOpaque = false
        win.backgroundColor = .clear
        win.hasShadow = true
        win.level = NSWindow.Level(rawValue: NSWindow.Level.floating.rawValue + 1)
        win.hidesOnDeactivate = false
        win.isReleasedWhenClosed = false
        win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        win.alphaValue = 0
        field.setUp(size: YOU_SIZE, lineH: YOU_LINE_H, placeholder: "Type to Orbit…")
        field.width = TEXT_W
        host = FitHostingView(rootView: AnyView(EmptyView()))
        host.sizingOptions = [.intrinsicContentSize]
        win.contentView = host
        let view = LiveView(model: model,
                            onClick: { [weak self] in self?.bridge.send(["t": "live_click"]) },
                            onSend: { [weak self] in self?.send() },
                            onCancel: { [weak self] in self?.stopTyping("Esc") },
                            onResize: { [weak self] in self?.layout() }, field: field)
        host.rootView = AnyView(view)
        win.onEscape = { [weak self] in self?.stopTyping("Esc") }
        field.onSend = { [weak self] in self?.send() }
        field.onCancel = { [weak self] in self?.stopTyping("Esc") }
        NotificationCenter.default.addObserver(forName: NSWindow.didResignKeyNotification, object: win,
                                               queue: .main) { [weak self] _ in
            guard let self, self.model.typing else { return }  // keep the box; you can click back into it
            self.bridge.send(["t": "typing_check", "key": false, "lost": true,
                              "front": NSWorkspace.shared.frontmostApplication?.localizedName ?? "?"])
        }
        field.onChange = { [weak self] text in
            self?.model.draft = text
            DispatchQueue.main.async { self?.layout() }
        }
        host.onResize = { [weak self] in if self?.visible == true { self?.layout() } }
    }

    // -- from the brain ------------------------------------------------------------------------------------
    func show(_ m: Msg) {
        let mode = m.str("mode")
        if mode == "hidden" && !win.typing && visible {
            fade(false)  // fade out what is on screen; the next turn's content comes with its own show()
            return
        }
        box.newContent()  // a type box you already sent or closed gives way to this (it held your typed words)
        syncBox()
        model.mode = mode
        model.you = m.str("you")
        model.stable = Int(m.num("stable"))
        model.status = m.str("status")
        model.effort = m.str("effort")
        model.reply = m.strings("reply")
        model.started = m.num("started")
        model.finished = m.num("finished")
        model.now = Date().timeIntervalSince1970
        if mode == "hidden" && !win.typing {
            fade(false)
            return
        }
        layout()
        fade(true)
    }

    func level(_ v: Double) { model.level = v }

    func typeBox(_ on: Bool) {
        if on && !win.typing { startTyping() } else if !on && win.typing { stopTyping("shortcut again") }
    }

    // -- typing to it -------------------------------------------------------------------------------------
    func startTyping() {
        let front = NSWorkspace.shared.frontmostApplication
        previous = front?.processIdentifier != ProcessInfo.processInfo.processIdentifier ? front : nil
        model.draft = ""
        box.start()
        syncBox()
        win.typing = true
        model.history = [Double](repeating: 0, count: 12)
        layout()
        win.alphaValue = 1
        visible = true
        field.stringValue = ""
        win.becomesKeyOnlyIfNeeded = false
        win.orderFrontRegardless()
        win.makeKey()
        focusField()
        bridge.send(["t": "typing", "on": true])
        startTimer()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { [weak self] in  // for the log
            guard let self, self.model.typing else { return }
            self.bridge.send(["t": "typing_check", "key": self.win.isKeyWindow,
                              "field": self.win.firstResponder === self.field.currentEditor(),
                              "front": NSWorkspace.shared.frontmostApplication?.localizedName ?? "?"])
        }
    }

    /// A non-activating panel takes the keyboard with makeKey + makeFirstResponder (activating the app instead
    /// doesn't work from the background). The field joins the window on SwiftUI's next pass, so retry briefly.
    private func focusField(_ tries: Int = 10) {
        if field.window === win, win.makeFirstResponder(field) {
            field.styleEditor()
            return
        }
        if tries > 0 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.01) { [weak self] in
            if self?.model.typing == true { self?.focusField(tries - 1) } } }
    }

    func stopTyping(_ why: String = "") {
        guard win.typing else { return }
        win.typing = false
        win.makeFirstResponder(nil)
        win.resignKey()
        if let p = previous { p.activate() }
        previous = nil
        bridge.send(["t": "typing", "on": false, "why": why])
        let fading = model.mode == "hidden" || model.finished > 0
        box.stop(fading: fading)
        if fading {
            // keep the typing box on screen while it fades, so the older turn doesn't flash up for a moment;
            // the next turn's show() takes it away even if it comes before the fade ends (TypeBox)
            fade(false) { [weak self] in self?.box.fadeEnded(); self?.syncBox() }
        } else {
            syncBox()
            layout()
        }
    }

    /// Draw the type box only while TypeBox says so; a closed one leaves no draft behind.
    private func syncBox() {
        if model.typing != box.shown { model.typing = box.shown }
        if !box.shown && (!model.draft.isEmpty || !field.stringValue.isEmpty) {
            model.draft = ""
            field.stringValue = ""
        }
    }

    private func send() {
        let text = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        stopTyping("sent")
        if !text.isEmpty { bridge.send(["t": "typed", "text": text]) }
    }

    // -- internals -----------------------------------------------------------------------------------------
    private func startTimer() {
        guard timer == nil else { return }
        let t = Timer(timeInterval: 0.12, repeats: true) { [weak self] _ in self?.tick() }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    private func tick() {
        let m = model
        if !visible { timer?.invalidate(); timer = nil; return }
        if m.typing { return }
        let now = Date().timeIntervalSince1970
        if m.finished > 0 && now - m.finished > LINGER && !hovered() { fade(false); return }
        if m.finished > 0 { return }
        m.now = now
        let speed = ["easy": 0.18, "normal": 0.32, "hard": 0.5][m.effort] ?? 0.18
        if m.mode == "listening" {
            m.history = Array(m.history.dropFirst()) + [min(1.0, pow(m.level * 9, 0.6))]
            m.phase += 0.6
        } else if m.mode == "thinking" || m.mode == "waiting" {
            m.phase += speed
        } else {
            m.phase += 0.6
        }
    }

    private func hovered() -> Bool { win.frame.contains(NSEvent.mouseLocation) }

    private func fade(_ show: Bool, done: (() -> Void)? = nil) {
        if show && !visible {
            visible = true
            win.orderFrontRegardless()
            win.animator().alphaValue = 1
            startTimer()
            done?()
        } else if !show && visible {
            visible = false
            NSAnimationContext.runAnimationGroup({ _ in win.animator().alphaValue = 0 },
                                                completionHandler: { done?() })
        } else {
            done?()
        }
    }

    /// Size the window to its content, bottom centre of the screen (like live_panel._layout).
    func layout() {
        let h = host.fittingSize.height
        guard let vf = NSScreen.main?.visibleFrame else { return }
        win.setFrame(NSRect(x: vf.origin.x + (vf.width - (W + 2 * EDGE)) / 2, y: vf.origin.y + 40,
                            width: W + 2 * EDGE, height: h), display: true)
        host.frame = NSRect(x: 0, y: 0, width: W + 2 * EDGE, height: h)
        host.layoutSubtreeIfNeeded()
        win.displayIfNeeded()
    }
}

// -- the view ----------------------------------------------------------------------------------------------
private func clock(_ s: Double) -> String {
    let s = Int(max(0, s))
    return "\(s / 60):" + String(format: "%02d", s % 60)
}

private func tail(_ text: String, _ limit: Int = 280) -> String {
    if text.count <= limit { return text }
    let end = String(text.suffix(limit))
    if let sp = end.firstIndex(of: " ") { return "…" + end[end.index(after: sp)...] }
    return "…" + end
}

struct LiveView: View {
    @ObservedObject var model: LiveModel
    let onClick: () -> Void
    let onSend: () -> Void
    let onCancel: () -> Void
    let onResize: () -> Void
    let field: TypeTextField

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if model.typing {
                Caps(text: "YOU", tint: "hint").frame(height: 14).padding(.bottom, 6)
                TypeFieldView(field: field)
                    .frame(width: TEXT_W, height: field.intrinsicContentSize.height, alignment: .topLeading)
                    .padding(.bottom, 10)
            } else if !model.you.isEmpty || model.mode == "listening" {
                Caps(text: "YOU", tint: "hint").frame(height: 14).padding(.bottom, 6)
                youText.font(Brand.font(YOU_SIZE)).lineSpacing(2)
                    .frame(width: TEXT_W, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 10)
            }
            if ["thinking", "responding", "waiting"].contains(model.mode) && !(model.typing && model.finished > 0) {
                Caps(text: "ORBIT", tint: "accent").frame(height: 14).padding(.bottom, 6)
                herText.font(Brand.font(17)).frame(width: TEXT_W, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true).padding(.bottom, 10)
            }
            statusRow.padding(.top, 4)
        }
        .padding(.top, PAD_TOP).padding(.bottom, PAD_BOTTOM).padding(.horizontal, PAD_X)
        .background(
            RoundedRectangle(cornerRadius: 20).fill(Brand.c("card"))
                .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(Brand.c("border"), lineWidth: 1))
        )
        .contentShape(Rectangle())
        .onTapGesture { if !model.typing { onClick() } }
        .padding(EDGE)
        .frame(width: W + 2 * EDGE)
    }

    /// Settled words white, the newest grey, an orange caret while listening; long text keeps its end.
    private var youText: Text {
        var words = model.you.split(separator: " ").map(String.init)
        var settled = Array(words.prefix(model.stable))
        var fresh = Array(words.dropFirst(min(model.stable, words.count)))
        let limit = model.mode == "listening" ? 280 : 220
        var cut = false
        while (settled + fresh).joined(separator: " ").count > limit && !(settled.isEmpty && fresh.isEmpty) {
            if !settled.isEmpty { settled.removeFirst() } else { fresh.removeFirst() }
            cut = true
        }
        words = settled + fresh
        let pre = cut ? "… " : ""
        if model.mode != "listening" {
            return Text(pre + words.joined(separator: " ")).foregroundColor(Brand.c("secondary2"))
        }
        var t = Text(pre + settled.joined(separator: " ")).foregroundColor(Brand.c("text"))
        if !fresh.isEmpty {
            t = t + Text((settled.isEmpty ? "" : " ") + fresh.joined(separator: " ")).foregroundColor(Brand.c("fresh"))
        }
        return t + Text(words.isEmpty ? "▏" : " ▏").foregroundColor(Brand.c("accent"))
    }

    private var herText: Text {
        switch model.mode {
        case "responding": return Text(tail(model.reply.joined(separator: " "))).foregroundColor(Brand.c("text"))
        case "waiting": return Text(model.status).foregroundColor(Brand.c("text"))
        default: return Text(model.status.isEmpty ? "Thinking…" : model.status).foregroundColor(Brand.c("fresh"))
        }
    }

    private var statusRow: some View {
        let (dot, label, hint): (String, String, String) = {
            if model.typing { return ("accent", "Typing", "Return to send · Esc to cancel") }
            switch model.mode {
            case "listening": return ("accent", "Listening · \(clock(model.now - model.started))", "Right ⌘ to send")
            case "thinking":
                return ("idle", ["easy": "Thinking", "normal": "Working", "hard": "Working hard"][model.effort] ?? "Thinking",
                        "Right ⌘ to cancel")
            case "waiting": return ("waiting", "Needs your OK", "Yes / No on the card, or tap and say it")
            case "responding":
                return ("done", model.finished > 0 ? "Done" : "Speaking",
                        model.finished > 0 ? "Click for the full answer" : "Right ⌘ to interrupt")
            default: return ("accent", "", "")
            }
        }()
        return HStack(spacing: 0) {
            LogoRings().frame(width: 26, height: 26)
            LiveBars(model: model).frame(width: 12 * 7, height: 26).padding(.leading, 12)
            Circle().fill(Brand.c(dot)).frame(width: 7, height: 7).padding(.leading, 14)
            Text(label).font(Brand.font(12)).foregroundStyle(Brand.c("secondary")).lineLimit(1).padding(.leading, 6)
            Spacer(minLength: 8)
            Text(hint).font(Brand.font(12)).foregroundStyle(Brand.c("hint")).lineLimit(1)
        }
        .frame(height: 26)
    }
}

/// 12 small bars: follow the mic while listening, a slow grey ripple while thinking, lively orange while speaking.
struct LiveBars: View {
    @ObservedObject var model: LiveModel
    var body: some View {
        Canvas { ctx, size in
            let h = size.height
            let mode: String = model.typing ? "still" : (model.finished > 0 ? "done" :
                (["listening": "listening", "thinking": "thinking", "waiting": "thinking"][model.mode] ?? "speaking"))
            for i in 0..<12 {
                var k: Double
                var tint = "accent"
                switch mode {
                case "listening", "still":
                    k = 0.18 + 0.82 * (mode == "still" ? 0 : model.history[i])
                case "thinking":
                    let amp = ["easy": 0.2, "normal": 0.35, "hard": 0.55][model.effort] ?? 0.2
                    k = 0.25 + amp * (1 + sin(model.phase - Double(i) * 0.5)) / 2
                    tint = model.effort == "hard" ? "accent" : "idle"
                default:
                    k = 0.3 + 0.6 * (0.5 + 0.5 * sin(model.phase * 0.9 + Double(i) * 1.7)) * (0.6 + 0.4 * sin(Double(i)))
                }
                let bh = max(4.0, h * min(1.0, abs(CGFloat(k))))
                ctx.fill(Path(roundedRect: CGRect(x: CGFloat(i) * 7, y: (h - bh) / 2, width: 4, height: bh), cornerRadius: 2),
                         with: .color(Brand.c(tint)))
            }
        }
    }
}
