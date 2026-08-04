#!/usr/bin/env bash
# 변경사항을 검사·테스트하고 GitHub에 올린다. (macOS / Linux / Git Bash)
#
#   ./scripts/update.sh
#   ./scripts/update.sh -m "fix: correct isolation room area"
#   ./scripts/update.sh --skip-tests -m "docs: update README"
#   ./scripts/update.sh --dry-run
#
# 테스트가 깨지면 커밋하지 않는다.
# CLAUDE.md의 "작동하지 않는 코드는 커밋하지 않는다"를 강제한다.

set -euo pipefail

MESSAGE=""
SKIP_TESTS=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    -m|--message)    MESSAGE="$2"; shift 2 ;;
    -s|--skip-tests) SKIP_TESTS=1; shift ;;
    -n|--dry-run)    DRY_RUN=1; shift ;;
    -h|--help)       sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "알 수 없는 옵션: $1" >&2; exit 1 ;;
  esac
done

if command -v tput >/dev/null 2>&1 && [[ -t 1 ]]; then
  C=$(tput setaf 6); G=$(tput setaf 2); Y=$(tput setaf 3); R=$(tput setaf 1); D=$(tput setaf 8); N=$(tput sgr0)
else
  C=""; G=""; Y=""; R=""; D=""; N=""
fi
say()  { echo "${2:-}$1${N}"; }
fail() { say "  X  $1" "$R"; exit 1; }

# --- 저장소 루트로 이동 ------------------------------------------------------
ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || fail "git 저장소가 아닙니다. 저장소 폴더 안에서 실행하세요."
cd "$ROOT"
say "저장소: $ROOT" "$D"

# --- 변경사항 확인 -----------------------------------------------------------
if [[ -z "$(git status --porcelain)" ]]; then
  say $'\n변경사항이 없습니다. 올릴 것이 없어요.' "$Y"
  exit 0
fi
say $'\n변경된 파일' "$C"
git status --porcelain | sed "s/^/  /"

# --- 테스트 ------------------------------------------------------------------
if [[ $SKIP_TESTS -eq 0 ]]; then
  if   [[ -x .venv/bin/python ]];         then PY=".venv/bin/python"
  elif [[ -x .venv/Scripts/python.exe ]]; then PY=".venv/Scripts/python.exe"
  else PY="python3"; fi

  # 로컬에 테스트 환경이 없으면 실패시키지 않고 건너뛴다.
  # 어차피 GitHub Actions가 푸시할 때마다 같은 테스트를 전부 돌린다.
  if ! "$PY" -c "import pytest, fastapi, shapely, ezdxf" >/dev/null 2>&1; then
    say $'\n로컬 테스트 환경이 없어 건너뜁니다.' "$Y"
    say "  푸시 후 GitHub Actions가 같은 테스트를 전부 실행합니다." "$D"
    say "  로컬에서도 돌리려면 저장소 루트에서 한 번만:" "$D"
    say "    python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt" "$D"
  else
    say $'\n테스트 실행 중...'" ($PY)" "$C"
    ( cd backend && "$ROOT/$PY" -m pytest tests -q ) \
      || fail "테스트가 실패했습니다. 고치고 다시 실행하세요. (문서만 고쳤다면 --skip-tests)"
    say "  테스트 통과" "$G"
  fi
else
  say $'\n테스트 건너뜀 (--skip-tests)' "$Y"
fi

# --- 커밋 메시지 -------------------------------------------------------------
if [[ -z "$MESSAGE" ]]; then
  FILES=$(git status --porcelain | sed 's/^...//')
  PREFIX="chore"
  if   grep -q '^data/rules/'    <<<"$FILES"; then PREFIX="feat"
  elif grep -q '^backend/app/'   <<<"$FILES"; then PREFIX="feat"
  elif grep -q '^frontend/src/'  <<<"$FILES"; then PREFIX="feat"
  elif grep -q '^backend/tests/' <<<"$FILES"; then PREFIX="test"
  elif ! grep -qv '\.md$'        <<<"$FILES"; then PREFIX="docs"
  fi
  COUNT=$(wc -l <<<"$FILES" | tr -d ' ')
  HEAD3=$(head -3 <<<"$FILES" | paste -sd', ' -)
  MESSAGE="$PREFIX: update $HEAD3"
  [[ "$COUNT" -gt 3 ]] && MESSAGE="$MESSAGE (+$((COUNT-3)) more)"
  say $'\n커밋 메시지 자동 생성: '"$MESSAGE" "$D"
fi

if [[ $DRY_RUN -eq 1 ]]; then
  say $'\n[dry-run] 실제로는 아무것도 하지 않았습니다.' "$Y"
  echo "  git add -A"
  echo "  git commit -m \"$MESSAGE\""
  echo "  git push"
  exit 0
fi

# --- 커밋 · 푸시 -------------------------------------------------------------
say $'\n커밋 중...' "$C"
git add -A
git commit -m "$MESSAGE" || fail "커밋에 실패했습니다."

BRANCH=$(git rev-parse --abbrev-ref HEAD)
say "푸시 중... ($BRANCH)" "$C"
if git rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1; then
  git push
else
  git push -u origin "$BRANCH"
fi

REMOTE=$(git remote get-url origin | sed 's/\.git$//')
say $'\n완료.' "$G"
say "  $REMOTE" "$C"
say "  Actions: $REMOTE/actions" "$D"
