// Orbit's look, the same values as orbit/brand.py: colours, fonts and the "Drifting rings" logo.
import AppKit
import SwiftUI

enum Brand {
    static let hex: [String: String] = [
        "bg": "#121216", "card": "#1d1d22", "border": "#2d2c34", "strip": "#26252b",
        "text": "#ffffff", "text2": "#f2f0ec", "secondary": "#c9c5be", "secondary2": "#b9b5ae", "hint": "#a29e97",
        "code_bg": "#15151a", "code": "#ffc9a0", "accent": "#ff7a1a", "on_accent": "#16141f",
        "waiting": "#f0a77e", "done": "#7cc49a", "idle": "#6b6873", "button_border": "#3a3942",
        "button_text": "#e6e3dd", "failed": "#e5847a", "fresh": "#8f8b85",
    ]

    static func ns(_ name: String, _ alpha: CGFloat = 1) -> NSColor {
        var h = (hex[name] ?? name)
        if h.hasPrefix("#") { h.removeFirst() }
        let v = UInt32(h, radix: 16) ?? 0xffffff
        return NSColor(srgbRed: CGFloat((v >> 16) & 0xff) / 255, green: CGFloat((v >> 8) & 0xff) / 255,
                       blue: CGFloat(v & 0xff) / 255, alpha: alpha)
    }

    static func c(_ name: String, _ alpha: Double = 1) -> Color { Color(nsColor: ns(name, CGFloat(alpha))) }

    /// Inter if installed, else the system font (SF Pro), as brand.font().
    static func nsFont(_ size: CGFloat, _ weight: String = "regular") -> NSFont {
        let names = ["regular": "Inter-Regular", "medium": "Inter-Medium", "semibold": "Inter-SemiBold"]
        if let f = NSFont(name: names[weight] ?? "Inter-Regular", size: size) { return f }
        let w: NSFont.Weight = weight == "semibold" ? .semibold : (weight == "medium" ? .medium : .regular)
        return NSFont.systemFont(ofSize: size, weight: w)
    }

    static func font(_ size: CGFloat, _ weight: String = "regular") -> Font { Font(nsFont(size, weight)) }

    static func mono(_ size: CGFloat = 12) -> Font {
        Font(NSFont(name: "JetBrainsMono-Regular", size: size) ?? NSFont.monospacedSystemFont(ofSize: size, weight: .regular))
    }

    // Logo "Drifting rings" in a 64x64 box, y down (brand.RINGS, brand.MOON): (cx, cy, r).
    static let rings: [(CGFloat, CGFloat, CGFloat)] = [(32, 32, 27), (37.66, 37.66, 19), (43.3, 43.3, 11)]
    static let moon: (CGFloat, CGFloat, CGFloat) = (24.2, 24.2, 3.5)

    /// brand.rings: nil level = the logo as drawn; 0...1 = the rings drift with the voice, the moon swings.
    static func ringLayout(_ level: Double?, _ phase: Double) -> ([(CGFloat, CGFloat, CGFloat)], (CGFloat, CGFloat, CGFloat)) {
        guard let level else { return (rings, moon) }
        let k = CGFloat(min(1, max(0, level)))
        let (cx0, cy0, r0) = rings[0]
        var out = [rings[0]]
        for i in 1..<rings.count {
            let (cx, cy, r) = rings[i]
            let far = hypot(cx - cx0, cy - cy0)
            let d = min(1 + 0.6 * k * CGFloat(sin(phase + Double(i) * 1.7)), (r0 - r) / far)
            out.append((cx0 + (cx - cx0) * d, cy0 + (cy - cy0) * d, r))
        }
        let dist = hypot(moon.0 - cx0, moon.1 - cy0)
        let ang = atan2(moon.1 - cy0, moon.0 - cx0) + 0.7 * k * CGFloat(sin(phase * 0.8))
        return (out, (cx0 + dist * cos(ang), cy0 + dist * sin(ang), moon.2))
    }

