import CoreLocation
import UIKit

/// 背景定位與回報。網頁在 App 切到背景後會被 iOS 暫停，所以定位、補傳、拿通知都在這裡做；網頁只負責按開始、停止和顯示狀態。
///
/// 停止的時機：使用者按停止、登出、行程對這個人來說結束了（伺服器說 done）、行程 3 小時都沒開始。
@MainActor
final class Reporter: NSObject, @preconcurrency CLLocationManagerDelegate {
    static let shared = Reporter()

    struct Session: Codable, Equatable {
        var uid: String
        var trip: String?
        var started: Date
        var after: String?       // 通知讀到哪一則
    }

    static let saved = "reporter.session"
    static let plannedLimit: TimeInterval = 3 * 3600
    static let resumeLimit: TimeInterval = 12 * 3600

    private let gps = CLLocationManager()
    private(set) var session: Session?
    private var queue: FixQueue?
    private var queueUid: String?
    private var syncing: Task<Void, Never>?
    private var pumping = false
    private var retry: Task<Void, Never>?
    private var fast = false
    private var lastSent: Date?
    private var lastArmed: Date?
    private var fixed = false
    private var acc: Double?
    private var sent = 0
    private var error = ""
    private var dup = false
    private var waiters: [CheckedContinuation<CLLocation?, Never>] = []
    private var wantStart = false

    var onChange: (() -> Void)?
    /// 網頁的登入 cookie。登出後變成 nil：停止回報，也放掉佇列，下一個登入的人不會送出別人的點
    var token: String? {
        didSet {
            guard token != oldValue else { return }
            if token == nil, oldValue != nil {
                stop()
                queue = nil
                queueUid = nil
            } else {
                resumeSaved()
                pump()
            }
        }
    }

    override init() {
        super.init()
        gps.delegate = self
        gps.desiredAccuracy = kCLLocationAccuracyBest
        gps.activityType = .automotiveNavigation
        gps.pausesLocationUpdatesAutomatically = false     // 停紅燈、休息時不要被系統停掉
        UIDevice.current.isBatteryMonitoringEnabled = true
    }

    var tracking: Bool { session != nil }
    private var denied: Bool { [.denied, .restricted].contains(gps.authorizationStatus) }

    /// 給網頁顯示用
    var status: [String: Any] {
        var s: [String: Any] = [
            "tracking": tracking, "fixed": fixed, "pending": queue?.items.count ?? 0, "sent": sent, "error": error, "dup": dup,
            "denied": denied, "reduced": gps.accuracyAuthorization == .reducedAccuracy && gps.authorizationStatus != .notDetermined,
        ]
        if let acc { s["acc"] = acc }
        if let t = session?.trip { s["trip"] = t }
        if let u = session?.uid { s["uid"] = u }
        return s
    }

    // MARK: 開始、停止

    /// 網頁告訴我們現在是誰：上次沒補傳完的點接著送
    func attach(uid: String) {
        guard queueUid != uid else { return }
        if tracking, session?.uid != uid { stop() }
        queue = FixQueue(uid: uid)
        queueUid = uid
        pump()
    }

    func start(uid: String, trip: String?) {
        attach(uid: uid)
        begin(Session(uid: uid, trip: trip, started: Date(), after: nil))
    }

    private func begin(_ s: Session) {
        session = s
        save()
        sent = 0; error = ""; dup = false; fixed = false; lastSent = nil; fast = false; lastArmed = nil
        if gps.authorizationStatus == .notDetermined {
            wantStart = true
            gps.requestWhenInUseAuthorization()       // 按了允許之後在 locationManagerDidChangeAuthorization 接著開始
        } else {
            run()
        }
        changed()
    }

    private func run() {
        guard session != nil else { return }
        if denied { end(); changed(); return }
        // 在畫面上時開始、宣告了背景定位，「使用 App 期間」的權限就能在背景繼續；系統會顯示藍色定位標示
        gps.allowsBackgroundLocationUpdates = true
        gps.showsBackgroundLocationIndicator = true
        gps.startUpdatingLocation()
        startSync()
        Task {
            if await Alerts.shared.permission() == "ask" { await Alerts.shared.ask(); lastArmed = nil }     // 允許之後馬上補掛看門狗
        }
    }

    /// 停止定位。佇列裡還沒送完的點會繼續送
    func stop(notice: String? = nil) {
        guard session != nil else { return }
        let path = session?.trip.map { "/trip?id=\($0)" }
        end()
        if let notice { Alerts.shared.post(id: "stopped", title: "騎跡停止回報位置", body: notice, path: path) }
        finishSending()
        changed()
    }

    private func end() {
        session = nil
        save()
        wantStart = false
        fixed = false
        fast = false
        syncing?.cancel()
        syncing = nil
        gps.stopUpdatingLocation()
        gps.allowsBackgroundLocationUpdates = false
        Alerts.shared.disarmWatchdog()
    }

    /// 停掉定位後系統很快會暫停 App，跟系統多要一點時間把剩下的點送完
    private func finishSending() {
        guard let q = queue, !q.items.isEmpty else { return }
        var id = UIBackgroundTaskIdentifier.invalid
        let done: @MainActor @Sendable () -> Void = { if id != .invalid { UIApplication.shared.endBackgroundTask(id); id = .invalid } }
        id = UIApplication.shared.beginBackgroundTask(expirationHandler: done)
        Task {
            for _ in 0..<25 where !q.items.isEmpty {
                pump()
                try? await Task.sleep(for: .seconds(1))
            }
            done()
        }
    }

    private func save() {
        let d = UserDefaults.standard
        if let session { d.set(try? JSONEncoder().encode(session), forKey: Self.saved) } else { d.removeObject(forKey: Self.saved) }
    }

