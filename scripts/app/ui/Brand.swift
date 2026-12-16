// Samantha's look, the same values as samantha/brand.py: colours, fonts and the "voice bars" logo.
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

    // Logo F "voice bars" in a 64x64 box: (x, y, height); every bar is 5 wide with rounded ends.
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

    /// The menu bar icon (brand.menubar_image, "tile" style): bars cut out of a rounded square, 18x18 template.
    static func menubarImage(level: Double? = nil, phase: Double = 0, dot: String? = nil) -> NSImage {
        let hs = barHeights(level, phase).map { $0.1 / 40.0 }
        let w: CGFloat = 18 + (dot != nil ? 7 : 0)
        let img = NSImage(size: NSSize(width: w, height: 18), flipped: false) { _ in
            guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
            (dot != nil ? NSColor.labelColor : NSColor.black).setFill()
            NSBezierPath(roundedRect: NSRect(x: 0.5, y: 0.5, width: 17, height: 17), xRadius: 4.5, yRadius: 4.5).fill()
            ctx.setBlendMode(.clear)
            let (x0, y0, bw0, bh0): (CGFloat, CGFloat, CGFloat, CGFloat) = (3.6, 3.5, 10.8, 11)
            let n = CGFloat(hs.count)
            let bw = bw0 / (n + (n - 1) * 0.55)
            for (i, k) in hs.enumerated() {
                let bh = max(bw, bh0 * k)
                NSBezierPath(roundedRect: NSRect(x: x0 + CGFloat(i) * bw * 1.55, y: y0 + (bh0 - bh) / 2, width: bw, height: bh),
                             xRadius: bw / 2, yRadius: bw / 2).fill()
            }
            ctx.setBlendMode(.normal)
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

/// The logo: orange bars (brand.draw_bars), scaled into its frame.
struct LogoBars: View {
    var tint: Color = Brand.c("accent")
    var body: some View {
        Canvas { ctx, size in
            let s = min(size.width, size.height) / 64
            for b in Brand.bars {
                let r = CGRect(x: b.0 * s, y: b.1 * s, width: 5 * s, height: b.2 * s)
                ctx.fill(Path(roundedRect: r, cornerRadius: 2.5 * s), with: .color(tint))
            }
        }
    }
}

/// Uppercase spaced label ("YOU", "SAMANTHA").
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
