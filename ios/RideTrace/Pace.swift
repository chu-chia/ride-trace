import CoreLocation

/// 多久送一個點。和網頁 trip.js 的 onFix 同一套：騎乘中 2.5 秒、停車 30 秒、比賽中 1 秒
/// （900 毫秒：定位本身約 1 秒一次，不要剛好漏掉）。要不要比賽頻率由伺服器決定（/api/app/sync 的 fast）。
enum Pace {
    static func interval(speed: Double, fast: Bool) -> TimeInterval {
        if fast { return 0.9 }
        let moving = speed < 0 || speed > 1.5      // 負的＝系統不知道速度，當成在動
        return moving ? 2.5 : 30
    }

    static func shouldSend(last: Date?, now: Date, speed: Double, fast: Bool) -> Bool {
        guard let last else { return true }
        return now.timeIntervalSince(last) >= interval(speed: speed, fast: fast)
    }
}

/// 一個位置點，欄位名稱就是 /api/track/batch 要的
struct Fix: Codable, Equatable {
    var lat: Double
    var lon: Double
    var alt: Double?
    var speed: Double?
    var heading: Double?
    var acc: Double?
    var batt: Int?
    var ts: Int64
    var src = "app"

    /// 系統用負數代表「不知道」，換成沒有這個欄位；不能用的點回 nil
    init?(_ l: CLLocation, battery: Float) {
        guard l.horizontalAccuracy >= 0, CLLocationCoordinate2DIsValid(l.coordinate) else { return nil }
        lat = l.coordinate.latitude
        lon = l.coordinate.longitude
        alt = l.verticalAccuracy > 0 ? l.altitude : nil
        speed = l.speed >= 0 ? l.speed : nil
        heading = l.course >= 0 ? l.course : nil
        acc = l.horizontalAccuracy
        batt = battery >= 0 ? Int((battery * 100).rounded()) : nil
        ts = Int64((l.timestamp.timeIntervalSince1970 * 1000).rounded())
    }

    init(lat: Double, lon: Double, ts: Int64) {
        self.lat = lat; self.lon = lon; self.ts = ts
    }
}
