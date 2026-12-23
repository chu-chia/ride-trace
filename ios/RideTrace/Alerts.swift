import UIKit
import UserNotifications

/// 手機通知都從這裡跳。App 在背景也能用，不需要付費帳號的遠端推播。
@MainActor
final class Alerts: NSObject, UNUserNotificationCenterDelegate {
    static let shared = Alerts()
    var openPath: ((String) -> Void)?
    /// 正在看行程頁：頁面自己會跳提示，不要再疊一則
    var watchingTrip: () -> Bool = { false }
    private let center = UNUserNotificationCenter.current()
    private static let watchdog = "watchdog"
    /// 多久沒人延就跳。整趟測試用啟動參數縮短：-watchdog 10
    static let watchdogAfter: TimeInterval = { let v = UserDefaults.standard.double(forKey: "watchdog"); return v > 0 ? v : 300 }()

    func permission() async -> String {
        switch await center.notificationSettings().authorizationStatus {
        case .authorized, .provisional, .ephemeral: return "granted"
        case .denied: return "denied"
        default: return "ask"
        }
    }

    @discardableResult
    func ask() async -> Bool {
        (try? await center.requestAuthorization(options: [.alert, .sound, .badge])) ?? false
    }

    func show(_ a: AlertItem) {
        // 同一個 tag 會蓋掉前一則：聊天只留最新、SOS 解除蓋掉原本那則 SOS
        post(id: a.tag ?? a.id, title: a.title, body: a.body, path: a.url, urgent: a.urgent ?? false)
    }

    func post(id: String, title: String, body: String, path: String? = nil, urgent: Bool = false, after: TimeInterval? = nil) {
        let c = UNMutableNotificationContent()
        c.title = title
        c.body = body
        c.sound = urgent ? .defaultRingtone : .default     // SOS 用來電鈴聲，比較長
        if let path { c.userInfo = ["path": path] }
        let trigger = after.map { UNTimeIntervalNotificationTrigger(timeInterval: $0, repeats: false) }
        center.add(UNNotificationRequest(identifier: id, content: c, trigger: trigger)) { err in
            if let err { NSLog("騎跡：通知送不出去 %@", "\(err)") }
        }
    }

    /// 回報中一直把這則往後延。App 被滑掉或被系統關掉就沒人延，時間到由系統跳出來提醒。
    func armWatchdog(path: String) {
        post(id: Self.watchdog, title: "騎跡停止回報位置了", body: "App 被關掉了，隊友看不到你現在的位置。點這裡繼續。", path: path, after: Self.watchdogAfter)
    }

    func disarmWatchdog() {
        center.removePendingNotificationRequests(withIdentifiers: [Self.watchdog])
        center.removeDeliveredNotifications(withIdentifiers: [Self.watchdog])
    }

    // App 在畫面上時
    nonisolated func userNotificationCenter(_ c: UNUserNotificationCenter, willPresent n: UNNotification) async -> UNNotificationPresentationOptions {
        await MainActor.run { watchingTrip() } ? [] : [.banner, .list, .sound]
    }

    // 點通知：打開對應的頁面
    nonisolated func userNotificationCenter(_ c: UNUserNotificationCenter, didReceive r: UNNotificationResponse) async {
        let path = r.notification.request.content.userInfo["path"] as? String
        await MainActor.run { if let path { openPath?(path) } }
    }
}
