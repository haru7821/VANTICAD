<#
.SYNOPSIS
    프로그램을 실행한다. 처음이면 설치까지 알아서 한다. (Windows PowerShell)

.DESCRIPTION
    저장소 어디에서 실행해도 된다.
      1회차: 가상환경 생성 → 의존성 설치 → 프런트 빌드 → 서버 실행
      2회차부터: 바뀐 것만 하고 바로 실행

.PARAMETER Port
    포트 번호. 기본 8000.

.PARAMETER Rebuild
    프런트를 다시 빌드한다. 화면이 옛날 것으로 보일 때.

.PARAMETER Share
    같은 사무실의 다른 PC에서도 접속할 수 있게 한다(0.0.0.0으로 바인딩).

.EXAMPLE
    .\scripts\run.ps1
.EXAMPLE
    .\scripts\run.ps1 -Share
#>
param(
    [int]$Port = 8000,
    [switch]$Rebuild,
    [switch]$Share
)

$ErrorActionPreference = 'Stop'

function Say($text, $color = 'White') { Write-Host $text -ForegroundColor $color }
function Fail($text) { Say "  X  $text" 'Red'; exit 1 }

# --- 저장소 루트로 이동 ------------------------------------------------------
$root = git rev-parse --show-toplevel 2>$null
if (-not $root) { $root = Split-Path -Parent $PSScriptRoot }
Set-Location $root
Say "저장소: $root" 'DarkGray'

# --- 파이썬 확인 -------------------------------------------------------------
$py = $null
foreach ($cand in @('python', 'py', 'python3')) {
    try {
        $v = & $cand --version 2>&1
        if ($LASTEXITCODE -eq 0 -and "$v" -match '3\.(1[1-9]|[2-9]\d)') { $py = $cand; break }
    } catch { }
}
if (-not $py) {
    Fail @"
Python 3.11 이상을 찾지 못했습니다.
  https://www.python.org/downloads/ 에서 설치하고, 설치 화면에서
  'Add python.exe to PATH'를 반드시 체크하세요. 그다음 PowerShell을 새로 여세요.
"@
}

# --- 가상환경 ----------------------------------------------------------------
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Say "`n[1/3] 가상환경을 만듭니다... (처음 한 번만)" 'Cyan'
    & $py -m venv .venv
    if (-not (Test-Path $venvPy)) { Fail "가상환경 생성에 실패했습니다." }
}

# 의존성이 갖춰졌는지 확인 — 없으면 설치
& $venvPy -c "import fastapi, shapely, ezdxf, reportlab" 2>$null
if ($LASTEXITCODE -ne 0) {
    Say "[1/3] 필요한 라이브러리를 설치합니다... (1~3분, 처음 한 번만)" 'Cyan'
    & $venvPy -m pip install --quiet --upgrade pip
    & $venvPy -m pip install -r backend\requirements.txt
    if ($LASTEXITCODE -ne 0) { Fail "라이브러리 설치에 실패했습니다." }
} else {
    Say "`n[1/3] 라이브러리 준비됨" 'DarkGray'
}

# --- 프런트 빌드 -------------------------------------------------------------
$dist = Join-Path $root "frontend\dist\index.html"
if ($Rebuild -or -not (Test-Path $dist)) {
    $npm = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npm) {
        Fail @"
Node.js를 찾지 못해 화면을 만들 수 없습니다.
  https://nodejs.org 에서 LTS 버전을 설치하고 PowerShell을 새로 여세요.
  (설치 후 이 스크립트를 다시 실행하면 됩니다.)
"@
    }
    Say "[2/3] 화면을 빌드합니다... (1~2분)" 'Cyan'
    Push-Location frontend
    if (-not (Test-Path node_modules)) { npm ci }
    npm run build
    $ok = $LASTEXITCODE
    Pop-Location
    if ($ok -ne 0) { Fail "화면 빌드에 실패했습니다." }
} else {
    Say "[2/3] 화면 준비됨  (다시 빌드하려면 -Rebuild)" 'DarkGray'
}

# --- 실행 --------------------------------------------------------------------
$bind = if ($Share) { "0.0.0.0" } else { "127.0.0.1" }
Say "`n[3/3] 서버를 켭니다." 'Cyan'
Say ""
Say "  브라우저에서 열기:  http://localhost:$Port" 'Green'
if ($Share) {
    $ip = (Get-NetIPAddress -AddressFamily IPv4 |
           Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
           Select-Object -First 1).IPAddress
    if ($ip) { Say "  다른 PC에서:        http://${ip}:$Port" 'Green' }
    Say "  (사내망 전용입니다. 인터넷에 그대로 열지 마세요 — 로그인이 없습니다.)" 'Yellow'
}
Say ""
Say "  끄려면 이 창에서 Ctrl+C" 'DarkGray'
Say ""

Push-Location backend
try {
    & $venvPy -m uvicorn app.main:app --host $bind --port $Port
} finally {
    Pop-Location
}
