# 一键发布：本地提交 → 打包 → 上传 → 服务器解压重启
# 用法：
#   .\publish.ps1                         # 默认服务器
#   .\publish.ps1 -Server root@1.2.3.4    # 指定服务器
#   .\publish.ps1 -RemoteDir /root/botc-table  # 指定服务器仓库目录
#   .\publish.ps1 -Message "加了抽牌动画"  # systemd 专用；Docker 用面板按钮更新
param(
    [string]$Server = "root@192.144.172.119",
    [string]$Message = "update",
    [string]$RemoteDir = "/opt/botc"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$zip = Join-Path (Split-Path -Parent $root) "botc-table.zip"

$git = $null
$cmd = Get-Command git -ErrorAction SilentlyContinue
if ($cmd) { $git = $cmd.Source }
if (-not $git) {
    foreach ($candidate in @("C:\Program Files\Git\cmd\git.exe", "C:\Program Files (x86)\Git\cmd\git.exe")) {
        if (Test-Path $candidate) { $git = $candidate; break }
    }
}
if (-not $git) { throw "找不到 git，请先安装 Git 或把它加入 PATH" }

Write-Host "==> 1/4 提交本地改动" -ForegroundColor Cyan
Push-Location $root
try {
    & $git add .
    & $git commit -m $Message 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Host "（没有新改动，跳过提交）" -ForegroundColor DarkGray }
} finally {
    Pop-Location
}

Write-Host "==> 2/4 打包" -ForegroundColor Cyan
Push-Location $root
try {
    & $git archive --format=zip -o $zip HEAD
} finally {
    Pop-Location
}
Write-Host "    $zip ($([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB)"

$remoteParent = $RemoteDir.Substring(0, $RemoteDir.LastIndexOf("/"))
$remoteName = $RemoteDir.Substring($RemoteDir.LastIndexOf("/") + 1)
if ([string]::IsNullOrWhiteSpace($remoteParent)) { $remoteParent = "/" }

Write-Host "==> 3/4 上传到 $Server" -ForegroundColor Cyan
scp $zip "${Server}:$remoteParent/botc-table.zip"

Write-Host "==> 4/4 解压并重启服务（$RemoteDir）" -ForegroundColor Cyan
ssh $Server "cd '$remoteParent' && unzip -o -q 'botc-table.zip' -d '$remoteName' && systemctl restart botc && sleep 1 && systemctl is-active botc"

Write-Host ""
Write-Host "发布完成，打开： http://$($Server.Split('@')[1]):8777/host" -ForegroundColor Green
