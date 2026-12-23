import Foundation
import WebKit

enum Config {
    /// 正式機網址在 project.yml。模擬器測試時用啟動參數換掉：-RTServer http://localhost:8790
    static let server: URL = {
        let s = UserDefaults.standard.string(forKey: "RTServer") ?? Bundle.main.object(forInfoDictionaryKey: "RTServer") as? String
        guard let u = s.flatMap(URL.init(string:)), u.host != nil else { fatalError("project.yml 的 RTServer 不是網址") }
        return u
    }()

    static func isOurs(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == server.scheme && url.host == server.host && url.port == server.port
    }
}

/// 一則要在手機上跳的通知（backend/app/inbox.py）
struct AlertItem: Decodable, Equatable {
    var id: String
    var title: String
    var body: String
    var url: String?
    var tag: String?
    var urgent: Bool?
}

struct SyncReply: Decodable {
    var last: String
    var items: [AlertItem]
    var trip: String?       // planned／live／done
    var fast: Bool
}

struct BatchReply: Decodable {
    var accepted: Int
    var dup: Int
}

struct HTTPError: Error { var status: Int }

/// 登入沿用網頁的：網頁登入後的 cookie 由 WebShell 交過來，背景時用同一個登入身分送資料。
struct Server {
    var token: String
    private static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.httpShouldSetCookies = false
        c.waitsForConnectivity = false
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: c)
    }()

    private func run(_ req: URLRequest) async throws -> Data {
        var req = req
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let (data, res) = try await Self.session.data(for: req)
        let code = (res as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(code) else { throw HTTPError(status: code) }
        return data
    }

    func send(_ fixes: [Fix]) async throws -> BatchReply {
        var req = URLRequest(url: Config.server.appendingPathComponent("api/track/batch"), timeoutInterval: 20)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(["points": fixes])
        return try JSONDecoder().decode(BatchReply.self, from: await run(req))
    }

    /// 停在伺服器等最多 25 秒，有通知就立刻回來
    func sync(trip: String?, after: String?) async throws -> SyncReply {
        var c = URLComponents(url: Config.server.appendingPathComponent("api/app/sync"), resolvingAgainstBaseURL: false)!
        c.queryItems = [URLQueryItem(name: "wait", value: "25")]
            + [("trip", trip), ("after", after)].compactMap { k, v in v.map { URLQueryItem(name: k, value: $0) } }
        return try JSONDecoder().decode(SyncReply.self, from: await run(URLRequest(url: c.url!, timeoutInterval: 40)))
    }
}
