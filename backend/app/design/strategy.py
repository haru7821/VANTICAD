"""LLM 배치전략 선택기.

LLM은 좌표를 만들지 않는다. 아래 파라미터만 고른다:
  arrangement · main_aisle_w_mm · machine_position
그리고 그 선택의 근거문(한국어)을 쓴다.

LLM 호출이 실패하거나 이상한 값을 뱉으면 **반드시** 규칙 JSON의 기본값으로 폴백한다.
API 키가 없는 환경(오프라인 사내망, CI)에서도 이 모듈은 항상 동작해야 한다.
"""
from __future__ import annotations

import json
import os

from app.design.rules import defaults, footprint, rule

_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")
_API_URL = "https://api.anthropic.com/v1/messages"
_TIMEOUT_S = 20


def fallback(reason_ko: str = "") -> dict:
    """규칙 JSON 기본값. LLM 없이도 프로그램이 완전히 동작하는 경로다."""
    d = defaults()
    note = f" ({reason_ko})" if reason_ko else ""
    return {
        "arrangement": d["preferred_arrangement"],
        "main_aisle_w_mm": int(d["main_aisle_w_mm"]),
        "machine_position": d.get("machine_position", "headwall"),
        "rationale_ko": f"규칙집의 기본 전략을 사용했습니다.{note}",
        "source": "defaults",
    }


def _prompt(brief, boundary) -> str:
    d = defaults()
    chair = footprint("dialysis_chair")
    machine = footprint("dialysis_machine")
    area_m2 = (boundary.area_mm2() / 1_000_000) if boundary is not None else 0
    bbox = ""
    if boundary is not None and boundary.outline:
        xs = [p[0] for p in boundary.outline]
        ys = [p[1] for p in boundary.outline]
        bbox = f"{max(xs) - min(xs):,} × {max(ys) - min(ys):,} mm"
    return f"""당신은 혈액투석실(인공신장실) 배치설계를 돕는 도구의 파라미터 선택기다.

공간
- 외곽 치수: {bbox}
- 순면적: {area_m2:.1f} ㎡
- 기둥(구멍) 수: {len(boundary.holes) if boundary else 0}

요구조건
- 목표 스테이션 수: {brief.target_station_count}대
- 스테이션 형식: {brief.station_type}
- 격리실: {brief.isolation_room_count}실
- 수처리실 포함: {brief.include_water_treatment}

장비 치수(mm)
- 체어/베드: {chair['w_mm']} × {chair['d_mm']}
- 인공신장기: {machine['w_mm']} × {machine['d_mm']}

선택지
- arrangement: {d['arrangement_options']}
- main_aisle_w_mm: {rule('AISLE_WIDTH_GENERAL')['value_mm']} 이상 {int(d['main_aisle_w_mm']) * 2} 이하의 정수
- machine_position: ["headwall", "side"]

규칙
1. 좌표를 만들지 마라. 위 세 파라미터만 고른다. 좌표는 결정론적 기하 엔진이 찍는다.
2. 근거문은 한국어 3문장 이내. 왜 그 전략이 이 공간에 맞는지만 쓴다.
3. 아래 JSON만 출력한다. 다른 텍스트를 붙이지 마라.

{{"arrangement": "...", "main_aisle_w_mm": 0, "machine_position": "...", "rationale_ko": "..."}}"""


def _validated(raw: dict) -> dict | None:
    """LLM 출력이 허용 범위 안인지 확인한다. 하나라도 어긋나면 폐기한다."""
    d = defaults()
    try:
        arr = str(raw["arrangement"])
        aisle = int(raw["main_aisle_w_mm"])
        mpos = str(raw["machine_position"])
        why = str(raw["rationale_ko"]).strip()
    except (KeyError, TypeError, ValueError):
        return None
    lo = int(rule("AISLE_WIDTH_GENERAL")["value_mm"])
    hi = int(d["main_aisle_w_mm"]) * 2
    if arr not in d["arrangement_options"]:
        return None
    if not (lo <= aisle <= hi):
        return None
    if mpos not in ("headwall", "side"):
        return None
    if not why:
        return None
    return {"arrangement": arr, "main_aisle_w_mm": aisle,
            "machine_position": mpos, "rationale_ko": why, "source": "llm"}


def choose(brief, boundary) -> dict:
    """배치 전략 파라미터를 고른다. 실패 시 항상 fallback()을 돌려준다."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return fallback("API 키가 없어 LLM 전략 선택을 건너뛰었습니다")

    try:
        import httpx
        resp = httpx.post(
            _API_URL,
            headers={"x-api-key": key,
                     "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": _MODEL, "max_tokens": 512,
                  "messages": [{"role": "user", "content": _prompt(brief, boundary)}]},
            timeout=_TIMEOUT_S,
        )
        resp.raise_for_status()
        text = "".join(b.get("text", "") for b in resp.json().get("content", []))
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return fallback("LLM 응답에서 JSON을 찾지 못했습니다")
        out = _validated(json.loads(text[start:end + 1]))
        if out is None:
            return fallback("LLM이 허용 범위를 벗어난 값을 반환했습니다")
        return out
    except Exception as exc:                      # noqa: BLE001 — 어떤 실패도 폴백한다
        return fallback(f"LLM 호출 실패: {type(exc).__name__}")
