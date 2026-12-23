import CoreLocation
import XCTest

/// 在模擬器裡真的騎一趟：登入 → 開始回報 → 切到桌面 → 隊友按 SOS → 行程結束。
/// 後端用本機的測試環境（TEST_RUNNER_RT_SERVER，預設 http://localhost:8790），不能指到正式機。
final class RideE2E: XCTestCase {
    private let server = ProcessInfo.processInfo.environment["RT_SERVER"] ?? "http://localhost:8790"
    private let shots = ProcessInfo.processInfo.environment["RT_SHOTS"]
    private let home = XCUIApplication(bundleIdentifier: "com.apple.springboard")
    private let app = XCUIApplication()
    private var me = "", mate = "", trip = "", account = ""

    override func setUpWithError() throws {
        continueAfterFailure = false
        XCTAssertTrue(server.contains("localhost"), "只能對本機測試環境跑")
        account = "e\(Int(Date().timeIntervalSince1970) % 10_000_000)"
        me = try XCTUnwrap(call("POST", "/api/register", ["username": account, "password": "race-test-pw", "nickname": "測試小明"])["token"] as? String)
        mate = try XCTUnwrap(call("POST", "/api/register", ["username": account + "b", "password": "race-test-pw", "nickname": "測試阿華"])["token"] as? String)
        trip = try XCTUnwrap(call("POST", "/api/trips", ["name": "模擬騎乘"], me)["id"] as? String)
        let code = try XCTUnwrap(call("GET", "/api/trips/\(trip)", nil, me)["invite"] as? String)
        _ = try call("POST", "/api/trips/join", ["code": code], mate)
        _ = try call("POST", "/api/trips/\(trip)/start", [:], me)
    }

    func test_鎖在背景也繼續回報_SOS會跳通知_行程結束自己停() throws {
        openTrip()
        startReporting()
        XCTAssertTrue(eventually(20) { self.drive(); return self.mine()["src"] as? String == "app" }, "伺服器沒收到 App 的點")
        shot("2-回報中")

        // 切到桌面：網頁停了，點要繼續進來
        XCUIDevice.shared.press(.home)
        var seen = Set<String>()
        for _ in 0..<15 { drive(); Thread.sleep(forTimeInterval: 1); seen.insert(lastTs()) }
        XCTAssertGreaterThanOrEqual(seen.count, 5, "背景 15 秒應該有 5 點左右，實際 \(seen.count - 1)")   // 第一個可能是切出去之前的

        // 隊友按 SOS：App 在背景自己跳通知
        _ = try call("POST", "/api/trips/\(trip)/sos", ["text": "摔車了"], mate)
        XCTAssertTrue(notice("SOS 求救").waitForExistence(timeout: 12), "沒有跳 SOS 通知")
        shot("3-桌面SOS")

        // 行程結束：App 自己停，後面的點不再送
        _ = try call("POST", "/api/trips/\(trip)/finish", [:], me)
        XCTAssertTrue(notice("騎跡停止回報位置").waitForExistence(timeout: 30), "行程結束後沒有停")
        shot("4-行程結束")
    }

    func test_被滑掉_時間到系統提醒_點了接著回報() throws {
        app.launchArguments += ["-watchdog", "10"]
        openTrip()
        startReporting()
        XCTAssertTrue(eventually(20) { self.drive(); return self.mine()["src"] as? String == "app" })
        app.terminate()
        XCTAssertTrue(notice("騎跡停止回報位置了").waitForExistence(timeout: 25), "被關掉後沒有提醒")
        let before = lastTs()
        app.launchArguments = ["-RTServer", server]        // 不帶 -freshLogin：要用原本的登入接著回報
        app.launch()
        XCTAssertTrue(eventually(20) { self.drive(); return self.lastTs() > before }, "重新打開沒有接著回報")
        shot("5-接著回報")
    }

    // MARK: 操作

