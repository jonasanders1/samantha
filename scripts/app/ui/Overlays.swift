// The things Samantha draws over other apps: Guide mode's shapes (guide_overlay.py), the companion mark
// (companion.py), the watch-mode ring and hand mode's grip (marker.py), and the yes/no pill at a control (pill.py).
// Where things go is still worked out in Python (tested there); this draws them and runs the animations.
// Positions arrive in Accessibility points: origin top-left of the main screen, y down.
import AppKit

// -- shared ---------------------------------------------------------------------------------------------------
enum Screens {
    static var primaryH: CGFloat { NSScreen.screens.first?.frame.height ?? 900 }
    /// All screens together, in Accessibility points (x, y, w, h).
    static var union: CGRect {
        var r = CGRect.null
        for s in NSScreen.screens {
            r = r.union(CGRect(x: s.frame.minX, y: primaryH - s.frame.maxY, width: s.frame.width, height: s.frame.height))
        }
        return r.isNull ? CGRect(x: 0, y: 0, width: 1440, height: 900) : r
    }
    /// An Accessibility rect -> Cocoa (bottom-left origin) rect.
    static func cocoa(_ r: CGRect) -> NSRect { NSRect(x: r.minX, y: primaryH - r.maxY, width: r.width, height: r.height) }
}

func overlayPanel(level: NSWindow.Level = .screenSaver, clickThrough: Bool = true) -> NSPanel {
    let w = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 100, height: 100), styleMask: [.borderless, .nonactivatingPanel],
                    backing: .buffered, defer: false)
    w.isOpaque = false
    w.backgroundColor = .clear
    w.hasShadow = false
    w.ignoresMouseEvents = clickThrough
    w.level = level
    w.hidesOnDeactivate = false
    w.isReleasedWhenClosed = false
    w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
    return w
}

/// A flipped view covering all screens; subclasses draw in Accessibility points.
class ScreenView: NSView {
    var origin = CGPoint.zero
    override var isFlipped: Bool { true }
    func cover(_ win: NSWindow) {
        let u = Screens.union
        origin = u.origin
        win.setFrame(Screens.cocoa(u), display: false)
        frame = NSRect(origin: .zero, size: u.size)
    }
}

func pt(_ v: Any?) -> CGPoint? {
    guard let a = v as? [NSNumber], a.count >= 2 else { return nil }
    return CGPoint(x: a[0].doubleValue, y: a[1].doubleValue)
}

func toRect(_ v: Any?) -> CGRect? {
    guard let a = v as? [NSNumber], a.count >= 4 else { return nil }
    return CGRect(x: a[0].doubleValue, y: a[1].doubleValue, width: a[2].doubleValue, height: a[3].doubleValue)
}

@discardableResult
func drawText(_ s: String, at p: CGPoint, size: CGFloat, weight: String, color: String, center: Bool = false,
              width: CGFloat? = nil) -> CGFloat {
    let attrs: [NSAttributedString.Key: Any] = [.font: Brand.nsFont(size, weight), .foregroundColor: Brand.ns(color)]
    let t = s as NSString
    if let width {
        let r = t.boundingRect(with: NSSize(width: width, height: 2000), options: .usesLineFragmentOrigin, attributes: attrs)
        t.draw(with: NSRect(x: p.x, y: p.y, width: width, height: r.height), options: .usesLineFragmentOrigin, attributes: attrs)
        return r.height
    }
    let sz = t.size(withAttributes: attrs)
    t.draw(at: center ? CGPoint(x: p.x - sz.width / 2, y: p.y - sz.height / 2) : p, withAttributes: attrs)
    return sz.height
}

// -- Guide mode ------------------------------------------------------------------------------------------------
final class GuideView: ScreenView {
    var items: [(Msg, Date)] = []

    override func draw(_ dirty: NSRect) {
        for (p, _) in items { drawOne(p) }
        for (p, _) in items { if let l = p["label"] as? Msg { drawLabel(l) } }  // labels on top
    }