    /// Stroke the rings and fill the moon in an AppKit (y up) context, the 64 box scaled into `rect`.
    static func drawRings(in rect: NSRect, ink: NSColor, level: Double? = nil, phase: Double = 0, width: CGFloat = 2.5) {
        let s = rect.width / 64
        let (rs, m) = ringLayout(level, phase)
        ink.setStroke(); ink.setFill()
        for (cx, cy, r) in rs {
            let p = NSBezierPath(ovalIn: NSRect(x: rect.minX + (cx - r) * s, y: rect.minY + (64 - cy - r) * s, width: 2 * r * s, height: 2 * r * s))
            p.lineWidth = width * s
            p.stroke()
        }
        NSBezierPath(ovalIn: NSRect(x: rect.minX + (m.0 - m.2) * s, y: rect.minY + (64 - m.1 - m.2) * s, width: 2 * m.2 * s, height: 2 * m.2 * s)).fill()
    }

    // The level meters (companion) still use five bars in a 64x64 box: (x, y, height), 5 wide.
    static let bars: [(CGFloat, CGFloat, CGFloat)] = [(11.5, 24, 16), (20.5, 17, 30), (29.5, 12, 40), (38.5, 19, 26), (47.5, 27, 10)]

    /// (y, height) per bar: nil level = the logo as drawn, 0...1 = moving with the voice (brand.bar_heights).
    static func barHeights(_ level: Double?, _ phase: Double) -> [(CGFloat, CGFloat)] {
        guard let level else { return bars.map { ($0.1, $0.2) } }
        return bars.enumerated().map { i, b in
            let wobble = 0.75 + 0.25 * sin(phase + Double(i) * 1.3)
            let k = 0.3 + 0.7 * min(1.0, level) * wobble
            let nh = max(5.0, b.2 * CGFloat(k))
            return (32 - nh / 2, nh)
        }
    }

    /// The menu bar icon (brand.menubar_image): the rings, drifting with the level, 18x18 template.
    static func menubarImage(level: Double? = nil, phase: Double = 0, dot: String? = nil) -> NSImage {
        let w: CGFloat = 18 + (dot != nil ? 7 : 0)
        let img = NSImage(size: NSSize(width: w, height: 18), flipped: false) { _ in
            drawRings(in: NSRect(x: 0.6, y: 0.6, width: 16.8, height: 16.8), ink: dot != nil ? NSColor.labelColor : NSColor.black,
                      level: level, phase: phase, width: 4.0)
            if let dot {
                ns(dot).setFill()
                NSBezierPath(ovalIn: NSRect(x: 19.5, y: 6, width: 6, height: 6)).fill()
            }
            return true
        }
        img.isTemplate = dot == nil
        return img
    }
}

/// The logo: orange rings and moon (brand.draw_rings), scaled into its frame.
struct LogoRings: View {
    var tint: Color = Brand.c("accent")
    var body: some View {
        Canvas { ctx, size in
            let side = min(size.width, size.height)
            let s = side / 64 * 0.94
            let o = side * 0.03
            for (cx, cy, r) in Brand.rings {
                let rect = CGRect(x: o + (cx - r) * s, y: o + (cy - r) * s, width: 2 * r * s, height: 2 * r * s)
                ctx.stroke(Path(ellipseIn: rect), with: .color(tint), lineWidth: 2.5 * s)
            }
            let m = Brand.moon
            ctx.fill(Path(ellipseIn: CGRect(x: o + (m.0 - m.2) * s, y: o + (m.1 - m.2) * s, width: 2 * m.2 * s, height: 2 * m.2 * s)),
                     with: .color(tint))
        }
    }
}

/// Uppercase spaced label ("YOU", "ORBIT").
struct Caps: View {
    let text: String
    let tint: String
    var body: some View {
        Text(text).font(Brand.font(11, "semibold")).kerning(0.9).foregroundStyle(Brand.c(tint))
    }
}

/// A hosting view that tells its window when SwiftUI changed the content's size (after the update is applied),
/// so the window can follow: one resize per run loop turn at most.
final class FitHostingView: NSHostingView<AnyView> {
    var onResize: (() -> Void)?
    private var pending = false
    override func invalidateIntrinsicContentSize() {
        super.invalidateIntrinsicContentSize()
        guard !pending, onResize != nil else { return }
        pending = true
        DispatchQueue.main.async { [weak self] in
            self?.pending = false
            self?.onResize?()
        }
    }
}
