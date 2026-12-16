// The pipe to Samantha's brain (samantha/ui_bridge.py): one JSON object per line, both ways.
// Reading happens on its own thread; every message is handled on the main thread right away (no timer, no queue).
import Foundation

typealias Msg = [String: Any]

final class Bridge {
    let fd: Int32
    private let writeLock = NSLock()
    var handler: ((Msg) -> Void)?

    init(fd: Int32) { self.fd = fd }

    func start() {
        let t = Thread { [weak self] in self?.readLoop() }
        t.name = "bridge-read"
        t.qualityOfService = .userInteractive
        t.start()
    }

    private func readLoop() {
        var buf = Data()
        var chunk = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = read(fd, &chunk, chunk.count)
            if n <= 0 { return }
            buf.append(chunk, count: n)
            while let nl = buf.firstIndex(of: 0x0a) {
                let line = buf.subdata(in: buf.startIndex..<nl)
                buf.removeSubrange(buf.startIndex...nl)
                guard let obj = try? JSONSerialization.jsonObject(with: line) as? Msg else { continue }
                var msg = obj
                msg["_got"] = Date().timeIntervalSince1970
                DispatchQueue.main.async { [weak self] in self?.handler?(msg) }
            }
        }
    }

    func send(_ msg: Msg) {
        guard var data = try? JSONSerialization.data(withJSONObject: msg) else { return }
        data.append(0x0a)
        writeLock.lock()
        defer { writeLock.unlock() }
        data.withUnsafeBytes { raw in
            var off = 0
            while off < raw.count {
                let n = write(fd, raw.baseAddress! + off, raw.count - off)
                if n <= 0 { return }
                off += n
            }
        }
    }

    /// Tell the brain how long an update took to reach the screen (logged to ui_latency.csv).
    func drawn(_ msg: Msg) {
        guard let event = msg["event"] as? String, !event.isEmpty,
              let at = msg["at"] as? Double, let start = msg["_start"] as? Double else { return }
        send(["t": "drawn", "event": event, "at": at, "start": start, "done": Date().timeIntervalSince1970])
    }
}

extension Dictionary where Key == String, Value == Any {
    func str(_ k: String) -> String { self[k] as? String ?? "" }
    func num(_ k: String) -> Double { (self[k] as? NSNumber)?.doubleValue ?? 0 }
    func bool(_ k: String) -> Bool { (self[k] as? NSNumber)?.boolValue ?? false }
    func list(_ k: String) -> [Msg] { self[k] as? [Msg] ?? [] }
    func strings(_ k: String) -> [String] { self[k] as? [String] ?? [] }
}
