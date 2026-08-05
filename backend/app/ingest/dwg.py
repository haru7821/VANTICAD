"""dwg — DWG는 변환기를 거쳐 DXF로 읽는다.

CLAUDE.md §4 (2026-08-05 개정)
------------------------------
DWG 바이너리를 직접 파싱하지 않는다. 검증된 외부 변환기에 맡긴다.
지원 변환기는 둘이고, 설치돼 있는 것을 자동으로 찾는다.

  1. LibreDWG ``dwg2dxf``      — 오픈소스(GPL). 소스 빌드 가능.
  2. ODA File Converter        — 무료 배포. GUI 없이 인자 6개로 배치 변환.

둘 다 없으면 종전처럼 "CAD에서 DXF로 저장해 주세요"라고 한국어로 안내한다.
**추측해서 읽으려 들지 않는다** — 변환에 실패하면 실패했다고 말한다.

왜 바꿨나
---------
국내 병원이 설계사에게서 받아 넘겨주는 파일은 대부분 DWG다.
"DXF로 저장해 오세요"가 도구를 아예 쓰지 못하게 만드는 벽이 되고 있었다.
실제 아카이브 도면 9건을 LibreDWG로 변환해 전부 열리는 것을 확인했다
(docs/09-cad-source-reading-2026-08-05.md).
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from app.core import config

GUIDE_KO = (
    "DWG를 변환할 도구가 서버에 없습니다. CAD에서 DXF로 저장 후 올려주세요. "
    "(AutoCAD: 다른 이름으로 저장 → 파일 형식 'AutoCAD 2013 DXF', "
    "오토캐드 호환 프로그램도 대부분 DXF 내보내기를 지원합니다.)"
)

INSTALL_HINT_KO = (
    "서버에 변환기를 두면 DWG를 그대로 올릴 수 있습니다. "
    "LibreDWG(dwg2dxf)를 PATH에 두거나, ODA File Converter 경로를 "
    "app/core/config.py의 ODA_CONVERTER에 적어주세요."
)

CONVERT_TIMEOUT_SEC = 180   # 변환기 실행 제한시간(초). 설계 치수가 아니다.
_ERR_EXCERPT_CHARS = 200    # 변환기 오류 메시지를 몇 글자까지 사용자에게 보여줄지

# LibreDWG 실행파일 이름 후보. 배포판마다 이름이 조금씩 다르다.
_LIBREDWG_NAMES = ("dwg2dxf", "libredwg-dwg2dxf")


class DwgNotSupported(Exception):
    """DWG를 DXF로 만들지 못했다. message는 한국어 안내 문구."""


def _find_libredwg() -> str | None:
    explicit = getattr(config, "DWG2DXF", None)
    if explicit and Path(explicit).exists():
        return str(explicit)
    for name in _LIBREDWG_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _find_oda() -> str | None:
    conv = config.ODA_CONVERTER
    if conv and Path(conv).exists():
        return str(conv)
    return None


def available_converter() -> tuple[str, str] | None:
    """(종류, 실행경로). 없으면 None."""
    lib = _find_libredwg()
    if lib:
        return ("libredwg", lib)
    oda = _find_oda()
    if oda:
        return ("oda", oda)
    return None


def converter_label(kind: str) -> str:
    return "LibreDWG(dwg2dxf)" if kind == "libredwg" else "ODA File Converter"


def guidance() -> dict:
    """프런트에 그대로 띄울 안내 페이로드."""
    conv = available_converter()
    if conv:
        kind, path = conv
        return {
            "supported": True,
            "message_ko": (f"DWG를 그대로 올리셔도 됩니다. "
                           f"서버에서 {converter_label(kind)}로 DXF로 변환해 읽습니다."),
            "converter": kind,
            "converter_path": path,
        }
    return {
        "supported": False,
        "message_ko": GUIDE_KO,
        "install_hint_ko": INSTALL_HINT_KO,
        "converter": None,
    }


def _run_libredwg(exe: str, src: Path, out_dir: Path) -> Path:
    produced = out_dir / (src.stem + ".dxf")
    proc = subprocess.run([exe, "-o", str(produced), str(src)],
                          capture_output=True, timeout=CONVERT_TIMEOUT_SEC)
    if not produced.exists() or produced.stat().st_size == 0:
        err = (proc.stderr or b"").decode("utf-8", "replace").strip()[:_ERR_EXCERPT_CHARS]
        raise DwgNotSupported(
            f"DWG 변환에 실패했습니다: {src.name} "
            "파일이 손상되었거나 변환기가 지원하지 않는 버전일 수 있습니다. "
            f"CAD에서 DXF로 저장해 올려주세요. (변환기 메시지: {err or '없음'})"
        )
    return produced


def _run_oda(exe: str, src: Path, out_dir: Path) -> Path:
    staging = Path(tempfile.mkdtemp(prefix="dwg_in_"))
    shutil.copy2(src, staging / src.name)
    # ODAFileConverter <in> <out> <ver> <type> <recurse> <audit>
    cmd = [exe, str(staging), str(out_dir), "ACAD2013", "DXF", "0", "1"]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=CONVERT_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise
    except Exception as exc:
        raise DwgNotSupported(
            f"DWG 변환에 실패했습니다: {src.name} (내부오류: {exc}) "
            "CAD에서 DXF로 저장해 올려주세요."
        ) from exc
    produced = out_dir / (src.stem + ".dxf")
    if not produced.exists():
        raise DwgNotSupported(
            f"DWG 변환 결과를 찾지 못했습니다: {src.name} CAD에서 DXF로 저장해 올려주세요.")
    return produced


def convert_to_dxf(dwg_path: str | Path, out_dir: str | Path | None = None) -> Path:
    """DWG를 DXF로 변환해 그 경로를 돌려준다. 변환기가 없으면 안내 예외."""
    src = Path(dwg_path)
    if not src.exists():
        raise DwgNotSupported(f"파일을 찾을 수 없습니다: {src.name}")

    conv = available_converter()
    if conv is None:
        raise DwgNotSupported(GUIDE_KO)
    kind, exe = conv

    out = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="dwg2dxf_"))
    out.mkdir(parents=True, exist_ok=True)

    try:
        if kind == "libredwg":
            return _run_libredwg(exe, src, out)
        return _run_oda(exe, src, out)
    except DwgNotSupported:
        raise
    except subprocess.TimeoutExpired as exc:
        raise DwgNotSupported(
            f"DWG 변환이 {CONVERT_TIMEOUT_SEC}초 안에 끝나지 않았습니다: {src.name} "
            "도면이 매우 크면 CAD에서 직접 DXF로 저장하는 편이 빠릅니다."
        ) from exc
    except Exception as exc:
        raise DwgNotSupported(
            f"DWG 변환 중 오류가 발생했습니다: {src.name} ({exc}) "
            "CAD에서 DXF로 저장해 올려주세요."
        ) from exc


def read_dwg(dwg_path: str | Path, unit_hint: str | None = None,
             name: str | None = None, detect_layout: bool = True):
    """DWG → (변환) → DXF → SpaceModel. dxf_reader와 같은 계약을 돌려준다.

    단위 미상이면 dxf_reader와 똑같이 needs_input 딕셔너리를 돌려준다 —
    DWG라고 해서 단위를 추측하지 않는다.
    """
    from app.ingest.dxf_reader import DxfReadError, read_dxf

    src = Path(dwg_path)
    dxf = convert_to_dxf(src)
    try:
        result = read_dxf(dxf, unit_hint=unit_hint, name=name or src.stem,
                          detect_layout=detect_layout)
    except DxfReadError as exc:
        # 사용자는 DWG를 올렸다. 변환 중간산물의 이름을 보여주면 혼란스럽다.
        raise DxfReadError(str(exc).replace(dxf.name, src.name)) from exc
    if isinstance(result, dict):
        result["source_name"] = src.name
        return result
    result.source_kind = "dwg"
    result.source_name = src.name
    kind, _exe = available_converter() or ("libredwg", "")
    result.scale_note = (f"DWG를 {converter_label(kind)}로 DXF 변환 후 판독. "
                         + (result.scale_note or ""))
    return result
