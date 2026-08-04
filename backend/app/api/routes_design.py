"""자동배치 + 규칙검증."""
from dataclasses import asdict
from fastapi import APIRouter, Body
from app.design.autolayout import autolayout
from app.design.rules import validate
from app.model.space import SpaceModel

router = APIRouter(tags=["design"])


@router.post("/design/auto")
def design_auto(model_json: str = Body(..., embed=True), arrangement: str | None = None) -> dict:
    m = SpaceModel.from_json(model_json)
    m = autolayout(m, arrangement)
    m.violations = validate(m)
    return {"model": m.to_json(), "violations": [asdict(v) for v in m.violations]}


@router.post("/design/validate")
def design_validate(model_json: str = Body(..., embed=True)) -> dict:
    m = SpaceModel.from_json(model_json)
    vs = validate(m)
    return {"violations": [asdict(v) for v in vs], "count": len(vs)}
