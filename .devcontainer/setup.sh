#!/usr/bin/env bash
# Codespaces 컨테이너를 처음 만들 때 한 번 돈다.
#
# 여기서 미리 깔아두는 이유는 하나다 — 사용자가 창을 열었을 때 기다리지 않게 하려고.
# 실제 실행 경로는 scripts/run.sh 하나뿐이고, 이 스크립트는 그 스크립트가 하는 일을
# 미리 해둘 뿐이다. 두 벌의 설치 로직을 만들지 않는다.
set -euo pipefail

cd "$(dirname "$0")/.."

echo "[1/3] 파이썬 라이브러리 설치"
python -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install -r backend/requirements.txt

echo "[2/3] 화면 빌드"
( cd frontend && npm ci --no-audit --no-fund && npm run build )

echo "[3/3] DWG 변환기 (있으면 설치, 없어도 진행)"
# LibreDWG는 GPL이라 저장소에 번들하지 않는다(이 저장소는 MIT). 컨테이너에
# 설치하는 것은 배포가 아니므로 문제되지 않는다. 배포판에 패키지가 없으면
# 그냥 넘어간다 — 프로그램은 변환기가 없으면 "DXF로 저장해 오세요"를 안내한다.
if sudo apt-get update -qq 2>/dev/null && sudo apt-get install -y -qq libredwg-tools 2>/dev/null; then
  echo "    dwg2dxf: $(command -v dwg2dxf || echo '설치됐지만 PATH에 없음')"
else
  echo "    설치하지 못했습니다. DWG 업로드는 DXF 저장 안내로 대체됩니다."
fi

echo
echo "준비 끝. 창이 열리면 자동으로 서버가 켜집니다."
