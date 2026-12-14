# 知到刷课工具 · Windows 一键安装
# 用法：右键「使用 PowerShell 运行」，或在本目录执行  powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

Write-Host "`n=== 知到刷课工具 · 安装 ===`n" -ForegroundColor Cyan

# 1) 找 Python
$py = $null
foreach ($c in @('python', 'python3', 'py')) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if ($cmd) {
        $v = & $c -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
        if ($v -and [int]$v -ge 310) { $py = $c; break }
    }
}
if (-not $py) {
    Write-Host "没找到 Python 3.10+。请先安装：https://www.python.org/downloads/" -ForegroundColor Red
    exit 1
}
Write-Host "[1/4] Python: $py" -ForegroundColor Green

# 2) 装依赖
Write-Host "[2/4] 安装 zhs ..." -ForegroundColor Green
& $py -m pip install -U zhs
if ($LASTEXITCODE -ne 0) { Write-Host "pip 安装失败，检查网络或换镜像：-i https://pypi.tuna.tsinghua.edu.cn/simple" -ForegroundColor Red; exit 1 }

# 3) 打补丁
Write-Host "[3/4] 给 zhs 打补丁 ..." -ForegroundColor Green
& $py patch_zhs.py

# 4) 初始化
Write-Host "[4/4] 初始化配置 ..." -ForegroundColor Green
if (-not (Test-Path .zhs)) { & $py -m zhs init }

# 收尾：把 max_submit / threshold 调成推荐值
$cfg = Join-Path $PSScriptRoot '.zhs\config.toml'
if (Test-Path $cfg) {
    $t = Get-Content $cfg -Raw -Encoding UTF8
    $t = $t -replace '(?m)^max_submit\s*=\s*\d+', 'max_submit = 3'
    $t = $t -replace '(?m)^threshold\s*=\s*\d+', 'threshold = 100'
    [IO.File]::WriteAllText($cfg, $t, [Text.UTF8Encoding]::new($false))
}

Write-Host "`n=== 装好了 ===" -ForegroundColor Cyan
Write-Host "下一步：  $py zda.py login" -ForegroundColor Yellow
Write-Host "然后：    $py zda.py play" -ForegroundColor Yellow
Write-Host "看作业：  $py zda.py list`n" -ForegroundColor Yellow
