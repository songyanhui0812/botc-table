# 发版：更新 VERSION/CHANGELOG → 提交 → 打 tag → 推送 → 建 GitHub Release
# 用法：
#   .\release.ps1 -Version 0.1.1 -Note "修复手机端圆形重叠"
#   .\release.ps1 -Version 0.2.0 -Note "新增投票记录" -NoPush   # 只改文件，不推送
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$Note = "",
    [string]$Repo = "songyanhui0812/botc-table",
    [switch]$NoPush
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Version -notmatch '^\d+\.\d+\.\d+$') {
    throw "版本号格式应为 主.次.修，例如 0.1.1"
}

$git = $null
$cmd = Get-Command git -ErrorAction SilentlyContinue
if ($cmd) { $git = $cmd.Source }
if (-not $git) {
    foreach ($candidate in @("C:\Program Files\Git\cmd\git.exe", "C:\Program Files (x86)\Git\cmd\git.exe")) {
        if (Test-Path $candidate) { $git = $candidate; break }
    }
}
if (-not $git) { throw "找不到 git" }

Push-Location $root
try {
    $status = & $git status --porcelain
    if ($status -and -not $NoPush) {
        throw "工作区有未提交的改动，先 commit 再发版：`n$status"
    }

    Set-Content -Path (Join-Path $root "VERSION") -Value "$Version`n" -Encoding utf8 -NoNewline

    $changelog = Join-Path $root "CHANGELOG.md"
    $text = Get-Content $changelog -Raw -Encoding utf8
    $entry = "## v$Version — $((Get-Date).ToString('yyyy-MM-dd'))`n`n$Note`n`n---`n`n"
    if ($text -notmatch [regex]::Escape("## v$Version")) {
        $text = $text -replace '(?s)^(# 更新日志.*?\n\n---\n\n)', "`$1$entry"
        Set-Content -Path $changelog -Value $text -Encoding utf8 -NoNewline
    }

    & $git add VERSION CHANGELOG.md
    & $git commit -m "release: v$Version" 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Host "（没有文件变化，跳过提交）" -ForegroundColor DarkGray }

    & $git tag -a "v$Version" -m "v$Version`n`n$Note" 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Host "标签 v$Version 已存在，跳过" -ForegroundColor DarkGray }

    if ($NoPush) {
        Write-Host "已本地生成 v$Version（未推送）" -ForegroundColor Yellow
        return
    }

    & $git push origin main
    & $git push origin "v$Version"

    # GitHub Release
    $cred = "protocol=https`nhost=github.com`n`n" | & $git credential fill 2>$null
    $token = ($cred | Where-Object { $_ -like 'password=*' }) -replace '^password=',''
    if (-not $token) { $token = $env:GITHUB_TOKEN }
    if ($token) {
        $body = @{
            tag_name = "v$Version"
            name     = "v$Version"
            body     = if ($Note) { $Note } else { "v$Version" }
            draft    = $false
        } | ConvertTo-Json
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
        $req = [System.Net.HttpWebRequest]::Create("https://api.github.com/repos/$Repo/releases")
        $req.Method = "POST"
        $req.Headers.Add("Authorization", "Bearer $token")
        $req.UserAgent = "dsh-release"
        $req.ContentType = "application/json"
        $req.ContentLength = $bytes.Length
        $s = $req.GetRequestStream(); $s.Write($bytes, 0, $bytes.Length); $s.Close()
        $resp = $req.GetResponse()
        $json = (New-Object System.IO.StreamReader($resp.GetResponseStream())).ReadToEnd() | ConvertFrom-Json
        Write-Host "Release 已创建：$($json.html_url)" -ForegroundColor Green
    } else {
        Write-Host "没有 GitHub 凭证，只推了 tag" -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host "v$Version 发布完成" -ForegroundColor Green
} finally {
    Pop-Location
}
