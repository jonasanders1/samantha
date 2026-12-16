// The text field you type to Samantha in (Cmd+Shift+Space), as AppKit like live_panel.py's, not a SwiftUI
// TextField: focusing a SwiftUI field marks the app active without the system giving it the keyboard, so the
// keys stayed with the app in front, and SwiftUI submits the field when it loses focus, which closed the box.
// Here the non-activating panel takes the keyboard with makeKey + makeFirstResponder, and only Return sends.
import AppKit
import SwiftUI

final class TypeTextField: NSTextField {
    var onSend: (() -> Void)?
    var onCancel: (() -> Void)?
    var onChange: ((String) -> Void)?
    var width: CGFloat = 480 { didSet { preferredMaxLayoutWidth = width; invalidateIntrinsicContentSize() } }
    var maxLines = 6
    var lineHeight: CGFloat = 20

    static func paragraph(_ lineH: CGFloat) -> NSParagraphStyle {
        let p = NSMutableParagraphStyle()
        p.minimumLineHeight = lineH
        p.maximumLineHeight = lineH
        p.lineBreakMode = .byWordWrapping
        return p
    }

    func setUp(size: CGFloat, lineH: CGFloat, placeholder: String) {
        lineHeight = lineH
        isBordered = false
        isBezeled = false
        drawsBackground = false
        focusRingType = .none
        isEditable = true
        isSelectable = true
        usesSingleLineMode = false
        lineBreakMode = .byWordWrapping
        cell?.wraps = true
        cell?.isScrollable = false
        font = Brand.nsFont(size)
        textColor = Brand.ns("text")
        placeholderAttributedString = NSAttributedString(string: placeholder, attributes: [
            .font: Brand.nsFont(size), .foregroundColor: Brand.ns("hint"), .paragraphStyle: Self.paragraph(lineH)])
        delegate = self
    }

    /// The field editor types with the "You" line's font, colour, line height and an orange caret.
    func styleEditor() {
        guard let ed = currentEditor() as? NSTextView else { return }
        let attrs: [NSAttributedString.Key: Any] = [.font: font as Any, .foregroundColor: Brand.ns("text"),
                                                    .paragraphStyle: Self.paragraph(lineHeight)]
        ed.insertionPointColor = Brand.ns("accent")
        ed.defaultParagraphStyle = Self.paragraph(lineHeight)
        ed.typingAttributes = attrs
        if let ts = ed.textStorage, ts.length > 0 { ts.setAttributes(attrs, range: NSRange(location: 0, length: ts.length)) }
    }

    override var intrinsicContentSize: NSSize {
        let text = stringValue.isEmpty ? " " : stringValue
        let a = NSAttributedString(string: text, attributes: [.font: font as Any, .paragraphStyle: Self.paragraph(lineHeight)])
        let h = a.boundingRect(with: NSSize(width: width - 4, height: 1e5), options: [.usesLineFragmentOrigin]).height
        let lines = min(maxLines, max(1, Int((h / lineHeight).rounded())))
        return NSSize(width: width, height: CGFloat(lines) * lineHeight)
    }
}

extension TypeTextField: NSTextFieldDelegate {
    func controlTextDidChange(_ obj: Notification) {
        invalidateIntrinsicContentSize()
        onChange?(stringValue)
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy sel: Selector) -> Bool {
        switch sel {
        case #selector(NSResponder.insertNewline(_:)): onSend?(); return true
        case #selector(NSResponder.cancelOperation(_:)): onCancel?(); return true
        case #selector(NSResponder.insertNewlineIgnoringFieldEditor(_:)), #selector(NSResponder.insertLineBreak(_:)):
            textView.insertNewlineIgnoringFieldEditor(nil); return true  // Option/Shift+Return: a new line
        default: return false
        }
    }
}

/// Puts the one TypeTextField the LiveWindow owns into the SwiftUI layout.
struct TypeFieldView: NSViewRepresentable {
    let field: TypeTextField
    func makeNSView(context: Context) -> TypeTextField { field }
    func updateNSView(_ nsView: TypeTextField, context: Context) {}
}