    private func c(_ p: Msg, _ a: CGFloat = 1) -> NSColor { Brand.ns(p.str("color"), a) }

    private func drawOne(_ p: Msg) {
        let o = origin
        switch p.str("kind") {
        case "box":
            guard let r = toRect(p["rect"]) else { return }
            let path = NSBezierPath(roundedRect: r.offsetBy(dx: -o.x, dy: -o.y), xRadius: 8, yRadius: 8)
            c(p, 0.14).setFill(); path.fill()
            path.lineWidth = 3; c(p, 0.95).setStroke(); path.stroke()
        case "circle":
            guard let ctr = pt(p["center"]) else { return }
            let r = p.num("radius")
            let path = NSBezierPath(ovalIn: NSRect(x: ctr.x - r - o.x, y: ctr.y - r - o.y, width: 2 * r, height: 2 * r))
            c(p, 0.12).setFill(); path.fill()
            path.lineWidth = 3.5; c(p, 0.95).setStroke(); path.stroke()
        case "arrow":
            guard let s = pt(p["start"]), let t = pt(p["tip"]) else { return }
            let a = CGPoint(x: s.x - o.x, y: s.y - o.y), b = CGPoint(x: t.x - o.x, y: t.y - o.y)
            let m = CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
            let dx = b.x - a.x, dy = b.y - a.y
            let d = max(1, hypot(dx, dy))
            let ctrl = CGPoint(x: m.x - dy / d * d * 0.15, y: m.y + dx / d * d * 0.15)
            let path = NSBezierPath()
            path.move(to: a)
            path.curve(to: b, controlPoint1: ctrl, controlPoint2: ctrl)
            path.lineWidth = 4; path.lineCapStyle = .round
            c(p, 0.95).setStroke(); path.stroke()
            let ang = atan2(b.y - ctrl.y, b.x - ctrl.x)
            let head = NSBezierPath()
            head.move(to: b)
            for k in [0.45, -0.45] { head.line(to: CGPoint(x: b.x - 16 * cos(ang + k), y: b.y - 16 * sin(ang + k))) }
            head.close()
            c(p).setFill(); head.fill()
        case "step":
            guard let ctr = pt(p["center"]) else { return }
            let r = p.num("radius")
            let path = NSBezierPath(ovalIn: NSRect(x: ctr.x - r - o.x, y: ctr.y - r - o.y, width: 2 * r, height: 2 * r))
            c(p).setFill(); path.fill()
            path.lineWidth = 2; NSColor(white: 1, alpha: 0.9).setStroke(); path.stroke()
            drawText(String(Int(p.num("n"))), at: CGPoint(x: ctr.x - o.x, y: ctr.y - o.y), size: 13, weight: "semibold",
                     color: "on_accent", center: true)
        case "label": drawLabel(p)
        case "card": drawCard(p)
        default: break
        }
    }

    private func drawLabel(_ p: Msg) {
        guard var r = toRect(p["rect"]) else { return }
        let o = origin
        let text = p.str("text")
        let w = (text as NSString).size(withAttributes: [.font: Brand.nsFont(13, "medium")]).width + 36
        if w > r.width { r.origin.x -= w - r.width }  // wider than guide.py guessed: grow to the left
        r.size.width = w
        let rr = r.offsetBy(dx: -o.x, dy: -o.y)
        let path = NSBezierPath(roundedRect: rr, xRadius: r.height / 2, yRadius: r.height / 2)
        Brand.ns("card", 0.96).setFill(); path.fill()
        path.lineWidth = 1.5; c(p, 0.9).setStroke(); path.stroke()
        c(p).setFill()
        NSBezierPath(ovalIn: NSRect(x: rr.minX + 10, y: rr.minY + r.height / 2 - 4, width: 8, height: 8)).fill()
        drawText(text, at: CGPoint(x: rr.minX + 24, y: rr.minY + (r.height - 17) / 2), size: 13, weight: "medium", color: "text")
    }

