import CoreLocation
import XCTest
@testable import RideTrace

final class PaceTests: XCTestCase {
    func test_騎乘中2點5秒_停車30秒_比賽中約1秒() {
        XCTAssertEqual(Pace.interval(speed: 8, fast: false), 2.5)
        XCTAssertEqual(Pace.interval(speed: -1, fast: false), 2.5)      // 不知道速度，當成在動
        XCTAssertEqual(Pace.interval(speed: 1.5, fast: false), 30)
        XCTAssertEqual(Pace.interval(speed: 0, fast: true), 0.9)        // 停在起跑線上也要快
    }

    func test_每秒一個定位時_哪幾秒會送() {
        func sent(_ speed: Double, fast: Bool, seconds: Int) -> [Int] {
            var last: Date?
            return (0..<seconds).filter { s in
                let now = Date(timeIntervalSince1970: 1_000 + Double(s))
                guard Pace.shouldSend(last: last, now: now, speed: speed, fast: fast) else { return false }
                last = now
                return true
            }
        }
        XCTAssertEqual(sent(10, fast: false, seconds: 10), [0, 3, 6, 9])
        XCTAssertEqual(sent(0, fast: false, seconds: 61), [0, 30, 60])
        XCTAssertEqual(sent(10, fast: true, seconds: 4), [0, 1, 2, 3])
    }
}

final class FixTests: XCTestCase {
    private func loc(acc: Double = 5, alt: Double = 100, vacc: Double = 8, speed: Double = 12, course: Double = 90) -> CLLocation {
        CLLocation(coordinate: .init(latitude: 25.04, longitude: 121.56), altitude: alt, horizontalAccuracy: acc, verticalAccuracy: vacc,
                   course: course, speed: speed, timestamp: Date(timeIntervalSince1970: 1_700_000_000.123))
    }

    func test_欄位照後端要的名稱與單位() throws {
        let f = try XCTUnwrap(Fix(loc(), battery: 0.456))
        let j = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(f)) as? [String: Any])
        XCTAssertEqual(j["ts"] as? Int64, 1_700_000_000_123)
        XCTAssertEqual(j["speed"] as? Double, 12)
        XCTAssertEqual(j["batt"] as? Int, 46)
        XCTAssertEqual(j["src"] as? String, "app")
        XCTAssertEqual(Set(j.keys), ["lat", "lon", "alt", "speed", "heading", "acc", "batt", "ts", "src"])
    }

    func test_系統用負數代表不知道_不能當成0送出去() throws {
        let f = try XCTUnwrap(Fix(loc(vacc: -1, speed: -1, course: -1), battery: -1))
        XCTAssertNil(f.alt); XCTAssertNil(f.speed); XCTAssertNil(f.heading); XCTAssertNil(f.batt)
        XCTAssertNil(Fix(loc(acc: -1), battery: 1))      // 位置本身無效
    }
}

final class FixQueueTests: XCTestCase {
    private var dir: URL!
    override func setUp() { dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString) }
    override func tearDown() { try? FileManager.default.removeItem(at: dir) }
    private func fix(_ i: Int) -> Fix { Fix(lat: 25, lon: 121, ts: Int64(i)) }
    private func ts(_ q: FixQueue) -> [Int64] { q.items.map(\.ts) }

    func test_App被關掉再打開_沒送的點還在_順序不變() {
        let q = FixQueue(uid: "1", dir: dir)
        (1...5).forEach { q.push(fix($0)) }
        q.drop(2)
        q.push(fix(6))
        XCTAssertEqual(ts(FixQueue(uid: "1", dir: dir)), [3, 4, 5, 6])
    }

    func test_不同帳號分開存() {
        FixQueue(uid: "1", dir: dir).push(fix(1))
        XCTAssertEqual(ts(FixQueue(uid: "2", dir: dir)), [])
    }

    func test_一次最多200點_先送最舊的() {
        let q = FixQueue(uid: "1", dir: dir)
        (1...250).forEach { q.push(fix($0)) }
        XCTAssertEqual(q.next.map(\.ts), Array(1...200))
        q.drop(200)
        XCTAssertEqual(q.next.map(\.ts), Array(201...250))
    }

    func test_超過上限丟最舊的() {
        let q = FixQueue(uid: "1", dir: dir)
        // 直接寫滿檔案再載入，不用一個一個放
        let lines = (1...FixQueue.maxPoints).map { String(data: try! JSONEncoder().encode(fix($0)), encoding: .utf8)! }
        try! lines.joined(separator: "\n").appending("\n").write(to: dir.appendingPathComponent("fixes-1.jsonl"), atomically: true, encoding: .utf8)
        XCTAssertEqual(q.items.count, 0)
        let full = FixQueue(uid: "1", dir: dir)
        full.push(fix(99_999))
        XCTAssertEqual(full.items.count, FixQueue.maxPoints)
        XCTAssertEqual(full.items.first?.ts, 2)
        XCTAssertEqual(full.items.last?.ts, 99_999)
    }

    func test_寫到一半斷掉的最後一行跳過_不影響前面的() throws {
        FixQueue(uid: "1", dir: dir).push(fix(1))
        let f = dir.appendingPathComponent("fixes-1.jsonl")
        try (String(contentsOf: f, encoding: .utf8) + #"{"lat":25,"lo"#).write(to: f, atomically: true, encoding: .utf8)
        XCTAssertEqual(ts(FixQueue(uid: "1", dir: dir)), [1])
    }
}

@MainActor
final class ConfigTests: XCTestCase {
    func test_只認自己的網站() {
        let s = Config.server
        XCTAssertTrue(Config.isOurs(URL(string: "/trip?id=1", relativeTo: s)?.absoluteURL))
        XCTAssertFalse(Config.isOurs(URL(string: "https://example.com/trip")))
        XCTAssertFalse(Config.isOurs(URL(string: "https://\(s.host!).example.com:8443/")))
        XCTAssertFalse(Config.isOurs(nil))
    }
}
