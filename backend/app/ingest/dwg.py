"""dwg — DWG는 직접 파싱하지 않는다.

CLAUDE.md 기술스택: DWG는 ODA File Converter로 DXF 변환, 없으면 안내 메시지.
`app.core.config.ODA_CONVERTER`에 실행파일 경로가 설정돼 있으면 변환을 시도하고,
없으면 사용자에게 DXF로 저장해 달라고 한국어로 안내한다.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from app.core import config

GUIDE_KO = (
    "DWG는 직접 읽지 못합니다. CAD에서 DXF로 저장 후 올려주세요. "
    "(AutoCAD: 다른 이름으로 저장 → 파일 형식 'AutoCAD 2013 DXF', "
    "오토캐드 호환 프로그램도 대부분 DXF 내보내기를 지원합니다.)"
)


CONVERT_TIMEOUT_SEC = 120   # 변환기 실행 제한시간(초). 치수가 아니다.


class DwgNotSupported(Exception):
    """DWG 직접 파싱 불가. message는 한국어 안내 문구."""


def guidance() -> dict:
    """프런트에 그대로 띄울 안내 페이로드."""
    return {
        "supported": False,
        "message_ko": GUIDE_KO,
        "converter_configured": bool(config.ODA_CONVERTER),
    }


def convert_to_dxf(dwg_path: str | Path, out_dir: str | Path | None = None) -> Path:
    """ODA File Converter가 설정돼 있을 때만 DWG→DXF 변환. 아니면 안내 예외."""
    conv = config.ODA_CONVERTER
    if not conv or not Path(conv).exists():
        raise DwgNotSupported(GUIDE_KO)

    src = Path(dwg_path)
    if not src.exists():
        raise DwgNotSupported(f"파일을 찾을 수 없습니다: {src.name}")

    out = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="dwg2dxf_"))
    out.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="dwg_in_"))
    shutil.copy2(src, staging / src.name)

    # ODAFileConverter <in> <out> <ver> <type> <recurse> <audit>
    cmd = [str(conv), str(staging), str(out), "ACAD2013", "DXF", "0", "1"]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=CONVERT_TIMEOUT_SEC)
    except Exception as exc:
        raise DwgNotSupported(f"DWG 변환에 실패했습니다. {GUIDE_KO} (내부오류: {exc})") from exc

    produced = out / (src.stem + ".dxf")
    if not produced.exists():
        raise DwgNotSupported(f"DWG 변환 결과를 찾지 못했습니다. {GUIDE_KO}")
    return produced
