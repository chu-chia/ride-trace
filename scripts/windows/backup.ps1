# 騎跡：Windows 正式機每天備份一次 Redis（autodeploy.ps1 每分鐘呼叫，今天備份過就馬上結束；說明見 README.md）
#   - BGSAVE 產生 dump.rdb → 複製出來 → redis-check-rdb 檢查沒壞 → 留最近 14 天
#   - 每 7 天用 Tailscale 傳一份到使用者自己的 Mac：這台硬碟壞了也還有。Mac 沒開就隔天再試
# 結果寫 web\backup.json，/api/health 和手機「設定」最下面看得到。
param(
  [string]$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path,
  [string]$Dir = 'C:\ride-trace-deploy\backup',
  [string]$Mac = 'macbook-pro',
  [int]$Keep = 14
)
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force $Dir | Out-Null
$Log = Join-Path (Split-Path $Dir) 'deploy.log'
function Log($m) { Add-Content -Path $Log -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') 備份：$m" -Encoding UTF8 }

$file = Join-Path $Dir "ride-trace-$(Get-Date -Format 'yyyyMMdd').rdb"
if (Test-Path $file) { return }
# 失敗後隔 30 分鐘再試，不要每分鐘重來
$tried = Join-Path $Dir 'last-try.txt'
if ((Test-Path $tried) -and ((Get-Date) - (Get-Item $tried).LastWriteTime).TotalMinutes -lt 30) { return }
Set-Content -Path $tried -Value (Get-Date -Format 'o')

Set-Location $Root
$tmp = "$file.tmp"
$err = ''
# 只取標準輸出：docker compose 的警告走 stderr，混進來會讓數字判斷失敗
function Redis { (docker compose exec -T redis redis-cli @args 2>$null | Out-String).Trim() }
$before = Redis LASTSAVE
if ($before -notmatch '^\d+$') { $err = "Redis 沒有回應 $before".Trim() }
if (-not $err) {
  Start-Sleep 1                       # LASTSAVE 只到秒，確定新的一次時間會變
  Redis BGSAVE | Out-Null
  $done = $false
  for ($i = 0; $i -lt 60; $i++) {
    if ((Redis LASTSAVE) -ne $before) { $done = $true; break }
    Start-Sleep 2
  }
  if (-not $done) { $err = 'BGSAVE 2 分鐘內沒有完成' }
}
if (-not $err) {
  docker compose exec -T redis redis-check-rdb /data/dump.rdb 2>&1 | Out-Null
  if ($LASTEXITCODE) { $err = 'dump.rdb 檢查沒過' }
}
if (-not $err) {
  docker compose cp redis:/data/dump.rdb $tmp 2>&1 | Out-Null
  $want = (docker compose exec -T redis stat -c %s /data/dump.rdb 2>$null | Out-String).Trim()
  if (-not (Test-Path $tmp)) { $err = '複製 dump.rdb 失敗' }
  elseif ("$((Get-Item $tmp).Length)" -ne $want) { $err = "複製出來的大小不對（$((Get-Item $tmp).Length)／$want）" }
}
$bytes = 0
if ($err) {
  Remove-Item -Force -ErrorAction SilentlyContinue $tmp
  Log "失敗：$err"
} else {
  Move-Item -Force $tmp $file
  $bytes = (Get-Item $file).Length
  Get-ChildItem $Dir -Filter 'ride-trace-*.rdb' | Sort-Object Name -Descending | Select-Object -Skip $Keep | Remove-Item -Force
  Log "完成 $(Split-Path $file -Leaf)，$([math]::Round($bytes / 1MB, 1)) MB"
}

# 每 7 天傳一份到 Mac（只走自己的 Tailscale 網路，不經過任何雲端）
$sent = Join-Path $Dir 'last-mac.txt'
if (-not $err -and $Mac -and (-not (Test-Path $sent) -or ((Get-Date) - (Get-Item $sent).LastWriteTime).TotalDays -ge 7)) {
  tailscale file cp $file "${Mac}:" 2>&1 | Out-Null
  if ($LASTEXITCODE) { Log "傳到 $Mac 失敗（可能沒開機），明天再試" }
  else { Set-Content -Path $sent -Value (Get-Date -Format 'o'); Log "已傳一份到 $Mac" }
}

# 狀態檔（UTF-8 無 BOM）。失敗時保留上一次成功的時間
$vf = Join-Path $Root 'web\backup.json'
$old = $null
if (Test-Path $vf) { try { $old = Get-Content $vf -Raw -Encoding UTF8 | ConvertFrom-Json } catch {} }
$now = [DateTimeOffset]::Now.ToUnixTimeMilliseconds()
$info = @{
  ok = -not $err; error = $err
  at = $(if ($err) { $old.at } else { $now })
  bytes = $(if ($err) { $old.bytes } else { $bytes })
  mac = $(if (Test-Path $sent) { ([DateTimeOffset](Get-Item $sent).LastWriteTime).ToUnixTimeMilliseconds() } else { $null })
}
[IO.File]::WriteAllText($vf, ($info | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding $false))