    private func drawCard(_ p: Msg) {
        guard let r = toRect(p["rect"]) else { return }
        let o = origin
        let text = p.str("text")
        let bodyH = (text as NSString).boundingRect(with: NSSize(width: r.width - 32, height: 2000), options: .usesLineFragmentOrigin,
                                                   attributes: [.font: Brand.nsFont(13)]).height
        let rr = NSRect(x: r.minX - o.x, y: r.minY - o.y, width: r.width, height: 16 + 18 + 6 + bodyH + 16)
        let path = NSBezierPath(roundedRect: rr, xRadius: 14, yRadius: 14)
        Brand.ns("card", 0.97).setFill(); path.fill()
        path.lineWidth = 1; Brand.ns("border").setStroke(); path.stroke()
        c(p).setFill()
        NSBezierPath(ovalIn: NSRect(x: rr.minX + 16, y: rr.minY + 20, width: 8, height: 8)).fill()
        drawText("Samantha", at: CGPoint(x: rr.minX + 30, y: rr.minY + 15), size: 12, weight: "semibold", color: "secondary")
        drawText(text, at: CGPoint(x: rr.minX + 16, y: rr.minY + 40), size: 13, weight: "regular", color: "text2", width: r.width - 32)
    }
}

final class GuideOverlay {
    let win = overlayPanel()
    let view = GuideView()
    var gen = 0

    init() { win.contentView = view }

    func show(_ m: Msg) {
        view.cover(win)
        if m.bool("replace") { view.items.removeAll() }
        let placed = m.list("items")
        view.items += placed.map { ($0, Date()) }
        view.needsDisplay = true
        win.alphaValue = 1
        win.orderFrontRegardless()
        gen += 1
        let g = gen
        if placed.contains(where: { !$0.bool("keep") }) {
            DispatchQueue.main.asyncAfter(deadline: .now() + max(0.5, m.num("fade"))) { [weak self] in self?.fade(g) }
        }
    }

    private func fade(_ g: Int) {
        guard g == gen else { return }  // something newer was drawn: its own timer fades it
        view.items = view.items.filter { $0.0.bool("keep") }
        if view.items.isEmpty { win.orderOut(nil) } else { view.needsDisplay = true }
    }

    func clear() {
        view.items.removeAll()
        gen += 1
        win.orderOut(nil)
    }
}

// -- the companion ---------------------------------------------------------------------------------------------
private let C_SIZE: CGFloat = 26
private let TRAIL = 7
private let TRAIL_STEP = 0.028
private let SHAKE_S = 0.45
private let DONE_S = 1.2
private let ERROR_S = 3.5
private let STYLE: [String: (String, Bool)] = ["listening": ("accent", true), "thinking": ("accent", true), "working": ("accent", false),
                                               "paused": ("waiting", false), "error": ("failed", false), "done": ("done", false),
                                               "idle": ("idle", false)]

private func ease(_ u: Double) -> Double { u < 0.5 ? 4 * u * u * u : 1 - pow(-2 * u + 2, 3) / 2 }

/// companion.Flight: a quadratic curve that arcs up the screen (times are wall clock seconds).
struct Flight {
    var start, control, end: CGPoint
    var duration, t0: Double
    func progress(_ now: Double) -> Double { duration > 0 ? min(max((now - t0) / duration, 0), 1) : 1 }
    func done(_ now: Double) -> Bool { now >= t0 + duration }
    func point(_ e: Double) -> CGPoint {
        let a = (1 - e) * (1 - e), b = 2 * (1 - e) * e, c = e * e
        return CGPoint(x: a * start.x + b * control.x + c * end.x, y: a * start.y + b * control.y + c * end.y)
    }
    func at(_ now: Double) -> CGPoint { point(ease(progress(now))) }
    func trail(_ now: Double) -> [(CGPoint, CGFloat, CGFloat)] {
        if done(now) { return [] }
        var out: [(CGPoint, CGFloat, CGFloat)] = []
        for i in 1...TRAIL {
            let t = now - Double(i) * TRAIL_STEP
            if t <= t0 { break }
            let k = CGFloat(i - 1) / CGFloat(TRAIL - 1)
            out.append((point(ease(progress(t))), 8 - 6 * k, 0.5 * (1 - k)))
        }
        return out
    }
}

