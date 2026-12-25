# ============================================================================
# AI Diagnostic Platform — 本机镜像重建脚本（Windows PowerShell）
# ============================================================================
#
# 为什么需要这个脚本：直接 `docker compose up -d --build` 在本机有两个坑，都是
#   静默失败，而不是报错：
#     1) HF_CACHE_DIR 未设置时，docker-compose.bge.yml 的 bind 挂载会退化成空，
#        容器起来后 BGE 加载不到模型，日志里出现「使用哈希嵌入兜底」——但容器
#        状态是 healthy，没有任何红灯提示，检索质量却已经掉成词形匹配。
#     2) 从仓库根目录用 `-f deploy/docker-compose.yml` 时 Compose 不加载
#        override 文件，构建出来的镜像里没有 INSTALL_ML，EMBEDDING_PROVIDER
#        退回 auto，同样不报错。
#   这个脚本把两份静默降级都变成显式失败：先校验，再构建，构建后复查 config。
#
# 用法（在仓库任意目录执行均可）：
#   .\deploy\rebuild.ps1                 # 重建 backend + worker + beat + frontend 并重启
#   .\deploy\rebuild.ps1 -Only backend   # 只重建后端
#   .\deploy\rebuild.ps1 -Check          # 只校验配置，不构建（改完 compose 先跑这个）
#
# 参数：
#   -Only    backend | frontend | worker | beat | all（默认 all）
#   -Check   只校验合并后的 compose 配置，不构建、不重启
#   -NoUp     只构建镜像，不重启容器
# ============================================================================

param(
    [ValidateSet("all", "backend", "worker", "beat", "frontend")]
    [string]$Only = "all",
    [switch]$Check,
    [switch]$NoUp
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent $scriptDir

function Fail([string]$message, [string]$hint) {
    Write-Host ""
    Write-Host "[FAIL] $message" -ForegroundColor Red
    if ($hint) { Write-Host "       $hint" -ForegroundColor Yellow }
    Write-Host ""
    exit 1
}

function Step([string]$message) {
    Write-Host ""
    Write-Host ">>> $message" -ForegroundColor Cyan
}

# PowerShell 5.1 的坑：`$ErrorActionPreference = "Stop"` 会把原生命令写到 stderr
# 的内容包装成 NativeCommandError 并**立即终止脚本**。而 `docker compose build`
# 把每一步进度（`Image deploy-backend Building` 等）写到 stderr —— 属于正常输出，
# 于是构建明明成功，脚本却在第 3/4 步报 "镜像构建失败" 退出。
# 原生命令的成败只能看 $LASTEXITCODE，所以这里临时降级 ErrorActionPreference，
# 用完立刻还原，避免把 -Stop 的其它好处一起丢掉。
function Invoke-Native {
    param([scriptblock]$Command)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & $Command } finally { $ErrorActionPreference = $previous }
}

# ── 1. HF_CACHE_DIR 必填 ────────────────────────────────────────────────────
# 不设默认值：用「猜一个目录」代替报错，等于把模型加载失败推给几小时后的检索
# 质量下降。宁可现在退出。
Step "1/4 校验 HF_CACHE_DIR"

if (-not $env:HF_CACHE_DIR) {
    Fail "未设置 HF_CACHE_DIR" @"
本机 BGE 嵌入需要在镜像内只读挂载 HuggingFace 缓存根目录。
请先执行（当前会话）：
  `$env:HF_CACHE_DIR = "`$env:USERPROFILE\.cache\huggingface"
或永久写入用户环境变量：
  [Environment]::SetEnvironmentVariable("HF_CACHE_DIR", "`$env:USERPROFILE\.cache\huggingface", "User")
"@
}

if (-not (Test-Path $env:HF_CACHE_DIR)) {
    Fail "HF_CACHE_DIR 指向的目录不存在：$env:HF_CACHE_DIR" @"
先下载模型（约 1.3GB）：
  `$env:HF_ENDPOINT = "https://hf-mirror.com"
  python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-large-zh-v1.5')"
"@
}

# 只校验目录存在不够 —— 空目录也能挂载成功，容器照样起，只是没有模型。
$modelDir = Join-Path $env:HF_CACHE_DIR "hub\models--BAAI--bge-large-zh-v1.5"
if (-not (Test-Path $modelDir)) {
    Fail "HF 缓存里没有 bge-large-zh-v1.5：$modelDir" @"
EMBEDDING_MODEL 默认是 BAAI/bge-large-zh-v1.5（1024 维）。
若要用别的模型，先设置 `$env:EMBEDDING_MODEL 并把上面的目录名换成对应 models--<org>--<name>。
"@
}
Write-Host "  [OK] $env:HF_CACHE_DIR" -ForegroundColor Green

