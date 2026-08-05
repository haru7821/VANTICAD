import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RULES_FILE = ROOT / "data" / "rules" / "dialysis_rules_v1.json"
SAMPLES_DIR = ROOT / "samples"

# --- 산출물 위치 --------------------------------------------------------------
# 설치 위치가 읽기전용일 수 있다(패키지 배포·컨테이너). 그때는 VANTICAD_OUT_DIR로
# 쓸 수 있는 경로를 준다. **import 시점에 디렉터리를 만들지 않는다** — import만으로
# 파일시스템을 건드리면 읽기전용 설치에서 앱이 아예 뜨지 않는다.
OUT_DIR = Path(os.environ.get("VANTICAD_OUT_DIR") or (ROOT / "out"))


def ensure_out_dir() -> Path:
    """산출물 디렉터리를 실제로 쓰기 직전에 만든다."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUT_DIR


# --- 업로드 임시파일 보존 시간 ------------------------------------------------
# 업로드본은 out/staged/<id>/ 에 잠깐 둔다. 지우지 않으면 공용 서버 디스크가 찬다.
# DB도 스케줄러도 두지 않는 제품이라(CLAUDE.md 3절) 새 업로드가 들어올 때
# 오래된 것을 함께 치운다. 설계 치수가 아니라 운영값이다.
STAGED_TTL_SEC = int(os.environ.get("VANTICAD_STAGED_TTL_SEC") or 24 * 60 * 60)

UNIT = "mm"
# --- DWG 변환기 (CLAUDE.md §4, 2026-08-05 개정) -------------------------------
# DWG는 직접 파싱하지 않고 외부 변환기로 DXF를 만들어 읽는다.
# 둘 중 먼저 찾아지는 것을 쓰고, 둘 다 없으면 "DXF로 저장해 주세요"라고 안내한다.
#
#   DWG2DXF       LibreDWG의 dwg2dxf 실행경로. None이면 PATH에서 자동으로 찾는다.
#   ODA_CONVERTER ODA File Converter 실행경로.
#
# 환경변수 DWG2DXF / ODA_CONVERTER 로도 지정할 수 있다.
DWG2DXF = os.environ.get("DWG2DXF") or None
ODA_CONVERTER = os.environ.get("ODA_CONVERTER") or None
