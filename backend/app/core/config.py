import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RULES_FILE = ROOT / "data" / "rules" / "dialysis_rules_v1.json"
SAMPLES_DIR = ROOT / "samples"
OUT_DIR = ROOT / "out"
OUT_DIR.mkdir(exist_ok=True)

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
