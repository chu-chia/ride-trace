import UIKit
import UserNotifications

// 用 UIKit 開視窗，不用 SwiftUI：SwiftUI 外層會把安全區歸零，網頁的 safe-area-inset 變 0，標題會被動態島蓋住
@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ app: UIApplication, didFinishLaunchingWithOptions o: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        // 要在啟動完成前設好，點通知打開 App 才接得到
        UNUserNotificationCenter.current().delegate = Alerts.shared
        return true
    }
}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let w = UIWindow(windowScene: scene)
        w.rootViewController = WebShell()
        w.makeKeyAndVisible()
        window = w
    }
}
