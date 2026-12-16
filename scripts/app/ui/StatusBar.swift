// The menu bar icon and menu. The icon animates here (bars with your voice while listening, a ripple while
// thinking, a peach dot when she needs your OK); the menu's items come from the brain (rumps menu in
// samantha/menubar.py, sent as a tree by samantha/swift_ui.py) and clicks go back by their path.
import AppKit
import SwiftUI

final class StatusBar: NSObject, NSMenuDelegate {
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    let bridge: Bridge
    var state = "loading"
    var effort = "easy"
    var level: Double = 0
    var phase: Double = 0
    var timer: Timer?
    var lastKey = ""
    let mic = MicModel()
    var openMenus = 0

    init(bridge: Bridge) {
        self.bridge = bridge
        super.init()
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        draw()
    }

    // -- icon ----------------------------------------------------------------------------------------------
    func setState(_ s: String, effort e: String) {
        state = s
        effort = e
        let moving = ["listening", "thinking", "speaking"].contains(s)
        if moving && timer == nil {
            let t = Timer(timeInterval: 0.12, repeats: true) { [weak self] _ in self?.draw() }
            RunLoop.main.add(t, forMode: .common)
            timer = t
        } else if !moving {
            timer?.invalidate()
            timer = nil
        }
        draw()
    }

    func draw() {
        guard let button = item.button else { return }
        var key: String
        var img: () -> NSImage
        switch state {
        case "listening":
            phase += 0.5
            let lvl = min(1.0, pow(level * 9, 0.6))
            key = "l\(Int(lvl * 10))\(Int(phase * 10))"
            let p = phase
            img = { Brand.menubarImage(level: max(0.08, lvl), phase: p) }
        case "thinking", "speaking":
            let e = state == "thinking" ? effort : "easy"
            phase += ["easy": 0.25, "normal": 0.4, "hard": 0.6][e] ?? 0.25
            let lv = state == "thinking" ? (["easy": 0.35, "normal": 0.5, "hard": 0.7][e] ?? 0.35) : 0.6
            key = "t\(Int(phase * 10))\(e)"
            let p = phase
            img = { Brand.menubarImage(level: lv, phase: p) }
        case "waiting":
            key = "w"
            img = { Brand.menubarImage(dot: "waiting") }
        default:
            key = state
            img = { Brand.menubarImage() }
        }
        if key == lastKey { return }
        lastKey = key
        button.image = img()
        button.alphaValue = ["paused", "loading"].contains(state) ? 0.45 : 1
    }

    // -- menu ----------------------------------------------------------------------------------------------
    func setMenu(_ items: [Msg]) {
        guard let menu = item.menu else { return }
        fill(menu, items, path: [])
    }

    private func fill(_ menu: NSMenu, _ items: [Msg], path: [String]) {
        menu.removeAllItems()
        for node in items {
            if node.bool("sep") { menu.addItem(.separator()); continue }
            let title = node.str("title")
            let mi = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            let p = path + [title]
            if node.str("view") == "mic" {
                let v = NSHostingView(rootView: MicView(model: mic, bridge: bridge))
                v.frame = NSRect(x: 0, y: 0, width: 300, height: 116)
                mi.view = v
            } else if node.bool("action") {
                mi.target = self
                mi.action = #selector(clicked(_:))
                mi.representedObject = p
            }
            mi.state = node.bool("state") ? .on : .off
            let kids = node.list("children")
            if !kids.isEmpty {
                let sub = NSMenu(title: title)
                sub.delegate = self
                fill(sub, kids, path: p)
                mi.submenu = sub
            }
            menu.addItem(mi)
        }
    }

    @objc func clicked(_ sender: NSMenuItem) {
        guard let p = sender.representedObject as? [String] else { return }
        bridge.send(["t": "menu_click", "path": p])
    }

    func menuWillOpen(_ menu: NSMenu) {
        if menu === item.menu { bridge.send(["t": "menu_open", "on": true]) }
    }

    func menuDidClose(_ menu: NSMenu) {
        if menu === item.menu { bridge.send(["t": "menu_open", "on": false]) }
    }
}

// -- "Mic sensitivity": a 5-step slider and a live level meter (samantha/mic_menu.py) ------------------------
final class MicModel: ObservableObject {
    @Published var step: Double = 3
    @Published var auto = false
    @Published var label = ""
    @Published var level: Double = -90
    @Published var floor: Double = -90
    @Published var line: Double = -90
    var shown: Double = -90

    func update(_ m: Msg) {
        step = m.num("step")
        auto = m.bool("auto")
        label = m.str("label")
        floor = m.num("floor")
        line = m.num("line")
        level = m.num("level")
        shown = level > shown ? level : shown - 1.5  // quick up, smooth down
    }
}

private let LO = -75.0, HI = -10.0
private func mx(_ v: Double, _ w: CGFloat) -> CGFloat { CGFloat(max(0, min(1, (v - LO) / (HI - LO)))) * w }

struct MicView: View {
    @ObservedObject var model: MicModel
    let bridge: Bridge
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Mic sensitivity: \(model.label)").font(.system(size: 13))
            Slider(value: Binding(get: { model.step }, set: { v in
                let s = v.rounded()
                if s != model.step || model.auto {
                    model.step = s
                    bridge.send(["t": "mic_step", "v": Int(s)])
                }
            }), in: 1...5, step: 1).disabled(model.auto)
            HStack {
                Text("More sensitive").font(.system(size: 10)).foregroundStyle(.secondary)
                Spacer()
                Text("Close voice only").font(.system(size: 10)).foregroundStyle(.secondary)
            }
            Canvas { ctx, size in
                let w = size.width, h = size.height
                ctx.fill(Path(roundedRect: CGRect(x: 0, y: 0, width: w, height: h), cornerRadius: 3), with: .color(Color(nsColor: .quaternaryLabelColor)))
                let over = model.line > -90 ? model.shown >= model.line : model.shown > model.floor + 6
                ctx.fill(Path(roundedRect: CGRect(x: 0, y: 0, width: mx(model.shown, w), height: h), cornerRadius: 3),
                         with: .color(over ? .green : Color(nsColor: .secondaryLabelColor)))
                ctx.fill(Path(CGRect(x: mx(model.floor, w) - 1, y: 0, width: 2, height: h)), with: .color(Color(nsColor: .tertiaryLabelColor)))
                if model.line > -90 {
                    ctx.fill(Path(CGRect(x: mx(model.line, w) - 1.5, y: -2, width: 3, height: h + 4)), with: .color(.red))
                }
            }.frame(height: 8).padding(.top, 4)
            Text(String(format: "Now %.0f dB · room %.0f dB\n", model.level, model.floor)
                 + (model.line > -90 ? String(format: "Your voice has to pass the red line (%.0f dB)", model.line) : "No level limit at this step"))
                .font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(2)
        }
        .padding(.horizontal, 18).padding(.top, 4)
        .frame(width: 300, height: 116, alignment: .topLeading)
    }
}