# ── 2. 必须在 deploy 目录执行 compose（否则 override 不生效）─────────────────
Step "2/4 校验合并后的 compose 配置"

Push-Location $scriptDir
try {
    # `docker compose config` 是纯读操作：既能把两份静默降级暴露出来，又不会
    # 因为「先构建再发现配错」白等十几分钟。
    $configText = & docker compose config 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Fail "docker compose config 失败" $configText
    }

    $problems = @()

    $installMlCount = ([regex]::Matches($configText, 'INSTALL_ML:\s*"true"')).Count
    if ($installMlCount -lt 2) {
        $problems += "INSTALL_ML 未对 backend/worker 同时生效（当前 $installMlCount 处）：override 文件没被加载？请确认在 deploy/ 目录执行"
    }

    if ($configText -notmatch "EMBEDDING_PROVIDER:\s*local") {
        $problems += "EMBEDDING_PROVIDER 不是 local：镜像构建时不会装 sentence-transformers"
    }

    if ($configText -notmatch "HF_HUB_OFFLINE:\s*`"?1`"?") {
        $problems += "HF_HUB_OFFLINE 未设为 1：被墙环境下 transformers 会长时间挂起"
    }

    if ($configText -notmatch [regex]::Escape($env:HF_CACHE_DIR)) {
        $problems += "合并配置里看不到 HF_CACHE_DIR（$env:HF_CACHE_DIR）的挂载源"
    }

    if ($problems.Count -gt 0) {
        Fail "合并后的 compose 配置不符合预期" ($problems -join "`n       ")
    }
    Write-Host "  [OK] INSTALL_ML=true x$installMlCount / EMBEDDING_PROVIDER=local / 缓存已挂载" -ForegroundColor Green

    if ($Check) {
        Write-Host ""
        Write-Host "配置校验通过（-Check 模式，未构建未重启）" -ForegroundColor Green
        return
    }

    # ── 3. 构建 ────────────────────────────────────────────────────────────
    Step "3/4 构建镜像"

    [string[]]$services = switch ($Only) {
        "all" { @("backend", "worker", "beat", "frontend") }
        default { @($Only) }
    }

    Invoke-Native { & docker compose build @services }
    if ($LASTEXITCODE -ne 0) {
        Fail "镜像构建失败（见上方构建日志）"
    }
    Write-Host "  [OK] 构建完成：$($services -join ', ')" -ForegroundColor Green

    if ($NoUp) {
        Write-Host ""
        Write-Host "已构建（-NoUp 模式，容器未重启）" -ForegroundColor Yellow
        return
    }

    # ── 4. 重启 ────────────────────────────────────────────────────────────
    Step "4/4 重启容器"

    Invoke-Native { & docker compose up -d --no-build @services }
    if ($LASTEXITCODE -ne 0) {
        Fail "docker compose up 失败"
    }

    # 后端要按 ORM 建表并加载 BGE，健康检查要等一会儿
    Write-Host "  等待 backend 就绪..." -ForegroundColor Gray
    $deadline = (Get-Date).AddMinutes(3)
    $healthy = $false
    while ((Get-Date) -lt $deadline) {
        $status = & docker inspect --format "{{.State.Health.Status}}" ai-diagnostic-backend 2>$null
        if ($status -eq "healthy") { $healthy = $true; break }
        Start-Sleep -Seconds 5
    }

    if ($healthy) {
        Write-Host "  [OK] backend healthy" -ForegroundColor Green
    } else {
        Write-Host "  [WARN] backend 3 分钟内未变 healthy，请查看：docker logs ai-diagnostic-backend --tail 50" -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host "完成。前端 http://localhost/  后端 http://localhost/api/v1/health" -ForegroundColor Cyan
}
finally {
    Pop-Location
}