    /// App 被關掉後重新打開：上次還在回報就接著回報
    private func resumeSaved() {
        guard session == nil, let d = UserDefaults.standard.data(forKey: Self.saved),
              let s = try? JSONDecoder().decode(Session.self, from: d) else { return }
        guard Date().timeIntervalSince(s.started) < Self.resumeLimit else { UserDefaults.standard.removeObject(forKey: Self.saved); return }
        attach(uid: s.uid)
        begin(s)
    }

    // MARK: 定位

    func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
        guard m.authorizationStatus != .notDetermined else { return }
        if wantStart { wantStart = false; run() }
        if denied {
            if tracking { stop() }
            finishWaiters(nil)
        } else if !waiters.isEmpty { m.requestLocation() }
        changed()
    }

    func locationManager(_ m: CLLocationManager, didUpdateLocations ls: [CLLocation]) {
        finishWaiters(ls.last)
        guard session != nil else { return }
        for l in ls { take(l) }
    }

    func locationManager(_ m: CLLocationManager, didFailWithError e: Error) {
        // 暫時抓不到位置（隧道、室內）：系統會自己繼續試
        if (e as? CLError)?.code != .locationUnknown { NSLog("騎跡：定位錯誤 %@", "\(e)") }
        finishWaiters(nil)
    }

    private func take(_ l: CLLocation) {
        // 剛開始時系統會先給快取的舊位置，不要
        guard abs(l.timestamp.timeIntervalSinceNow) < 60,
              Pace.shouldSend(last: lastSent, now: l.timestamp, speed: l.speed, fast: fast),
              let fix = Fix(l, battery: UIDevice.current.batteryLevel) else { return }
        lastSent = l.timestamp
        fixed = true
        acc = l.horizontalAccuracy
        queue?.push(fix)
        pump()
        keepWatchdog()
    }

    private func keepWatchdog() {
        if let t = lastArmed, Date().timeIntervalSince(t) < Alerts.watchdogAfter / 5 { return }
        lastArmed = Date()
        Alerts.shared.armWatchdog(path: session?.trip.map { "/trip?id=\($0)" } ?? "/")
    }

    /// 規劃頁「從我的位置出發」這類只要一次的
    func locate() async -> CLLocation? {
        if denied { return nil }
        if let l = gps.location, abs(l.timestamp.timeIntervalSinceNow) < 15 { return l }
        return await withCheckedContinuation { c in
            waiters.append(c)
            if gps.authorizationStatus == .notDetermined { gps.requestWhenInUseAuthorization() } else if !tracking { gps.requestLocation() }
        }
    }

    private func finishWaiters(_ l: CLLocation?) {
        let w = waiters
        waiters = []
        w.forEach { $0.resume(returning: l) }
    }

    // MARK: 送出

    private func pump() {
        guard !pumping, let q = queue, !q.items.isEmpty, let token else { changed(); return }
        pumping = true
        retry?.cancel()
        Task {
            await drain(q, Server(token: token))
            pumping = false
            // 中途登出或換人：這份佇列不再送
            if queue === q, !q.items.isEmpty {
                retry = Task { try? await Task.sleep(for: .seconds(5)); if !Task.isCancelled { pump() } }
            }
            changed()
        }
    }

    private func drain(_ q: FixQueue, _ server: Server) async {
        while queue === q, !q.items.isEmpty {
            let part = q.next
            do {
                let r = try await server.send(part)
                q.drop(part.count)
                sent += part.count
                error = ""
                dup = r.accepted > 0 && r.dup == r.accepted
                changed()
            } catch let e as HTTPError {
                switch e.status {
                case 401: error = "登入已過期，請重新登入（位置先留在手機上）"; return
                case 408, 429, 500...: error = "伺服器忙碌（\(e.status)）"; return
                default:          // 資料本身有問題，重送也沒用，丟掉免得卡住後面的點
                    q.drop(part.count)
                    error = "有 \(part.count) 筆被拒收（\(e.status)）"
                }
            } catch {
                self.error = (error as? URLError)?.code == .notConnectedToInternet ? "沒有網路" : "連不到伺服器"
                return
            }
        }
    }

    // MARK: 和伺服器同步：通知、行程狀態、比賽頻率

    private func startSync() {
        syncing?.cancel()
        syncing = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, let s = self.session, let token = self.token else { return }
                self.keepWatchdog()     // 不能只靠新定位：長隧道裡沒有 GPS，App 其實還活著
                do {
                    let r = try await Server(token: token).sync(trip: s.trip, after: s.after)
                    if Task.isCancelled { return }
                    self.apply(r)
                } catch {
                    if Task.isCancelled { return }
                    try? await Task.sleep(for: .seconds(5))
                }
            }
        }
    }

    /// 網頁知道行程狀態剛變（按了開始、結束）：不用等這一輪問完，馬上重問
    func kick() { if tracking { startSync() } }

    private func apply(_ r: SyncReply) {
        guard session != nil else { return }
        r.items.forEach(Alerts.shared.show)
        if session?.after != r.last { session?.after = r.last; save() }
        fast = r.fast
        if r.trip == "done" { stop(notice: "這趟對你來說已經結束，定位關掉了。") }
        if r.trip == "planned", let s = session, Date().timeIntervalSince(s.started) > Self.plannedLimit {
            stop(notice: "行程 3 小時都沒有開始，先關掉定位省電。出發前再按一次開始回報。")
        }
    }

    private func changed() {
        UIApplication.shared.isIdleTimerDisabled = tracking     // 看地圖時螢幕保持常亮，和網頁版一樣
        onChange?()
    }
}
