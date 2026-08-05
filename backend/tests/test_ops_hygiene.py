"""배포 위생 (ROADMAP R0).

기능이 아니라 **안 하면 사고 나는 것**들을 고정한다.
공용 서버에서 디스크가 차거나, 읽기전용 설치 위치에서 앱이 아예 안 뜨는 일.
"""
import importlib
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- import 순수성

def test_importing_the_app_touches_no_filesystem():
    """읽기전용 설치 위치에서도 떠야 한다.

    import만으로 디렉터리를 만들면 패키지 배포·컨테이너에서 앱이 아예 안 뜬다.
    하위 프로세스로 확인한다 — 이 테스트 프로세스는 이미 import한 뒤일 수 있다.
    """
    code = (
        "import pathlib, shutil, sys; sys.path.insert(0, '.');"
        "out = pathlib.Path('..') / 'out';"
        "shutil.rmtree(out, ignore_errors=True);"
        "import app.main;"
        "print('MADE' if out.exists() else 'CLEAN')"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend",
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-500:]
    assert r.stdout.strip().endswith("CLEAN"), r.stdout


def test_out_dir_is_overridable_for_read_only_installs(monkeypatch, tmp_path):
    monkeypatch.setenv("VANTICAD_OUT_DIR", str(tmp_path / "elsewhere"))
    import app.core.config as cfg
    importlib.reload(cfg)
    try:
        assert cfg.OUT_DIR == tmp_path / "elsewhere"
        assert not cfg.OUT_DIR.exists(), "지정만으로 만들면 안 된다"
        assert cfg.ensure_out_dir().is_dir(), "쓰기 직전에는 만들어야 한다"
    finally:
        monkeypatch.delenv("VANTICAD_OUT_DIR", raising=False)
        importlib.reload(cfg)


# ---------------------------------------------------------------- 임시파일 정리

def _stage(dirpath, name, age_sec):
    d = dirpath / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "source.dxf").write_bytes(b"x")
    old = time.time() - age_sec
    import os
    os.utime(d, (old, old))
    return d


def test_old_uploads_are_swept_and_fresh_ones_are_not(tmp_path, monkeypatch):
    """업로드 임시파일이 무한히 쌓이면 공용 서버 디스크가 찬다."""
    from app.api import routes_ingest as ri

    monkeypatch.setattr(ri, "STAGE_DIR", tmp_path / "staged")
    (tmp_path / "staged").mkdir()
    old = _stage(ri.STAGE_DIR, "a" * 32, 48 * 3600)
    fresh = _stage(ri.STAGE_DIR, "b" * 32, 60)

    removed = ri.sweep_staged(ttl_sec=24 * 3600)
    assert removed == 1
    assert not old.exists()
    assert fresh.exists(), "방금 올린 것을 지우면 사용자가 축척 보정을 못 한다"


def test_sweeping_can_be_turned_off(tmp_path, monkeypatch):
    """직접 관리하겠다는 운영자를 막지 않는다."""
    from app.api import routes_ingest as ri

    monkeypatch.setattr(ri, "STAGE_DIR", tmp_path / "staged")
    (tmp_path / "staged").mkdir()
    old = _stage(ri.STAGE_DIR, "c" * 32, 999 * 3600)
    assert ri.sweep_staged(ttl_sec=0) == 0
    assert old.exists()


def test_sweep_ignores_anything_that_is_not_an_upload(tmp_path, monkeypatch):
    """식별자 형식이 아닌 것은 우리 것이 아니다. 건드리지 않는다."""
    from app.api import routes_ingest as ri

    monkeypatch.setattr(ri, "STAGE_DIR", tmp_path / "staged")
    (tmp_path / "staged").mkdir()
    stranger = _stage(ri.STAGE_DIR, "not-an-upload-id", 999 * 3600)
    ri.sweep_staged(ttl_sec=1)
    assert stranger.exists()


def test_sweep_survives_a_directory_it_cannot_read(tmp_path, monkeypatch):
    """정리하다 실패해도 업로드는 계속되어야 한다."""
    from app.api import routes_ingest as ri

    monkeypatch.setattr(ri, "STAGE_DIR", tmp_path / "nonexistent")
    assert ri.sweep_staged(ttl_sec=1) == 0


# ---------------------------------------------------------------- 의존성 분리

def test_runtime_requirements_carry_no_test_tooling():
    """운영 서버에 pytest가 깔리면 안 된다."""
    runtime = (ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8")
    for tool in ("pytest", "httpx"):
        assert tool not in runtime, f"{tool}는 requirements-dev.txt로 가야 한다"


def test_dev_requirements_include_the_runtime_ones():
    dev = (ROOT / "backend" / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in dev
    assert "pytest" in dev


def test_deployment_doc_exists_and_covers_the_dwg_converter():
    """DWG 변환기는 번들하지 않는다(GPL). 그러면 설치법이 적혀 있어야 한다."""
    doc = ROOT / "docs" / "설치와-배포.md"
    assert doc.exists()
    text = doc.read_text(encoding="utf-8")
    for token in ("dwg2dxf", "GPL", "VANTICAD_OUT_DIR", "VANTICAD_STAGED_TTL_SEC"):
        assert token in text, token
