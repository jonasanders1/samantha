// Samantha's cards (top right), as samantha/panel.py: the confirm card (needs your OK), running tasks, and a
// finished task's result (headline, tiles / grid / sleep stages / text, sources).
import AppKit
import SwiftUI

private let W: CGFloat = 440
private let PAD: CGFloat = 20
private let EDGE: CGFloat = 16
private let COST_NOTE_USD = 10.0

struct Question { var id: Int; var text, details, sentence: String }
struct TaskRow: Identifiable { let id = UUID(); var name, detail: String; var seconds, cost: Double }
struct ResultCard { var title, headline: String; var blocks: [Msg]; var sources: [String]; var expanded = false }

final class CardsModel: ObservableObject {
    @Published var question: Question?
    @Published var expanded = false
    @Published var tasks: [TaskRow] = []
    @Published var result: ResultCard?
    @Published var bodyHeight: CGFloat = 0
    @Published var detailsHeight: CGFloat = 0
    var empty: Bool { question == nil && tasks.isEmpty && result == nil }
}

final class CardsPanelWindow: NSPanel {
    var onKey: ((Bool) -> Void)?
    override var canBecomeKey: Bool { true }
    override func keyDown(with e: NSEvent) {
        if e.keyCode == 36 || e.keyCode == 76 { onKey?(true) } else if e.keyCode == 53 { onKey?(false) } else { super.keyDown(with: e) }
    }
}

final class CardsWindow {
    let model = CardsModel()
    let win: CardsPanelWindow
    let host: FitHostingView
    let bridge: Bridge

    init(bridge: Bridge) {
        self.bridge = bridge
        win = CardsPanelWindow(contentRect: NSRect(x: 0, y: 0, width: W + 2 * EDGE, height: 200),
                               styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        win.isOpaque = false
        win.backgroundColor = .clear
        win.hasShadow = true
        win.level = .floating
        win.hidesOnDeactivate = false
        win.isReleasedWhenClosed = false
        win.isMovableByWindowBackground = true
        host = FitHostingView(rootView: AnyView(EmptyView()))
        host.sizingOptions = [.intrinsicContentSize]
        win.contentView = host
        host.rootView = AnyView(CardsView(model: model, answer: { [weak self] in self?.answer($0) },
                                          changed: { [weak self] in self?.render() }))
        host.onResize = { [weak self] in if self?.win.isVisible == true { self?.render() } }
        win.onKey = { [weak self] yes in
            guard let self else { return }
            if self.model.question != nil { self.answer(yes) } else if !yes { self.model.result = nil; self.render() }
        }
    }

    func ask(_ m: Msg) {
        model.question = Question(id: Int(m.num("id")), text: m.str("text"), details: m.str("details"), sentence: m.str("sentence"))
        model.expanded = false
        render(focus: true)
    }

    func hideQuestion() { model.question = nil; render() }

    func info(_ m: Msg) {
        model.result = ResultCard(title: m.str("title"), headline: m.str("headline"), blocks: m.list("blocks"),
                                  sources: m.strings("sources"))
        render()
    }

    func tasks(_ m: Msg) {
        model.tasks = m.list("rows").map { TaskRow(name: $0.str("name"), detail: $0.str("detail"), seconds: $0.num("seconds"), cost: $0.num("cost")) }
        render()
    }

    private func answer(_ yes: Bool) {
        guard let q = model.question else { return }
        model.question = nil
        bridge.send(["t": "answer", "id": q.id, "yes": yes])
        render()
    }

    func render(focus: Bool = false) {
        if model.empty { win.orderOut(nil); return }
        let h = host.fittingSize.height
        guard let vf = NSScreen.main?.visibleFrame else { return }
        win.setFrame(NSRect(x: vf.maxX - (W + 2 * EDGE) - 8, y: vf.maxY - h - 8, width: W + 2 * EDGE, height: h), display: true)
        host.frame = NSRect(x: 0, y: 0, width: W + 2 * EDGE, height: h)
        host.layoutSubtreeIfNeeded()
        win.orderFrontRegardless()
        if focus { win.makeKey() }
        win.displayIfNeeded()
    }
}

// -- views --------------------------------------------------------------------------------------------------
struct Card<Content: View>: View {
    var spacing: CGFloat = 14
    var padY: CGFloat = PAD
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: spacing) { content }
            .padding(.horizontal, PAD).padding(.vertical, padY)
            .frame(width: W, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 16).fill(Brand.c("card"))
                .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Brand.c("border"), lineWidth: 1)))
    }
}