final class CompanionView: ScreenView {
    var state = "idle", text = ""
    var pos: CGPoint?
    var flight: Flight?
    var since: Double = 0
    var window_: CGRect?
    var reduceMotion = false

    func visible(_ now: Double) -> Bool {
        if state == "idle" || pos == nil { return false }
        if state == "done" { return now - since < DONE_S }
        if state == "error" { return now - since < ERROR_S }
        return true
    }

    func animating(_ now: Double) -> Bool {
        if !visible(now) { return false }
        let flying = flight.map { !$0.done(now) } ?? false
        return flying || ((STYLE[state]?.1 ?? false) && !reduceMotion) || state == "done" || state == "error"
    }

    override func draw(_ dirty: NSRect) {
        let now = Date().timeIntervalSince1970
        guard visible(now), let pos else { return }
        let flying = flight.map { !$0.done(now) } ?? false
        var p = flying ? flight!.at(now) : pos
        if state == "error" && !reduceMotion {
            let t = now - since
            if t >= 0 && t < SHAKE_S { p.x += 7 * sin(2 * .pi * 4 * t) * (1 - t / SHAKE_S) }
        }
        drawMark(p, phase: now.truncatingRemainder(dividingBy: 10_000), trail: flying ? flight!.trail(now) : [])
    }

    private func drawMark(_ point: CGPoint, phase: Double, trail: [(CGPoint, CGFloat, CGFloat)]) {
        let (color, moving) = STYLE[state] ?? STYLE["working"]!
        let o = origin
        for (tp, d, a) in trail {
            Brand.ns(color, a).setFill()
            NSBezierPath(ovalIn: NSRect(x: tp.x - o.x - d / 2, y: tp.y - o.y - d / 2, width: d, height: d)).fill()
        }
        let x = point.x - o.x, y = point.y - o.y, r = C_SIZE / 2
        if state == "working" {
            Brand.ns(color, 0.18).setFill()
            NSBezierPath(ovalIn: NSRect(x: x - r - 7, y: y - r - 7, width: C_SIZE + 14, height: C_SIZE + 14)).fill()
        }
        if state == "listening" {
            let ring = NSBezierPath(ovalIn: NSRect(x: x - r - 5, y: y - r - 5, width: C_SIZE + 10, height: C_SIZE + 10))
            ring.lineWidth = 1.5; Brand.ns(color, 0.45).setStroke(); ring.stroke()
        } else if state == "thinking" {
            let arc = NSBezierPath()
            let start = (phase * 240).truncatingRemainder(dividingBy: 360)
            arc.appendArc(withCenter: CGPoint(x: x, y: y), radius: r + 5, startAngle: start, endAngle: start + 110)
            arc.lineWidth = 2.5; arc.lineCapStyle = .round
            Brand.ns(color, 0.9).setStroke(); arc.stroke()
        }
        let disc = NSBezierPath(ovalIn: NSRect(x: x - r, y: y - r, width: C_SIZE, height: C_SIZE))
        Brand.ns("bg", 0.96).setFill(); disc.fill()
        disc.lineWidth = 2; Brand.ns(color).setStroke(); disc.stroke()
        let level: Double? = moving ? 0.55 + 0.45 * sin(phase * 2.2) : nil
        let heights = Brand.barHeights(level, phase * 3)
        let s = (C_SIZE - 9) / 44
        Brand.ns(color).setFill()
        for (b, h) in zip(Brand.bars, heights) {
            NSBezierPath(roundedRect: NSRect(x: x + (b.0 - 32) * s, y: y + (h.0 - 32) * s, width: 5 * s, height: h.1 * s),
                         xRadius: 2.5 * s, yRadius: 2.5 * s).fill()
        }
        if !text.isEmpty {
            let attrs: [NSAttributedString.Key: Any] = [.font: Brand.nsFont(12, "medium"), .foregroundColor: Brand.ns("text")]
            let sz = (text as NSString).size(withAttributes: attrs)
            let bw = sz.width + 20
            // right of the mark, else left of it; inside her window and the screen (companion.text_x)
            let screenRight = o.x + bounds.width
            let lo = window_.map { $0.minX }
            let hi = window_.map { min($0.maxX, screenRight) } ?? screenRight
            var bx = point.x + r + 6 + bw <= hi - 4 ? point.x + r + 6 : point.x - r - 6 - bw
            if let lo, bx < lo + 4 { bx = lo + 4 }
            if bx + bw > hi - 4 && (lo == nil || hi - 4 - bw >= lo! + 4) { bx = hi - 4 - bw }
            let box = NSRect(x: bx - o.x, y: y - 11, width: bw, height: 22)
            let pill = NSBezierPath(roundedRect: box, xRadius: 11, yRadius: 11)
            Brand.ns("card", 0.96).setFill(); pill.fill()
            pill.lineWidth = 1; Brand.ns(color, 0.9).setStroke(); pill.stroke()
            (text as NSString).draw(at: CGPoint(x: box.minX + 10, y: y - sz.height / 2), withAttributes: attrs)
        }
    }
}

