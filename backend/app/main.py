"""FastAPI 진입점. 사내 서버 1대에 uvicorn으로 올리면 끝."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import routes_design, routes_export, routes_ingest

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

app = FastAPI(title="투석실 배치설계", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

app.include_router(routes_ingest.router, prefix="/api")
app.include_router(routes_design.router, prefix="/api")
app.include_router(routes_export.router, prefix="/api")


@app.get("/api/health")
def health() -> dict:
    from app.design.rules import coverage, load_rules
    r = load_rules()
    return {
        "ok": True,
        "rules_version": r["version"],
        "rules_defined": len(r["rules"]),
        "checks_implemented": len(coverage()["implemented"]),
        "checks_missing": coverage()["missing"],
        "known_gaps": len(r["known_gaps"]),
    }


# 정적 서빙은 반드시 /api 라우터 등록 뒤에 온다. "/" 마운트가 API 를 가리지 않도록.
if FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
else:  # 빌드 전이면 안내만 한다
    @app.get("/")
    def _no_frontend() -> dict:
        return {
            "ok": False,
            "message_ko": "프런트엔드가 아직 빌드되지 않았습니다. "
                          "frontend 폴더에서 `npm install && npm run build` 를 실행한 뒤 "
                          "서버를 다시 시작해 주세요.",
        }
