#!/bin/zsh
# 把騎跡裝到自己的 iPhone（免費 Apple 帳號簽的 7 天會過期，過期就再跑一次；資料和登入都會留著）
# 用法：手機接上 Mac（或同一個 Wi-Fi、已配對過），解鎖，然後 ./ios/install.sh
#       ./ios/install.sh --build-only   只打包、不安裝（檢查簽章用）
set -e
cd "$(dirname "$0")"
command -v xcodegen >/dev/null || { echo "缺 xcodegen：brew install xcodegen"; exit 1; }

# 簽章的 Team ID 從鑰匙圈的開發憑證讀，寫進不進版控的 Local.xcconfig
if ! grep -q DEVELOPMENT_TEAM Local.xcconfig 2>/dev/null; then
  team=$(security find-certificate -c "Apple Development" -p | openssl x509 -noout -subject -nameopt multiline | awk -F' = ' '/organizationalUnitName/{print $2}')
  [[ -n "$team" ]] || { echo "找不到開發憑證：打開 Xcode → Settings → Accounts 登入 Apple 帳號，建立 Apple Development 憑證"; exit 1; }
  echo "DEVELOPMENT_TEAM = $team" > Local.xcconfig
fi
xcodegen --quiet

echo "打包中…"
log=$(mktemp)
xcodebuild -project RideTrace.xcodeproj -scheme RideTrace -configuration Release -destination 'generic/platform=iOS' \
  -derivedDataPath build -allowProvisioningUpdates build > "$log" 2>&1 || {
  if grep -qE "No Accounts|No profiles for" "$log"; then
    echo "Xcode 還沒登入 Apple 帳號：打開 Xcode → Settings → Accounts → 左下角 ＋ → Apple Account，登入後再跑一次"
  else
    grep -E "error:" "$log" | sort -u
  fi
  echo "打包失敗，完整記錄：$log"; exit 1
}
app=build/Build/Products/Release-iphoneos/RideTrace.app
until_=$(security cms -D -i "$app/embedded.mobileprovision" 2>/dev/null | plutil -extract ExpirationDate raw -)
echo "打包完成，簽章有效到 $(date -jf '%Y-%m-%dT%H:%M:%SZ' "$until_" '+%Y-%m-%d' 2>/dev/null || echo "$until_")"
[[ "$1" == "--build-only" ]] && exit 0

# 挑第一支連得到的實體 iPhone
list=$(mktemp)
xcrun devicectl list devices --json-output "$list" >/dev/null
id=$(python3 - "$list" <<'PY'
import json, sys
for d in json.load(open(sys.argv[1]))["result"]["devices"]:
    h, c = d["hardwareProperties"], d["connectionProperties"]
    if h.get("deviceType") == "iPhone" and h.get("reality") == "physical" and c.get("pairingState") == "paired" and c.get("tunnelState") != "unavailable":
        print(d["identifier"]); break
PY
)
[[ -n "$id" ]] || { echo "找不到 iPhone：接上線、解鎖、按「信任」，並打開 設定 → 隱私權與安全性 → 開發者模式"; exit 1; }
xcrun devicectl device install app --device "$id" "$app"
echo "裝好了。第一次打開如果說「不受信任的開發者」：設定 → 一般 → VPN 與裝置管理 → 點你的 Apple 帳號 → 信任"
