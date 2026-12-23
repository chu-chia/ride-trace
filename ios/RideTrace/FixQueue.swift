import Foundation

/// 送出佇列：每個點先寫進檔案，再依序批次送出。山區沒訊號時點留在手機上，恢復後照時間順序補傳；
/// App 被系統關掉也不會丟。一定要先補舊點再送新點：後端會略過比上一點舊的點。
///
/// 檔案一行一個點，新的點接在後面，送完一批才整份重寫，沒訊號時不用每 2.5 秒把幾千個點重寫一次。
final class FixQueue {
    static let maxPoints = 20_000       // 2.5 秒一點約 14 小時；超過丟最舊的
    static let batch = 200

    private(set) var items: [Fix] = []
    private let file: URL

    init(uid: String, dir: URL = FixQueue.defaultDir) {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        file = dir.appendingPathComponent("fixes-\(uid.filter { $0.isASCII && ($0.isLetter || $0.isNumber) }).jsonl")
        if let text = try? String(contentsOf: file, encoding: .utf8) {
            let dec = JSONDecoder()
            // 寫到一半被關掉時最後一行可能不完整，那一行跳過
            items = text.split(separator: "\n").compactMap { try? dec.decode(Fix.self, from: Data($0.utf8)) }
        }
    }

    static var defaultDir: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("queue")
    }

    func push(_ fix: Fix) {
        items.append(fix)
        if items.count > Self.maxPoints {
            items.removeFirst(items.count - Self.maxPoints)
            rewrite()
        } else {
            append(fix)
        }
    }

    var next: [Fix] { Array(items.prefix(Self.batch)) }

    func drop(_ n: Int) {
        items.removeFirst(min(n, items.count))
        rewrite()
    }

    private func line(_ fix: Fix) -> Data {
        ((try? JSONEncoder().encode(fix)) ?? Data()) + Data("\n".utf8)
    }

    private func append(_ fix: Fix) {
        guard let h = try? FileHandle(forWritingTo: file) else { rewrite(); return }
        defer { try? h.close() }
        do { try h.seekToEnd(); try h.write(contentsOf: line(fix)) } catch { NSLog("騎跡：暫存位置寫入失敗 %@", "\(error)") }
    }

    private func rewrite() {
        var d = Data()
        for f in items { d.append(line(f)) }
        do {
            // 鎖螢幕時也要能寫：開機後第一次解鎖過就可以存取
            try d.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } catch { NSLog("騎跡：暫存位置寫入失敗 %@", "\(error)") }
    }
}
