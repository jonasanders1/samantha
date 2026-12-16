// When the live window draws the type box (no AppKit here, so scripts/app/tests can check it on any machine).
// It is open while you type. Once you send or close it, it stays drawn only while the window fades out (so the
// older turn doesn't flash up for a moment, f6c1052), never into the next turn: that kept your typed words on
// screen in place of Orbit's answer.

struct TypeBox {
    /// Has the keyboard: you are typing.
    private(set) var open = false
    /// The card draws the type box (and hides a finished answer under it).
    private(set) var shown = false

    mutating func start() {
        open = true
        shown = true
    }

    /// Sent or closed. fading: the window fades out now, so keep drawing the box until it has gone.
    mutating func stop(fading: Bool) {
        open = false
        if !fading { shown = false }
    }

    /// The fade-out ended (or was overtaken by a new show()).
    mutating func fadeEnded() {
        if !open { shown = false }
    }

    /// The brain sent something new to show: the closed box gives way to it.
    mutating func newContent() {
        if !open { shown = false }
    }
}