struct LogoTile: View {
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 24 * 0.225).fill(Brand.c("bg"))
            LogoBars().padding(24 * 0.08)
        }.frame(width: 24, height: 24)
    }
}

struct Header: View {
    let text: String
    var onClose: (() -> Void)?
    var body: some View {
        HStack(spacing: 10) {
            LogoTile()
            Text(text).font(Brand.font(13, "medium")).foregroundStyle(Brand.c("secondary2")).lineLimit(1)
            if let onClose {
                Spacer()
                Button(action: onClose) {
                    Text("✕").font(Brand.font(12)).foregroundStyle(Brand.c("hint")).frame(width: 22, height: 22)
                }.buttonStyle(.plain)
            }
        }
    }
}

final class Hover: ObservableObject { @Published var on = false }

struct SamButton: View {
    let title: String
    let primary: Bool
    let action: () -> Void
    @StateObject private var h = Hover()
    var body: some View {
        Button(action: action) {
            Text(title).font(Brand.font(15, primary ? "semibold" : "medium"))
                .foregroundStyle(Brand.c(primary ? "on_accent" : "button_text"))
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(RoundedRectangle(cornerRadius: 10)
                    .fill(Color(nsColor: Brand.ns(primary ? "accent" : "card").blended(withFraction: h.on ? 0.12 : 0, of: .white)!))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(primary ? .clear : Brand.c("button_border"), lineWidth: 1)))
                .contentShape(Rectangle())
        }.buttonStyle(.plain).onHover { h.on = $0 }
    }
}

private func mmss(_ s: Double) -> String {
    let s = Int(s)
    return s >= 60 ? "\(s / 60):" + String(format: "%02d", s % 60) : "\(s) s"
}

struct CardsView: View {
    @ObservedObject var model: CardsModel
    let answer: (Bool) -> Void
    let changed: () -> Void

    var body: some View {
        VStack(spacing: 12) {
            if let q = model.question { confirm(q) }
            if !model.tasks.isEmpty { tasksCard }
            if let r = model.result { result(r) }
        }
        .padding(EDGE)
        .frame(width: W + 2 * EDGE)
    }

