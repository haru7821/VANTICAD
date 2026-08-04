"""자동배치 + 규칙검증."""
from dataclasses import asdict

from fastapi import APIRouter, Body, HTTPException

from app.design.autolayout import autolayout
from app.design.rules import coverage, load_rules, validate
from app.design.strategy import choose
from app.model.space import SpaceModel

router = APIRouter(tags=["design"])


def _parse(model_json: str) -> SpaceModel:
    """사용자가 올린 프로젝트 JSON을 읽는다. 깨진 파일은 한국어 400으로 돌려준다.

    [불러오기] 버튼은 임의의 파일을 받는다. 손으로 고친 파일이나 스키마가 어긋난
    옛 파일에 영어 스택트레이스 500을 보여주면 안 된다.
    """
    try:
        return SpaceModel.from_json(model_json)
    except Exception as exc:      # noqa: BLE001 — 어떤 파싱 실패든 사용자 메시지로 바꾼다
        raise HTTPException(
            400,
            "프로젝트 파일을 읽지 못했습니다. 이 프로그램에서 저장한 JSON이 맞는지 확인해 주세요. "
            f"(원인: {type(exc).__name__})",
        ) from exc


@router.post("/design/auto")
def design_auto(model_json: str = Body(..., embed=True),
                arrangement: str | None = None,
                use_llm: bool = True) -> dict:
    """자동배치 → 검증. LLM은 전략 파라미터만 고르고 좌표는 만들지 않는다."""
    m = _parse(model_json)

    strategy = None
    if arrangement is None and use_llm:
        strategy = choose(m.brief, m.boundary)

    try:
        # strategy의 arrangement·main_aisle_w_mm·machine_position이 모두 엔진에 전달된다.
        # 사용자에게 보여준 근거문과 실제로 그려진 도면이 어긋나면 안 된다.
        m = autolayout(m, arrangement, strategy=strategy)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    m.violations = validate(m)
    return {
        "model": m.to_json(),
        "violations": [asdict(v) for v in m.violations],
        "strategy": strategy,
        "notes_ko": m.brief.notes,
    }


@router.post("/design/validate")
def design_validate(model_json: str = Body(..., embed=True)) -> dict:
    m = _parse(model_json)
    vs = validate(m)
    return {"violations": [asdict(v) for v in vs], "count": len(vs)}


@router.get("/design/rules")
def design_rules() -> dict:
    """프런트엔드가 규칙명·요구값·출처·확실도를 배지로 보여주기 위해 쓴다."""
    r = load_rules()
    cov = coverage()
    return {
        "version": r["version"],
        "disclaimer": r["disclaimer"],
        "grades": r["grades"],
        # 출처의 국적. grade(권고/참고)와 분리해야 국내 학회지 근거가
        # "해외 참고"로 배지되는 일이 없다.
        "origin_labels": r.get("origin_labels", {}),
        "confidence_levels": r["confidence_levels"],
        "rules": [
            {
                "id": x["id"], "name_ko": x["name_ko"], "category": x["category"],
                "grade": x["grade"], "value_display": x.get("value_display", ""),
                "source_id": x["source_id"], "confidence": x.get("confidence", "unverified"),
                "note": x.get("note", ""),
                "implemented": x["id"] in cov["implemented"],
            }
            for x in r["rules"]
        ],
        "sources": r["sources"],
        "known_gaps": r["known_gaps"],
    }
