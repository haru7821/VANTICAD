"""자동배치 + 규칙검증."""
from dataclasses import asdict

from fastapi import APIRouter, Body

from app.design.autolayout import autolayout
from app.design.rules import coverage, load_rules, validate
from app.design.strategy import choose
from app.model.space import SpaceModel

router = APIRouter(tags=["design"])


@router.post("/design/auto")
def design_auto(model_json: str = Body(..., embed=True),
                arrangement: str | None = None,
                use_llm: bool = True) -> dict:
    """자동배치 → 검증. LLM은 전략 파라미터만 고르고 좌표는 만들지 않는다."""
    m = SpaceModel.from_json(model_json)

    strategy = None
    if arrangement is None and use_llm:
        strategy = choose(m.brief, m.boundary)
        arrangement = strategy["arrangement"]

    m = autolayout(m, arrangement)
    m.violations = validate(m)
    return {
        "model": m.to_json(),
        "violations": [asdict(v) for v in m.violations],
        "strategy": strategy,
        "notes_ko": m.brief.notes,
    }


@router.post("/design/validate")
def design_validate(model_json: str = Body(..., embed=True)) -> dict:
    m = SpaceModel.from_json(model_json)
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