    private func openTrip() {
        app.resetAuthorizationStatus(for: .location)
        app.launchArguments += ["-freshLogin", "1"]
        app.launchArguments += ["-RTServer", server]
        app.launch()
        let user = app.webViews.textFields.firstMatch
        if user.waitForExistence(timeout: 60) {
            user.tap(); user.typeText(account)
            let pw = app.webViews.secureTextFields.firstMatch
            pw.tap(); pw.typeText("race-test-pw\n")
        }
        let card = app.webViews.staticTexts["模擬騎乘"].firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 60), "首頁沒有這趟行程")
        shot("1-首頁")
        app.webViews.descendants(matching: .any).matching(NSPredicate(format: "label == '看全隊'")).firstMatch.tap()
    }

    private func startReporting() {
        let go = app.webViews.buttons.matching(NSPredicate(format: "label CONTAINS '開始回報我的位置'")).firstMatch
        XCTAssertTrue(go.waitForExistence(timeout: 60), "行程頁沒有開始回報")
        shot("1b-行程頁")
        go.tap()
        for label in ["使用App期間允許", "使用 App 期間允許", "Allow While Using App", "允許", "Allow"] {
            let b = home.buttons[label]
            if b.waitForExistence(timeout: 3) { b.tap() }
        }
    }

    /// 桌面上的通知橫幅
    private func notice(_ text: String) -> XCUIElement {
        home.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch
    }

    private var step = 0
    /// 每次往東北走約 12 公尺
    private func drive() {
        step += 1
        XCUIDevice.shared.location = XCUILocation(location: CLLocation(
            coordinate: .init(latitude: 25.0400 + Double(step) * 0.00008, longitude: 121.5600 + Double(step) * 0.00008),
            altitude: 20, horizontalAccuracy: 5, verticalAccuracy: 5, course: 45, speed: 12, timestamp: Date()))
    }

    private func eventually(_ seconds: Int, _ ok: () -> Bool) -> Bool {
        for _ in 0..<seconds { if ok() { return true }; Thread.sleep(forTimeInterval: 1) }
        return false
    }

    private func shot(_ n: String) {
        guard let shots else { return }
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: shots).appendingPathComponent(n + ".png"))
    }

    // MARK: 伺服器

    /// 不存 cookie：兩個假帳號輪流打 API，後端先看 cookie 才看 token，存了會全部變成後註冊的那個人
    private static let http: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.httpCookieAcceptPolicy = .never
        c.httpShouldSetCookies = false
        return URLSession(configuration: c)
    }()

    private func mine() -> [String: Any] {
        let t = try? call("GET", "/api/trips/\(trip)", nil, mate)
        let m = (t?["members"] as? [[String: Any]])?.first { $0["username"] as? String == account }
        return m?["state"] as? [String: Any] ?? [:]
    }

    /// 伺服器上我最新一點的定位時間（不看回放：進行中的回放有快取）
    private func lastTs() -> String { mine()["ts"] as? String ?? "" }

    private func call(_ method: String, _ path: String, _ body: [String: Any]? = nil, _ token: String? = nil) throws -> [String: Any] {
        var req = URLRequest(url: URL(string: server + path)!)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let token { req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        req.httpBody = try body.map { try JSONSerialization.data(withJSONObject: $0) }
        let done = expectation(description: path)
        var out: Result<[String: Any], Error> = .success([:])
        Self.http.dataTask(with: req) { d, r, e in
            let code = (r as? HTTPURLResponse)?.statusCode ?? 0
            if let e { out = .failure(e) } else if code >= 400 {
                out = .failure(NSError(domain: "\(method) \(path) \(String(data: d ?? Data(), encoding: .utf8) ?? "")", code: code))
            } else { out = .success((try? JSONSerialization.jsonObject(with: d ?? Data())) as? [String: Any] ?? [:]) }
            done.fulfill()
        }.resume()
        wait(for: [done], timeout: 20)
        return try out.get()
    }
}
