<#
.SYNOPSIS
    把本地仓库推送到 GitHub（自动创建远程仓库）。

.DESCRIPTION
    需要 GitHub Personal Access Token（classic 或 fine-grained 均可，
    需要 repo 权限）。脚本会用 API 创建仓库、推送，然后清掉 URL 里的 token。

.EXAMPLE
    .\push_github.ps1 -Token ghp_xxxxxxxx -User yourname

.EXAMPLE
    .\push_github.ps1 -Token ghp_xxxxxxxx -User yourname -Repo jable-tray -Private
#>
param(
    [Parameter(Mandatory = $true)][string]$Token,
    [Parameter(Mandatory = $true)][string]$User,
    [string]$Repo = "JableTrayDownloader",
    [string]$Description = "jable.tv 批量下载器：托盘常驻 + 定时抓取 + 多部并行 + MP4 输出",
    [switch]$Private
)

$ErrorActionPreference = "Stop"
$git = "D:\02-Software\MinGit\cmd\git.exe"
if (-not (Test-Path $git)) { $git = "git" }

$headers = @{
    Authorization          = "Bearer $Token"
    "User-Agent"           = "jable-tray-push"
    Accept                 = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
}

Write-Host "[1/3] 创建远程仓库 $User/$Repo ..."
$body = @{
    name        = $Repo
    description = $Description
    private     = [bool]$Private
    has_issues  = $true
} | ConvertTo-Json

try {
    Invoke-RestMethod -Uri "https://api.github.com/user/repos" -Method Post `
        -Headers $headers -Body $body -ContentType "application/json" | Out-Null
    Write-Host "      仓库已创建"
} catch {
    Write-Host "      创建返回异常（可能已存在），继续推送：$($_.Exception.Message)"
}

Write-Host "[2/3] 配置 remote 并推送 ..."
$authedUrl = "https://${User}:${Token}@github.com/$User/$Repo.git"
& $git remote remove origin 2>$null
& $git remote add origin $authedUrl
& $git branch -M main
& $git push -u origin main
if ($LASTEXITCODE -ne 0) {
    Write-Host "推送失败。请检查：token 是否有 repo 权限、仓库名是否冲突、网络是否可用。" -ForegroundColor Red
    exit 1
}

Write-Host "[3/3] 清理 remote 里的 token（避免明文留在 .git/config）..."
& $git remote set-url origin "https://github.com/$User/$Repo.git"

Write-Host ""
Write-Host "完成：https://github.com/$User/$Repo" -ForegroundColor Green
