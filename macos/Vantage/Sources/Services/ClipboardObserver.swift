import AppKit
import Foundation

/// Watches the macOS pasteboard for copied text and hands it to a callback.
///
/// Detection is the pasteboard's own `changeCount`: macOS bumps it on every
/// write, so a tick that finds it unchanged reads no content at all and an
/// unchanged clipboard costs one integer comparison. This is the documented,
/// cheap way to observe the pasteboard — there is deliberately no event tap,
/// no keyboard monitoring, and no polling of the string itself.
///
/// The observer does not authenticate, does not send, and does not store: it
/// knows nothing about the backend. Its whole contract is `onCaptured`, and
/// the caller decides whether the text should go anywhere. Clipboard contents
/// are never logged here.
///
/// Privacy markers are honored before the text is read: password managers tag
/// a write `org.nspasteboard.ConcealedType` (or `TransientType`) to say "do
/// not record this", and a history that ignores the tag is a leak.
///
/// Lifecycle is explicit. Nothing polls until `start()`, and `stop()` cancels
/// the timer. Because history is opt-in, the caller must not start this until
/// the backend has said capture is enabled and not paused.
///
/// `start()`, `stop()` and `syncBaseline()` must be called from the main
/// thread: the timer runs on the main run loop and `onCaptured` fires there.
final class ClipboardObserver {

    /// Markers a writing app sets to say "this is a password", or "this is
    /// scratch data". Community-adopted by password managers and clipboard
    /// tools; checked before any content is read.
    static let concealedType = NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType")
    static let transientType = NSPasteboard.PasteboardType("org.nspasteboard.TransientType")

    /// One process-wide observer: recording is a property of the app, not of a
    /// screen, so closing the Clipboard workspace does not stop it.
    static let shared = ClipboardObserver()

    /// Called on the main thread with the copied text. Empty and whitespace-only
    /// contents are filtered before this fires.
    var onCaptured: ((String) -> Void)?

    /// How often the counter is compared. One second is invisible to a person
    /// and costs a single integer read per tick; the timer's tolerance lets
    /// the system coalesce the wake-up, and a late tick loses nothing because
    /// the counter only ever reports the current value.
    private let interval: TimeInterval

    private let pasteboard: NSPasteboard
    private var timer: Timer?
    private var lastChangeCount: Int

    init(pasteboard: NSPasteboard = .general, interval: TimeInterval = 1.0) {
        self.pasteboard = pasteboard
        self.interval = interval
        self.lastChangeCount = pasteboard.changeCount
    }

    var isRunning: Bool { timer != nil }

    deinit {
        stop()
    }

    /// Begins observing. Idempotent: a second call while running does nothing.
    ///
    /// The current clipboard is baselined, not captured — turning history on
    /// does not retroactively record what was already copied.
    func start() {
        guard timer == nil else { return }
        lastChangeCount = pasteboard.changeCount
        let timer = Timer(timeInterval: interval, repeats: true) { [weak self] _ in
            self?.poll()
        }
        timer.tolerance = interval / 4
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
    }

    /// Cancels the timer. After this returns nothing reads the pasteboard.
    func stop() {
        timer?.invalidate()
        timer = nil
    }

    /// Moves the baseline to the pasteboard's current state, so a write this
    /// app just made (re-copying a stored entry) is not recorded as if the
    /// person had copied something new.
    func syncBaseline() {
        lastChangeCount = pasteboard.changeCount
    }

    private func poll() {
        let count = pasteboard.changeCount
        guard count != lastChangeCount else { return }
        lastChangeCount = count

        // Check the privacy markers before touching the content.
        let types = pasteboard.types ?? []
        if types.contains(Self.concealedType) || types.contains(Self.transientType) {
            return
        }

        guard let text = pasteboard.string(forType: .string),
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return
        }
        onCaptured?(text)
    }
}
