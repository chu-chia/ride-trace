# 騎跡 iPhone App

一層原生外殼：畫面就是正式機的網頁（改網頁不用重裝 App），網頁做不到的三件事由 App 做。

| 檔案 | 做什麼 |
|---|---|
| `Reporter.swift` | 背景定位、決定多久送一點、什麼時候自動停 |
| `FixQueue.swift` | 沒訊號時點先存在手機，恢復後依時間補傳 |
| `Alerts.swift` | 騎乘中的手機通知（SOS、失聯、落隊…），App 自己跳，不用遠端推播 |
| `WebShell.swift`、`bridge.js` | 放網頁、和網頁溝通；網頁端在 `web/assets/native.js` |
| `Server.swift` | `/api/track/batch` 送點；`/api/app/sync` 拿通知、問行程還在不在 |

採用原生 Swift，不用 Capacitor：App 切到背景後網頁會被 iOS 暫停，這三件事本來就要寫在原生端。

## 安裝到自己的 iPhone

1. 第一次：Xcode → Settings → Accounts 登入 Apple 帳號；iPhone 打開 設定 → 隱私權與安全性 → 開發者模式。
2. 手機接上 Mac、解鎖，跑 `./ios/install.sh`。
3. 第一次打開說「不受信任的開發者」：設定 → 一般 → VPN 與裝置管理 → 點自己的 Apple 帳號 → 信任。

**免費帳號簽的 7 天會過期**，過期就再跑一次第 2 步，登入和還沒送出的點都會留著。Team ID 存在 `Local.xcconfig`，不進版控。

## 什麼時候會停止回報

- 按「停止回報」、登出。
- 行程對你來說結束了（整趟結束、自己先結束、被移出、改成只看）。
- 行程 3 小時都沒開始（省電）。
- **App 被往上滑掉**：iOS 會整個關掉，沒辦法避免。5 分鐘後會跳通知提醒，點了就接著回報。

## 免費帳號做不到的

App 沒開時的推播（要 APNs）、點邀請連結直接開 App、給朋友裝（TestFlight）。要一年 US$99 的開發者帳號，拿到後再加。

## 測試

```bash
cd ios && xcodegen
# 單元測試
xcodebuild -project RideTrace.xcodeproj -scheme RideTrace -destination 'platform=iOS Simulator,name=iPhone 17' test
# 整趟：登入 → 回報 → 切到桌面 → 隊友 SOS → 行程結束；被滑掉 → 提醒 → 接著回報
# 要先在 8790 開一個接臨時 Redis 的 api 和 worker（不要用真資料）。註冊有限流，10 分鐘內跑太多次會 429
xcodebuild -project RideTrace.xcodeproj -scheme E2E -destination 'platform=iOS Simulator,name=iPhone 17' -collect-test-diagnostics never test
```

模擬器連本機：啟動參數 `-RTServer http://localhost:8790`。