    private func confirm(_ q: Question) -> some View {
        Card {
            Header(text: "Samantha needs your OK")
            Text(q.text).font(Brand.font(19, "semibold")).foregroundStyle(Brand.c("text")).fixedSize(horizontal: false, vertical: true)
            if !q.sentence.isEmpty {
                Text(q.sentence).font(Brand.font(14)).foregroundStyle(Brand.c("secondary")).fixedSize(horizontal: false, vertical: true)
            }
            if !q.details.isEmpty {
                let long = q.details.contains("\n") || q.details.count > 56
                Group {
                    if model.expanded {
                        Folded(maxH: 260, height: $model.detailsHeight, changed: changed) {
                            Text(q.details).font(Brand.mono(12)).foregroundStyle(Brand.c("code")).textSelection(.enabled)
                                .frame(width: W - 2 * PAD - 24, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                        }
                    } else {
                        Text(q.details.components(separatedBy: "\n").first ?? "").font(Brand.mono(12))
                            .foregroundStyle(Brand.c("code")).lineLimit(1).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .padding(.horizontal, 12).padding(.vertical, 10)
                .background(RoundedRectangle(cornerRadius: 10).fill(Brand.c("code_bg"))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Brand.c("border"), lineWidth: 1)))
                if long {
                    Button { model.expanded.toggle(); DispatchQueue.main.async(execute: changed) } label: {
                        Text(model.expanded ? "Hide" : "Show all").font(Brand.font(12, "medium")).foregroundStyle(Brand.c("accent"))
                    }.buttonStyle(.plain)
                }
            }
            HStack(spacing: 10) {
                SamButton(title: "Yes", primary: true) { answer(true) }
                SamButton(title: "No", primary: false) { answer(false) }
            }
            Text("Return for yes, Esc for no, or tap Right Command and say it.").font(Brand.font(12)).foregroundStyle(Brand.c("hint"))
        }
    }

    private var tasksCard: some View {
        Card(spacing: 12, padY: 18) {
            Header(text: "Tasks")
            ForEach(model.tasks) { r in
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 10) {
                        Circle().fill(Brand.c("accent")).frame(width: 8, height: 8)
                        Text(r.name).font(Brand.font(14, "medium")).foregroundStyle(Brand.c("text")).lineLimit(1).frame(width: min(170, textWidth(r.name, Brand.nsFont(14, "medium")) + 2), alignment: .leading)
                        Text("Working · \(mmss(r.seconds))" + (r.cost >= COST_NOTE_USD ? String(format: " · about $%.2f", r.cost) : ""))
                            .font(Brand.font(12)).foregroundStyle(Brand.c("secondary2")).lineLimit(1)
                    }
                    if !r.detail.isEmpty {
                        Text(r.detail).font(Brand.font(12)).foregroundStyle(Brand.c("hint")).lineLimit(1)
                    }
                    GeometryReader { g in
                        ZStack(alignment: .leading) {
                            RoundedRectangle(cornerRadius: 2).fill(Brand.c("border"))
                            RoundedRectangle(cornerRadius: 2).fill(Brand.c("accent"))
                                .frame(width: max(4, g.size.width * max(0.04, min(0.92, r.seconds / (r.seconds + 90)))))
                        }
                    }.frame(height: 4)
                }
            }
        }
    }

    private func result(_ r: ResultCard) -> some View {
        Card(spacing: 12, padY: 18) {
            Header(text: r.title, onClose: { model.result = nil; DispatchQueue.main.async(execute: changed) })
            Text(r.headline).font(Brand.font(16, "semibold")).foregroundStyle(Brand.c("text")).fixedSize(horizontal: false, vertical: true)
            if !r.blocks.isEmpty {
                let body = VStack(alignment: .leading, spacing: 14) {
                    ForEach(Array(r.blocks.enumerated()), id: \.offset) { _, b in BlockView(block: b, width: W - 2 * PAD) }
                }.frame(width: W - 2 * PAD, alignment: .leading)
                Folded(maxH: r.expanded ? 460 : 230, height: $model.bodyHeight, changed: changed) { body }
                if !r.expanded && model.bodyHeight > 230 {
                    Button { model.result?.expanded = true; DispatchQueue.main.async(execute: changed) } label: {
                        Text("Show all").font(Brand.font(13, "medium")).foregroundStyle(Brand.c("accent"))
                    }.buttonStyle(.plain)
                }
            }
            if !r.sources.isEmpty {
                Text("Sources · " + r.sources.joined(separator: " · ")).font(Brand.font(11.5)).foregroundStyle(Brand.c("hint")).lineLimit(3)
            }
        }
    }
}

// -- card body blocks ----------------------------------------------------------------------------------------
struct BlockView: View {
    let block: Msg
    let width: CGFloat
    var body: some View {
        switch block.str("k") {
        case "tiles": Tiles(items: block.list("items"), width: width)
        case "grid": Grid2(head: block.strings("head"), rows: block["rows"] as? [[String]] ?? [], width: width)
        case "stages": Stages(items: block.list("items"), width: width)
        default: MarkdownLines(lines: block.list("lines"))
        }
    }
}

