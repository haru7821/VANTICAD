#!/usr/bin/env bash
# 프로그램을 실행한다. 처음이면 설치까지 알아서 한다. (macOS / Linux / Git Bash)
#
#   ./scripts/run.sh
#   ./scripts/run.sh --port 9000
#   ./scripts/run.sh --share        # 같은 사무실 다른 PC에서도 접속
#   ./scripts/run.sh --rebuild      # 화면이 옛날 것으로 보일 때
set -euo pipefail

PORT=8000
SHARE=0
REBUILD=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    -p|--port)    PORT="$2"; shift 2 ;;
    -s|--share)   SHARE=1; shift ;;
    -r|--rebuild) REBUILD=1; shift ;;
    -h|--help)    sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "알 수 없는 옵션: $1" >&2; exit 1 ;;
  esac
done

if command -v tput >/dev/null 2>&1 && [[ -t 1 ]]; then
  C=$(tput setaf 6); G=$(tput setaf 2); Y=$(tput setaf 3); R=$(tput setaf 1); D=$(tput setaf 8); N=$(tput sgr0)
else C=""; G=""; Y=""; R=""; D=""; N=""; fi
say()  { echo "${2:-}$1${N}"; }
fail() { say "  X  $1" "$R"; exit 1; }

# git 저장소가 아니어도(압축본을 풀어 쓴 경우) 동작해야 한다.
ROOT=$(git rev-parse --show-toplevel 2>/dev/null || true)
if [[ -z "$ROOT" ]]; then ROOT=$(cd "$(dirname "$0")/.." && pwd); fi
cd "$ROOT"
say "저장소: $ROOT" "$D"

# --- 파이썬 ------------------------------------------------------------------
PY=""
for c in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[[ -n "$PY" ]] || fail "Python 3.11 이상을 찾지 못했습니다. https://www.python.org/downloads/"

VENV_PY="$ROOT/.venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  say $'\n[1/3] 가상환경을 만듭니다... (처음 한 번만)' "$C"
  "$PY" -m venv .venv
fi

if ! "$VENV_PY" -c "import fastapi, shapely, ezdxf, reportlab" >/dev/null 2>&1; then
  say "[1/3] 필요한 라이브러리를 설치합니다... (1~3분, 처음 한 번만)" "$C"
  "$VENV_PY" -m pip install --quiet --upgrade pip
  "$VENV_PY" -m pip install -r backend/requirements.txt || fail "라이브러리 설치에 실패했습니다."
else
  say $'\n[1/3] 라이브러리 준비됨' "$D"
fi

# --- 프런트 ------------------------------------------------------------------
if [[ $REBUILD -eq 1 || ! -f frontend/dist/index.html ]]; then
  command -v npm >/dev/null 2>&1 || fail "Node.js를 찾지 못해 화면을 만들 수 없습니다. https://nodejs.org (LTS)"
  say "[2/3] 화면을 빌드합니다... (1~2분)" "$C"
  ( cd frontend && { [[ -d node_modules ]] || npm ci; } && npm run build ) || fail "화면 빌드에 실패했습니다."
else
  say "[2/3] 화면 준비됨  (다시 빌드하려면 --rebuild)" "$D"
fi

# --- 실행 --------------------------------------------------------------------
BIND=$([[ $SHARE -eq 1 ]] && echo "0.0.0.0" || echo "127.0.0.1")
say $'\n[3/3] 서버를 켭니다.' "$C"
say ""
say "  브라우저에서 열기:  http://localhost:$PORT" "$G"
if [[ $SHARE -eq 1 ]]; then
  IP=$(hostname -I 2>/dev/null | awk '{print $1}' || ipconfig getifaddr en0 2>/dev/null || true)
  [[ -n "${IP:-}" ]] && say "  다른 PC에서:        http://$IP:$PORT" "$G"
  say "  (사내망 전용입니다. 인터넷에 그대로 열지 마세요 — 로그인이 없습니다.)" "$Y"
fi
say ""
say "  끄려면 이 창에서 Ctrl+C" "$D"
say ""

cd backend
exec "$VENV_PY" -m uvicorn app.main:app --host "$BIND" --port "$PORT"