final class Companion {
    let win = overlayPanel()
    let view = CompanionView()
    var timer: Timer?

    init() { win.contentView = view }

    /// The Python model's state (companion.Model), times already in wall clock seconds.
    func update(_ m: Msg) {
        if m.bool("off") { win.orderOut(nil); return }
        view.state = m.str("state")
        view.text = m.str("text")
        view.pos = pt(m["pos"])
        view.since = m.num("since")
        view.window_ = toRect(m["window"])
        view.reduceMotion = m.bool("reduce_motion")
        if let f = m["flight"] as? Msg, let s = pt(f["start"]), let c = pt(f["control"]), let e = pt(f["end"]) {
            view.flight = Flight(start: s, control: c, end: e, duration: f.num("duration"), t0: f.num("t0"))
        } else {
            view.flight = nil
        }
        if win.frame.size != Screens.union.size { view.cover(win) }
        view.cover(win)
        tick()
    }

    private func tick() {
        let now = Date().timeIntervalSince1970
        if view.visible(now) { win.orderFrontRegardless() }
        view.needsDisplay = true
        if view.animating(now) {
            if timer == nil {
                let t = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.tick() }
                RunLoop.main.add(t, forMode: .common)
                timer = t
            }
        } else {
            timer?.invalidate()
            timer = nil
            if !view.visible(now) { win.orderOut(nil) }
        }
    }
}

// -- watch mode's ring and hand mode's grip ------------------------------------------------------------------------
final class RingView: NSView {
    override func draw(_ dirty: NSRect) {
        let b = bounds
        let orange = { (a: CGFloat) in NSColor(calibratedRed: 1, green: 0.42, blue: 0.21, alpha: a) }
        let ring = NSBezierPath(ovalIn: NSRect(x: 4, y: 4, width: b.width - 8, height: b.height - 8))
        orange(0.22).setFill(); ring.fill()
        ring.lineWidth = 3; orange(0.95).setStroke(); ring.stroke()
        orange(1).setFill()
        NSBezierPath(ovalIn: NSRect(x: b.width / 2 - 3, y: b.height / 2 - 3, width: 6, height: 6)).fill()
    }
}

