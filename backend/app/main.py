"""FastAPI 진입점. 사내 서버 1대에 uvicorn으로 올리면 끝."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import routes_design, routes_export, routes_ingest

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
