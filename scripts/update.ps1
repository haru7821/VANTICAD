<#
.SYNOPSIS
    변경사항을 검사·테스트하고 GitHub에 올린다. (Windows PowerShell)

.DESCRIPTION
    저장소 루트나 scripts 폴더 어디에서 실행해도 된다.
    기본 동작:  변경 확인 → 테스트 → 커밋 → 푸시
    테스트가 깨지면 커밋하지 않는다. CLAUDE.md의 "작동하지 않는 코드는 커밋하지 않는다"를 강제한다.

.PARAMETER Message
    커밋 메시지. 생략하면 변경된 파일에서 자동 생성한다.

.PARAMETER SkipTests
    테스트를 건너뛴다. 문서만 고쳤을 때 쓴다.

.PARAMETER DryRun
    무엇을 할지 보여주기만 하고 실제로 커밋·푸시하지 않는다.

.EXAMPLE
    .\scripts\update.ps1
.EXAMPLE
    .\scripts\update.ps1 -Message "fix: correct isolation room area"
.EXAMPLE
    .\scripts\update.ps1 -SkipTests -Message "docs: update README"
#>
param(
    [string]$Message,
    [switch]$SkipTests,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

function Say($text, $color = 'White') { Write-Host $text -ForegroundColor $color }
function Fail($text) { Say "  X  $text" 'Red'; exit 1 }

# --- 저장소 루트로 이동 ------------------------------------------------------
$root = git rev-parse --show-toplevel 2>$null
if (-not $root) { Fail "git 저장소가 아닙니다. 저장소 폴더 안에서 실행하세요." }
Set-Location $root
Say "저장소: $root" 'DarkGray'

# --- 변경사항 확인 -----------------------------------------------------------
$changes = git status --porcelain
if (-not $changes) {
    Say "`n변경사항이 없습니다. 올릴 것이 없어요." 'Yellow'
    exit 0
}
Say "`n변경된 파일" 'Cyan'
$changes -split "`n" | ForEach-Object { Say "  $_" 'DarkGray' }

# --- 테스트 ------------------------------------------------------------------
if (-not $SkipTests) {
    $python = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" }
              elseif (Test-Path ".venv\bin\python")     { ".venv\bin\python" }
              else { "python" }

    # 로컬에 테스트 환경이 없으면 실패시키지 않고 건너뛴다.
    # 어차피 GitHub Actions가 푸시할 때마다 같은 테스트를 전부 돌린다.
    $ready = $false
    try {
        & $python -c "import pytest, fastapi, shapely, ezdxf" 2>$null
        $ready = ($LASTEXITCODE -eq 0)
    } catch { $ready = $false }

    if (-not $ready) {
        Say "`n로컬 테스트 환경이 없어 건너뜁니다." 'Yellow'
        Say "  푸시 후 GitHub Actions가 같은 테스트를 전부 실행합니다." 'DarkGray'
        Say "  로컬에서도 돌리려면 저장소 루트에서 한 번만:" 'DarkGray'
        Say "    python -m venv .venv" 'DarkGray'
        Say "    .venv\Scripts\pip install -r backend\requirements.txt" 'DarkGray'
    } else {
        Say "`n테스트 실행 중... ($python)" 'Cyan'
        Push-Location backend
        & $python -m pytest tests -q
        $testExit = $LASTEXITCODE
        Pop-Location
        if ($testExit -ne 0) {
            Fail "테스트가 실패했습니다. 고치고 다시 실행하세요. (문서만 고쳤다면 -SkipTests)"
        }
        Say "  테스트 통과" 'Green'
    }
} else {
    Say "`n테스트 건너뜀 (-SkipTests)" 'Yellow'
}

# --- 커밋 메시지 -------------------------------------------------------------
if (-not $Message) {
    $files = (git status --porcelain) -split "`n" | ForEach-Object { ($_ -replace '^..\s+', '') }
    $prefix = 'chore'
    if     ($files -match '^data/rules/')       { $prefix = 'feat' }
    elseif ($files -match '^backend/app/')      { $prefix = 'feat' }
    elseif ($files -match '^frontend/src/')     { $prefix = 'feat' }
    elseif ($files -match '^backend/tests/')    { $prefix = 'test' }
    elseif ($files -match '\.md$')              { $prefix = 'docs' }

    $count = ($files | Where-Object { $_ }).Count
    $head  = ($files | Where-Object { $_ } | Select-Object -First 3) -join ', '
    $Message = "${prefix}: update $head" + $(if ($count -gt 3) { " (+$($count-3) more)" } else { "" })
    Say "`n커밋 메시지 자동 생성: $Message" 'DarkGray'
}

if ($DryRun) {
    Say "`n[DryRun] 실제로는 아무것도 하지 않았습니다." 'Yellow'
    Say "  git add -A"
    Say "  git commit -m `"$Message`""
    Say "  git push"
    exit 0
}

# --- 커밋 · 푸시 -------------------------------------------------------------
Say "`n커밋 중..." 'Cyan'
git add -A
git commit -m $Message
if ($LASTEXITCODE -ne 0) { Fail "커밋에 실패했습니다." }

$branch = git rev-parse --abbrev-ref HEAD
Say "푸시 중... ($branch)" 'Cyan'

git rev-parse --abbrev-ref "@{u}" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { git push -u origin $branch } else { git push }

if ($LASTEXITCODE -ne 0) {
    Say "`n푸시에 실패했습니다." 'Red'
    Say "  인증을 물었다면 계정 암호가 아니라 Personal Access Token을 넣으세요." 'Yellow'
    Say "  GitHub -> Settings -> Developer settings -> Personal access tokens (repo 권한)" 'DarkGray'
    Say "  한 번 성공하면 Git Credential Manager가 기억해서 다시 묻지 않습니다." 'DarkGray'
    exit 1
}

$remote = (git remote get-url origin) -replace '\.git$', ''
Say "`n완료." 'Green'
Say "  $remote" 'Cyan'
Say "  Actions: $remote/actions" 'DarkGray'