final class GripView: NSView {
    var handle = "br", active = false
    override func draw(_ dirty: NSRect) {
        let w = bounds.width, h = bounds.height
        let a: CGFloat = active ? 1 : 0.75
        let orange = { (a: CGFloat) in NSColor(calibratedRed: 1, green: 0.42, blue: 0.21, alpha: a) }
        if handle == "move" {
            let box = NSBezierPath(roundedRect: NSRect(x: 2, y: 2, width: w - 4, height: h - 4), xRadius: 6, yRadius: 6)
            orange(active ? 0.28 : 0.16).setFill(); box.fill()
            box.lineWidth = 4; orange(a).setStroke(); box.stroke()
        } else if handle.count == 2 {
            let cx = w / 2, cy = h / 2
            orange(active ? 0.3 : 0.16).setFill()
            NSBezierPath(ovalIn: NSRect(x: 6, y: 6, width: w - 12, height: h - 12)).fill()
            let sx: CGFloat = handle.contains("l") ? 1 : -1, sy: CGFloat = handle.contains("t") ? -1 : 1
            let arm = w / 2 - 8
            let p = NSBezierPath()
            p.move(to: CGPoint(x: cx + sx * arm, y: cy)); p.line(to: CGPoint(x: cx, y: cy)); p.line(to: CGPoint(x: cx, y: cy + sy * arm))
            p.lineWidth = active ? 8 : 6; p.lineCapStyle = .round; p.lineJoinStyle = .round
            orange(a).setStroke(); p.stroke()
        } else {
            orange(active ? 0.9 : 0.6).setFill()
            NSBezierPath(roundedRect: NSRect(x: 3, y: 3, width: w - 6, height: h - 6), xRadius: 4, yRadius: 4).fill()
        }
    }
}

final class Markers {
    let ring = overlayPanel()
    let grip = overlayPanel()
    let gripView = GripView()
    var stamp = 0

    init() {
        ring.contentView = RingView(frame: NSRect(x: 0, y: 0, width: 44, height: 44))
        ring.setContentSize(NSSize(width: 44, height: 44))
        grip.contentView = gripView
    }

    func showRing(_ m: Msg) {
        ring.setFrameOrigin(NSPoint(x: m.num("x") - 22, y: Screens.primaryH - m.num("y") - 22))
        ring.alphaValue = 1
        ring.orderFrontRegardless()
        stamp += 1
        let s = stamp
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.9) { [weak self] in
            if self?.stamp == s { self?.ring.animator().alphaValue = 0 }
        }
    }

    /// frame: Cocoa (bottom-left origin), from marker.grip_frame.
    func showGrip(_ m: Msg) {
        guard let f = toRect(m["frame"]) else { return }
        grip.setFrame(f, display: false)
        gripView.frame = NSRect(origin: .zero, size: f.size)
        gripView.handle = m.str("handle")
        gripView.active = m.bool("active")
        gripView.needsDisplay = true
        grip.alphaValue = 1
        grip.orderFrontRegardless()
    }

    func hideGrip() { grip.orderOut(nil) }
}

// -- the yes/no pill at a control ------------------------------------------------------------------------------
private let P_H: CGFloat = 34, P_TAIL: CGFloat = 6, P_PAD: CGFloat = 10