/// Inline markdown (**bold**, `code`, *italic*, [link](url)) in the card's colours.
func styled(_ text: String, size: CGFloat = 13.5, color: String = "secondary") -> Text {
    var a = (try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
        ?? AttributedString(text)
    a.font = Brand.font(size)
    a.foregroundColor = Brand.c(color)
    for run in a.runs {
        if let intent = run.inlinePresentationIntent {
            if intent.contains(.stronglyEmphasized) {
                a[run.range].font = Brand.font(size, "semibold")
                a[run.range].foregroundColor = Brand.c("text")
            }
            if intent.contains(.code) {
                a[run.range].font = Brand.mono(12)
                a[run.range].foregroundColor = Brand.c("code")
            }
            if intent.contains(.emphasized) { a[run.range].font = Font(NSFontManager.shared.convert(Brand.nsFont(size), toHaveTrait: .italicFontMask)) }
        }
        if run.link != nil { a[run.range].foregroundColor = Brand.c("accent") }
    }
    return Text(a)
}

struct MarkdownLines: View {
    let lines: [Msg]
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            ForEach(Array(lines.enumerated()), id: \.offset) { _, l in
                switch l.str("k") {
                case "li":
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(l.str("mark")).font(Brand.font(13.5)).foregroundStyle(Brand.c("secondary")).frame(minWidth: 12, alignment: .trailing)
                        styled(l.str("text")).fixedSize(horizontal: false, vertical: true)
                    }.padding(.leading, CGFloat(l.num("indent")) * 18)
                case "h":
                    styled(l.str("text"), size: 15, color: "text").fontWeight(.semibold).padding(.top, 6)
                case "cap":
                    Text(l.str("text").uppercased()).font(Brand.font(11.5, "semibold")).kerning(0.7).foregroundStyle(Brand.c("hint")).padding(.top, 6)
                default:
                    styled(l.str("text")).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .environment(\.openURL, OpenURLAction { url in NSWorkspace.shared.open(url); return .handled })
        .textSelection(.enabled)
    }
}

struct Tiles: View {
    let items: [Msg]
    let width: CGFloat
    var body: some View {
        let n = items.count
        var cols = n <= 4 ? n : ([5, 6, 9].contains(n) ? 3 : 4)
        let gap: CGFloat = 8
        func fits(_ c: Int, _ size: CGFloat) -> Bool {
            let tw = (width - gap * CGFloat(c - 1)) / CGFloat(c) - 24
            return items.allSatisfy { i in
                textWidth(i.str("value"), Brand.nsFont(size, "semibold")) <= tw && textWidth(i.str("label"), Brand.nsFont(11.5, "medium")) <= tw
                    && textWidth(i.str("sub"), Brand.nsFont(12)) <= tw
            }
        }
        while cols > 2 && !fits(cols, 18) { cols -= 1 }
        cols = max(1, cols)
        let tw = (width - gap * CGFloat(cols - 1)) / CGFloat(cols)
        let vsize = [22, 20, 18, 16, 14].map { CGFloat($0) }.first { fits(cols, $0) } ?? 13
        let rows = stride(from: 0, to: n, by: cols).map { Array(items[$0..<min(n, $0 + cols)]) }
        return VStack(alignment: .leading, spacing: gap) {
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack(alignment: .top, spacing: gap) {
                    ForEach(Array(row.enumerated()), id: \.offset) { _, i in
                        VStack(alignment: .leading, spacing: 3) {
                            Text(i.str("label")).font(Brand.font(11.5, "medium")).foregroundStyle(Brand.c("hint")).lineLimit(1)
                            Text(i.str("value")).font(Brand.font(vsize, "semibold")).foregroundStyle(Brand.c("text")).lineLimit(1)
                            if !i.str("sub").isEmpty {
                                Text(i.str("sub")).font(Brand.font(12)).foregroundStyle(Brand.c("secondary2")).lineLimit(1)
                            }
                        }
                        .padding(.horizontal, 12).padding(.vertical, 10)
                        .frame(width: tw, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 10).fill(Brand.c("strip")))
                    }
                }
            }
        }
    }
}

func textWidth(_ s: String, _ f: NSFont) -> CGFloat { (s as NSString).size(withAttributes: [.font: f]).width }

