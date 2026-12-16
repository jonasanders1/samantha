// Checks for the live window's pure logic (scripts/app/ui files without AppKit). Run by tests/test_swift_ui.py:
// swiftc scripts/app/ui/TypeBox.swift scripts/app/tests/main.swift -o /tmp/t && /tmp/t
import Foundation

var failed = 0
func check(_ ok: Bool, _ what: String, line: Int = #line) {
    if !ok { failed += 1; print("FAIL line \(line): \(what)") }
}

// Typed a request with the window hidden or after an answer: the box fades out with the window, and the
// brain's next show() (listening, then thinking) comes before the fade ends. The typed words must not stay
// drawn into that turn, or they come back in place of the answer once it's finished.
do {
    var box = TypeBox()
    box.start()
    check(box.open && box.shown, "open while typing")
    box.stop(fading: true)
    check(!box.open && box.shown, "kept while the window fades out")
    box.newContent()            // the next turn's show() overtakes the fade
    check(!box.shown, "a new turn replaces the closed type box")
    box.fadeEnded()
    check(!box.shown, "still gone after the fade")
}

// The fade ends first, then the next turn comes.
do {
    var box = TypeBox()
    box.start()
    box.stop(fading: true)
    box.fadeEnded()
    check(!box.shown, "gone once faded")
}

// Closed mid-turn (no fade): gone at once.
do {
    var box = TypeBox()
    box.start()
    box.stop(fading: false)
    check(!box.shown, "gone at once mid-turn")
}

// Brain updates while you type don't take the box away.
do {
    var box = TypeBox()
    box.start()
    box.newContent()
    box.fadeEnded()
    check(box.open && box.shown, "kept while typing")
}

// Typing again before an old fade's completion runs: the old fade doesn't close the new box.
do {
    var box = TypeBox()
    box.start()
    box.stop(fading: true)
    box.start()
    box.fadeEnded()
    check(box.shown, "a new box survives the old fade")
}

if failed > 0 { print("\(failed) failed"); exit(1) }
print("ok")
