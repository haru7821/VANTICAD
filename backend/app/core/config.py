from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RULES_FILE = ROOT / "data" / "rules" / "dialysis_rules_v1.json"
SAMPLES_DIR = ROOT / "samples"
OUT_DIR = ROOT / "out"
OUT_DIR.mkdir(exist_ok=True)

UNIT = "mm"
ODA_CONVERTER = None  # ODA File Converter 실행 경로. None이면 DWG 업로드 시 안내만.