/// Columns as wide as their longest cell (never a broken word); sideways scrolling when too wide.
struct Grid2: View {
    let head: [String]
    let rows: [[String]]
    let width: CGFloat
    var body: some View {
        let widths: [CGFloat] = head.indices.map { j in
            let w = ([textWidth(head[j], Brand.nsFont(11.5, "medium"))] + rows.map { r in
                textWidth(j < r.count ? r[j] : "", Brand.nsFont(13, j == 0 ? "medium" : "regular"))
            }).max() ?? 0
            return min(220, w + 2)
        }
        var gap: CGFloat = 16
        var total = widths.reduce(0, +) + gap * CGFloat(max(0, widths.count - 1))
        if total > width {
            gap = max(8, (width - widths.reduce(0, +)) / CGFloat(max(1, widths.count - 1)))
            total = widths.reduce(0, +) + gap * CGFloat(max(0, widths.count - 1))
        }
        let grid = VStack(alignment: .leading, spacing: 6) {
            line(head, widths, gap, header: true)
            Rectangle().fill(Brand.c("border")).frame(width: max(total, 1), height: 1)
            ForEach(Array(rows.enumerated()), id: \.offset) { _, r in
                line(r, widths, gap, header: false)
                Rectangle().fill(Brand.c("border")).frame(width: max(total, 1), height: 1)
            }
        }
        return Group {
            if total <= width { grid } else {
                VStack(alignment: .leading, spacing: 4) {
                    ScrollView(.horizontal) { grid.padding(.bottom, 12) }.frame(width: width)
                    Text("Scroll sideways for more →").font(Brand.font(11)).foregroundStyle(Brand.c("hint"))
                }
            }
        }
    }

    private func line(_ cells: [String], _ widths: [CGFloat], _ gap: CGFloat, header: Bool) -> some View {
        HStack(spacing: gap) {
            ForEach(widths.indices, id: \.self) { j in
                Text(j < cells.count ? cells[j] : "")
                    .font(Brand.font(header ? 11.5 : 13, header || j == 0 ? "medium" : "regular"))
                    .foregroundStyle(Brand.c(header ? "hint" : (j == 0 ? "text" : "secondary")))
                    .lineLimit(1).frame(width: widths[j], alignment: .leading)
            }
        }
    }
}

struct Stages: View {
    let items: [Msg]
    let width: CGFloat
    var body: some View {
        let total = max(1, items.reduce(0) { $0 + max(0, $1.num("minutes")) })
        return VStack(alignment: .leading, spacing: 8) {
            Text("Sleep stages").font(Brand.font(11.5, "medium")).foregroundStyle(Brand.c("hint"))
            HStack(spacing: 0) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, i in
                    Rectangle().fill(Brand.c(i.str("color"))).frame(width: width * max(0, i.num("minutes")) / total)
                }
            }.frame(width: width, height: 12, alignment: .leading).clipShape(RoundedRectangle(cornerRadius: 5))
            HStack(spacing: 14) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, i in
                    HStack(spacing: 5) {
                        Circle().fill(Brand.c(i.str("color"))).frame(width: 8, height: 8)
                        Text(i.str("label")).font(Brand.font(12)).foregroundStyle(Brand.c("hint")).lineLimit(1)
                        Text(i.str("value")).font(Brand.font(12.5, "medium")).foregroundStyle(Brand.c("text2")).lineLimit(1)
                    }
                }
            }
        }
    }
}

private struct HeightKey: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = max(value, nextValue()) }
}

/// Content at its own height, or scrolling in maxH when taller (measured, then the window is resized).
struct Folded<Content: View>: View {
    let maxH: CGFloat
    @Binding var height: CGFloat
    let changed: () -> Void
    @ViewBuilder var content: Content
    var body: some View {
        let measured = content.fixedSize(horizontal: false, vertical: true)
            .background(GeometryReader { g in Color.clear.preference(key: HeightKey.self, value: g.size.height) })
        Group {
            if height > maxH {
                ScrollView { measured }.frame(height: maxH)
            } else {
                measured
            }
        }
        .onPreferenceChange(HeightKey.self) { h in
            if abs(h - height) > 0.5 { height = h; DispatchQueue.main.async(execute: changed) }
        }
    }
}
