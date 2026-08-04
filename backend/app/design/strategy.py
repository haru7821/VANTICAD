"""LLM 배치전략 선택기.

LLM은 좌표를 만들지 않는다. 아래 파라미터만 고른다.
LLM 호출이 실패하면 반드시 규칙 JSON의 기본값으로 폴백한다.
"""
from app.design.rules import defaults


def choose(brief, boundary) -> dict:
    d = defaults()
    return {
        "arrangement": d["preferred_arrangement"],
        "main_aisle_w_mm": d["main_aisle_w_mm"],
        "rationale_ko": "기본 전략(규칙 JSON 기본값)을 사용했습니다.",
    }
# TODO(Claude Code): Claude API 호출로 arrangement 후보 중 최적안 선택 + 근거문 생성
