import CoreLocation
import UIKit
import WebKit

/// 整個畫面就是正式機的網頁：改網頁不用重裝 App。這裡只處理網頁做不到的事。
@MainActor
final class WebShell: UIViewController, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandlerWithReply, WKHTTPCookieStoreObserver {
    private var web: WKWebView!
    private let offline = UIStackView()
    private let spinner = UIActivityIndicatorView(style: .large)
    private var pendingPath: String?
    private var cookies: WKHTTPCookieStore { web.configuration.websiteDataStore.httpCookieStore }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(named: "Launch")

        let conf = WKWebViewConfiguration()
        conf.allowsInlineMediaPlayback = true
        conf.mediaTypesRequiringUserActionForPlayback = []
        let js = try! String(contentsOf: Bundle.main.url(forResource: "bridge", withExtension: "js")!, encoding: .utf8)
        conf.userContentController.addUserScript(WKUserScript(source: js, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        conf.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "qiji")

        web = WKWebView(frame: view.bounds, configuration: conf)
        web.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = true      // 和加到主畫面的網頁一樣，左緣右滑回上一頁
        // 不要設 contentInsetAdjustmentBehavior = .never：網頁的 safe-area-inset 會一直是 0。網頁有 viewport-fit=cover，預設值就會占滿
        web.isOpaque = false
        web.backgroundColor = .clear
        #if DEBUG
        web.isInspectable = true
        #endif
        spinner.center = CGPoint(x: view.bounds.midX, y: view.bounds.midY)
        spinner.autoresizingMask = [.flexibleTopMargin, .flexibleBottomMargin, .flexibleLeftMargin, .flexibleRightMargin]
        spinner.startAnimating()       // 第一頁出來之前不要只有空白畫面
        view.addSubview(spinner)
        buildOffline()

        Reporter.shared.onChange = { [weak self] in self?.pushStatus() }
        Alerts.shared.openPath = { [weak self] in self?.open($0) }
        Alerts.shared.watchingTrip = { [weak self] in
            guard let p = self?.web.url?.path else { return false }
            return ["/trip", "/nav", "/race", "/war"].contains(p)
        }
        NotificationCenter.default.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.pushStatus() }
        }
        cookies.add(self)
    }

    private var started = false
    // 畫面出現後才放網頁元件：第一頁就拿得到正確的瀏海高度，也不會拖慢開啟
    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard !started else { return }
        started = true
        web.frame = view.bounds
        view.insertSubview(web, at: 0)
        let go = { self.readToken { self.load(self.pendingPath ?? "/") } }
        #if DEBUG
        if UserDefaults.standard.bool(forKey: "freshLogin") {      // 整趟測試：從登入頁開始，也不接著上一次的回報
            UserDefaults.standard.removeObject(forKey: Reporter.saved)
            web.configuration.websiteDataStore.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast, completionHandler: go)
            return
        }
        #endif
        go()
    }

    // MARK: 登入身分

    nonisolated func cookiesDidChange(in store: WKHTTPCookieStore) {
        Task { @MainActor in self.readToken {} }
    }

    private func readToken(then: @escaping () -> Void) {
        cookies.getAllCookies { all in
            let c = all.first { $0.name == "qiji_session" && $0.domain.trimmingCharacters(in: ["."]) == Config.server.host }
            Reporter.shared.token = c?.value
            then()
        }
    }

    // MARK: 開頁

    private func load(_ path: String) {
        guard let url = URL(string: path, relativeTo: Config.server)?.absoluteURL, Config.isOurs(url) else { return }
        web.load(URLRequest(url: url))
    }

    private func open(_ path: String) {
        guard web != nil, web.url != nil else { pendingPath = path; return }
        let now = web.url.map { $0.path + ($0.query.map { "?" + $0 } ?? "") }
        if now != path { load(path) }
    }

    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = a.request.url, a.targetFrame?.isMainFrame ?? true else { return .allow }
        if Config.isOurs(url) || ["about", "blob", "data"].contains(url.scheme) { return .allow }
        await UIApplication.shared.open(url)      // 外部連結用 Safari 開，不要把 App 帶走
        return .cancel
    }

    // target="_blank"（戰情室等）：App 沒有分頁，站內的在同一個畫面開
    func webView(_ w: WKWebView, createWebViewWith c: WKWebViewConfiguration, for a: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = a.request.url {
            if Config.isOurs(url) { w.load(a.request) } else { UIApplication.shared.open(url) }
        }
        return nil
    }

    // MARK: 連不到伺服器

    private func buildOffline() {
        let title = UILabel(), why = UILabel(), retry = UIButton(configuration: .filled())
        title.text = "連不到騎跡"
        title.font = .preferredFont(forTextStyle: .title2).withWeight(.bold)
        why.font = .preferredFont(forTextStyle: .subheadline)
        why.numberOfLines = 0
        why.textAlignment = .center
        why.text = "可能是沒有網路，或正式機沒開。\n正在回報的話，位置會先存在手機，恢復後自動補傳。"
        retry.setTitle("再試一次", for: .normal)
        retry.tintColor = UIColor(red: 0xd9 / 255, green: 0x50 / 255, blue: 0x0f / 255, alpha: 1)
        retry.addAction(UIAction { [weak self] _ in self?.reload() }, for: .touchUpInside)
        [title, why, retry].forEach(offline.addArrangedSubview)
        offline.axis = .vertical
        offline.alignment = .center
        offline.spacing = 14
        offline.isHidden = true
        offline.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(offline)
        NSLayoutConstraint.activate([
            offline.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            offline.leadingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.leadingAnchor, constant: 28),
            offline.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor, constant: -28),
        ])
    }

    private var failedURL: URL?
    private func reload() {
        if let u = failedURL { web.load(URLRequest(url: u)) } else { load("/") }
    }

    private func failed(_ e: Error) {
        let e = e as NSError
        if e.domain == NSURLErrorDomain, e.code == NSURLErrorCancelled { return }      // 換頁換得快，前一頁取消
        if e.domain == "WebKitErrorDomain", e.code == 102 { return }                    // 外部連結被我們擋下來改用 Safari 開
        failedURL = e.userInfo[NSURLErrorFailingURLErrorKey] as? URL
        web.isHidden = true
        spinner.stopAnimating()
        offline.isHidden = false
    }

    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { failed(e) }
    func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { failed(e) }
    func webView(_ w: WKWebView, didCommit n: WKNavigation!) {
        web.isHidden = false
        spinner.stopAnimating()
        offline.isHidden = true
    }
    // 在背景太久，系統可能把網頁收掉，回來是一片白：重新載入
    func webViewWebContentProcessDidTerminate(_ w: WKWebView) { w.reload() }

    // MARK: 網頁的對話框

    private func dialog(_ text: String, _ actions: [UIAlertAction], field: String? = nil) -> UIAlertController {
        let a = UIAlertController(title: nil, message: text, preferredStyle: .alert)
        if let field { a.addTextField { $0.text = field } }
        actions.forEach(a.addAction)
        present(a, animated: true)
        return a
    }
    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler done: @escaping () -> Void) {
        _ = dialog(m, [UIAlertAction(title: "好", style: .default) { _ in done() }])
    }
    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler done: @escaping (Bool) -> Void) {
        _ = dialog(m, [UIAlertAction(title: "取消", style: .cancel) { _ in done(false) }, UIAlertAction(title: "確定", style: .default) { _ in done(true) }])
    }
    func webView(_ w: WKWebView, runJavaScriptTextInputPanelWithPrompt p: String, defaultText: String?, initiatedByFrame f: WKFrameInfo, completionHandler done: @escaping (String?) -> Void) {
        var box: UIAlertController?
        box = dialog(p, [UIAlertAction(title: "取消", style: .cancel) { _ in done(nil) },
                         UIAlertAction(title: "確定", style: .default) { _ in done(box?.textFields?.first?.text) }], field: defaultText ?? "")
    }

    // MARK: 網頁 → App

    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) async -> (Any?, String?) {
        // 只聽自己網站主畫面的話
        guard m.frameInfo.isMainFrame, Config.isOurs(m.frameInfo.request.url ?? web.url),
              let b = m.body as? [String: Any], let cmd = b["cmd"] as? String else { return (nil, "不接受") }
        let r = Reporter.shared
        switch cmd {
        case "status":
            if let uid = b["uid"] as? String { r.attach(uid: uid) }
        case "start":
            guard let uid = b["uid"] as? String else { return (nil, "缺少 uid") }
            r.start(uid: uid, trip: b["trip"] as? String)
        case "stop": r.stop()
        case "kick": r.kick()
        case "locate":
            guard let l = await r.locate() else { return (["denied": r.status["denied"] ?? false], nil) }
            return (["latitude": l.coordinate.latitude, "longitude": l.coordinate.longitude, "accuracy": l.horizontalAccuracy,
                     "timestamp": l.timestamp.timeIntervalSince1970 * 1000], nil)
        case "askNotify": await Alerts.shared.ask()
        case "testNotify":
            Alerts.shared.post(id: "test", title: "騎跡通知測試", body: "收到這則，騎車時的 SOS、失聯、落隊就會這樣跳出來。", path: "/settings", after: 5)
        case "settings":
            if let u = URL(string: UIApplication.openSettingsURLString) { await UIApplication.shared.open(u) }
        default: return (nil, "不認得 \(cmd)")
        }
        return (await fullStatus(), nil)
    }

    private func fullStatus() async -> [String: Any] {
        var s = Reporter.shared.status
        s["notify"] = await Alerts.shared.permission()
        return s
    }

    // MARK: App → 網頁

    /// 在背景時網頁是暫停的，不用送；回到畫面上時會補一次最新的
    private func pushStatus() {
        guard web != nil, UIApplication.shared.applicationState != .background else { return }
        Task {
            guard Config.isOurs(web.url), let d = try? JSONSerialization.data(withJSONObject: await fullStatus()),
                  let json = String(data: d, encoding: .utf8) else { return }
            _ = try? await web.evaluateJavaScript("window.dispatchEvent(new CustomEvent('qiji:native',{detail:\(json)}));null")
        }
    }
}

private extension UIFont {
    func withWeight(_ w: UIFont.Weight) -> UIFont {
        UIFont(descriptor: fontDescriptor.addingAttributes([.traits: [UIFontDescriptor.TraitKey.weight: w]]), size: 0)
    }
}