final class PillView: NSView {
    var text = "", above = true, tailX: CGFloat = 20
    var buttons: [(String, CGRect)] = []
    var textX: CGFloat = 0
    var pressed: String?
    var onAnswer: ((Bool) -> Void)?

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func draw(_ dirty: NSRect) {
        let w = bounds.width
        let base: CGFloat = above ? P_TAIL : 0
        let cap = NSBezierPath(roundedRect: NSRect(x: 0.5, y: base + 0.5, width: w - 1, height: P_H - 1), xRadius: P_H / 2, yRadius: P_H / 2)
        let tail = NSBezierPath()
        let tx = min(max(tailX, P_H / 2), w - P_H / 2)
        if above {
            tail.move(to: CGPoint(x: tx - P_TAIL, y: P_TAIL + 1)); tail.line(to: CGPoint(x: tx, y: 0.5)); tail.line(to: CGPoint(x: tx + P_TAIL, y: P_TAIL + 1))
        } else {
            tail.move(to: CGPoint(x: tx - P_TAIL, y: P_H - 1)); tail.line(to: CGPoint(x: tx, y: P_H + P_TAIL - 0.5)); tail.line(to: CGPoint(x: tx + P_TAIL, y: P_H - 1))
        }
        tail.close()
        Brand.ns("card", 0.97).setFill(); cap.fill(); tail.fill()
        cap.lineWidth = 1; Brand.ns("waiting", 0.9).setStroke(); cap.stroke()
        Brand.ns("waiting").setFill()
        NSBezierPath(ovalIn: NSRect(x: P_PAD, y: base + P_H / 2 - 4, width: 8, height: 8)).fill()
        let attrs: [NSAttributedString.Key: Any] = [.font: Brand.nsFont(13, "medium"), .foregroundColor: Brand.ns("text")]
        let th = (text as NSString).size(withAttributes: attrs).height
        (text as NSString).draw(at: CGPoint(x: textX, y: base + (P_H - th) / 2), withAttributes: attrs)
        for (name, r) in buttons {
            let rr = r.offsetBy(dx: 0, dy: base)
            let p = NSBezierPath(roundedRect: rr, xRadius: r.height / 2, yRadius: r.height / 2)
            let yes = name == "Yes"
            let a: CGFloat = pressed == name ? 0.7 : 1
            (yes ? Brand.ns("accent", a) : Brand.ns("strip", a)).setFill(); p.fill()
            if !yes { Brand.ns("button_border").setStroke(); p.lineWidth = 1; p.stroke() }
            let fa: [NSAttributedString.Key: Any] = [.font: Brand.nsFont(12, yes ? "semibold" : "medium"),
                                                     .foregroundColor: Brand.ns(yes ? "on_accent" : "button_text")]
            let sz = (name as NSString).size(withAttributes: fa)
            (name as NSString).draw(at: CGPoint(x: rr.minX + (rr.width - sz.width) / 2, y: rr.minY + (rr.height - sz.height) / 2), withAttributes: fa)
        }
    }

    private func which(_ e: NSEvent) -> String? {
        let p = convert(e.locationInWindow, from: nil)
        let y = p.y - (above ? P_TAIL : 0)
        return buttons.first { $0.1.insetBy(dx: -3, dy: -4).contains(CGPoint(x: p.x, y: y)) }?.0
    }

    override func mouseDown(with e: NSEvent) { pressed = which(e); needsDisplay = true }
    override func mouseUp(with e: NSEvent) {
        let w = which(e)
        let p = pressed
        pressed = nil
        needsDisplay = true
        if let w, w == p { onAnswer?(w == "Yes") }
    }
}

final class Pill {
    let win = overlayPanel(level: .statusBar, clickThrough: false)
    let view = PillView()
    let bridge: Bridge
    var id = 0

    init(bridge: Bridge) {
        self.bridge = bridge
        win.hasShadow = true
        win.becomesKeyOnlyIfNeeded = true
        win.contentView = view
        view.onAnswer = { [weak self] yes in
            guard let self else { return }
            self.win.orderOut(nil)
            self.bridge.send(["t": "pill_answer", "id": self.id, "yes": yes])
        }
    }

    /// Placed by pill.py: frame (Cocoa), layout (text_x, buttons in capsule coordinates), above, tail_x.
    func show(_ m: Msg) {
        guard let f = toRect(m["frame"]) else { return }
        id = Int(m.num("id"))
        view.text = m.str("text")
        view.above = m.bool("above")
        view.tailX = m.num("tail_x")
        view.textX = m.num("text_x")
        view.buttons = (m["buttons"] as? [[Any]] ?? []).compactMap { b in
            guard b.count == 2, let n = b[0] as? String, let r = toRect(b[1]) else { return nil }
            return (n, r)
        }
        win.setFrame(f, display: false)
        view.frame = NSRect(origin: .zero, size: f.size)
        view.needsDisplay = true
        win.alphaValue = 1
        win.orderFrontRegardless()
    }

    func hide() { win.orderOut(nil) }
}
