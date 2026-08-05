"""실행 경로가 실제로 존재하는지 고정한다 (ROADMAP R0).

이 저장소를 처음 보는 사람이 프로그램을 켤 수 있는 길은 두 개뿐이다.

  1. GitHub Codespaces — 브라우저만으로. `.devcontainer/`가 담당한다.
  2. 내 PC — `scripts/run.ps1` / `scripts/run.sh`.

소개 페이지(`site/`)는 그 두 길을 가리키는 표지판이지 프로그램이 아니다.
링크가 죽거나 포트가 어긋나면 "받았는데 안 켜져요"가 되고, 그건 기능 버그보다 나쁘다.
여기서 막는다.
"""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEVC = ROOT / ".devcontainer"
SITE = ROOT / "site"

REPO_SLUG = "haru7821/VANTICAD"


def _read(p: pathlib.Path) -> str:
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- Codespaces

def test_devcontainer_is_valid_json_without_comments():
    """주석을 허용하는 형식이지만, 도구마다 파서가 다르다. 순수 JSON으로 유지한다."""
    json.loads(_read(DEVC / "devcontainer.json"))


def test_devcontainer_only_runs_scripts_that_exist():
    conf = json.loads(_read(DEVC / "devcontainer.json"))
    commands = [conf.get("onCreateCommand", "")]
    attach = conf.get("postAttachCommand", {})
    commands += list(attach.values()) if isinstance(attach, dict) else [attach]

    referenced = set()
    for cmd in commands:
        referenced |= set(re.findall(r"[\w./-]+\.sh", str(cmd)))
    assert referenced, "컨테이너가 아무것도 실행하지 않는다"
    for rel in referenced:
        assert (ROOT / rel).is_file(), f"{rel} 가 없다"


def test_codespaces_forwards_the_port_the_server_actually_uses():
    conf = json.loads(_read(DEVC / "devcontainer.json"))
    run_sh = _read(ROOT / "scripts" / "run.sh")
    default_port = int(re.search(r"^PORT=(\d+)", run_sh, re.M).group(1))
    assert conf["forwardPorts"] == [default_port]
    assert str(default_port) in conf["portsAttributes"]


def test_the_container_reuses_the_one_run_script():
    """설치·실행 로직을 두 벌 만들면 한쪽만 고쳐지고 다른 쪽이 썩는다."""
    start = _read(DEVC / "start.sh")
    assert "scripts/run.sh" in start
    assert "uvicorn" not in start, "실행 명령을 여기서 다시 쓰지 마라"


def test_the_container_binds_where_forwarded_traffic_can_reach_it():
    assert "--share" in _read(DEVC / "start.sh")


# ---------------------------------------------------------------- 소개 페이지

def test_site_page_exists_and_is_self_contained():
    html = _read(SITE / "index.html")
    assert 'lang="ko"' in html
    # 외부 CSS·JS·폰트를 끌어오지 않는다. 사내망에서 열어도 그대로 보여야 한다.
    assert not re.search(r'<link[^>]+href="https?://', html), "외부 스타일시트 금지"
    assert not re.search(r'<script[^>]+src=', html), "외부 스크립트 금지"


def test_site_page_says_it_is_not_the_program():
    """정적 페이지가 프로그램인 척하면 사용자가 여기서 파일을 올리려 한다."""
    html = _read(SITE / "index.html")
    assert "프로그램 자체가 아닙니다" in html


def test_site_page_launch_links_point_at_this_repository():
    html = _read(SITE / "index.html")
    assert f"https://codespaces.new/{REPO_SLUG}" in html
    for url in re.findall(r"https://github\.com/([\w-]+/[\w-]+)", html):
        assert url == REPO_SLUG, url


def test_site_page_images_are_shipped_by_the_workflow():
    html = _read(SITE / "index.html")
    wf = _read(ROOT / ".github" / "workflows" / "pages.yml")
    for src in re.findall(r'<img[^>]+src="([^"]+)"', html):
        assert not src.startswith("http"), f"외부 이미지 금지: {src}"
        assert src in wf, f"{src} 를 배포 워크플로가 복사하지 않는다"
        assert list(ROOT.rglob(pathlib.Path(src).name)), f"{src} 원본이 저장소에 없다"


def test_site_page_keeps_the_disclaimer():
    """면책 문구는 산출물뿐 아니라 첫 화면에도 있어야 한다 (CLAUDE.md 2.3 / 2.4)."""
    html = _read(SITE / "index.html")
    assert "설계 검토용 참고자료" in html
    assert "법정" in html


# ---------------------------------------------------------------- 안 하기로 한 것

def test_no_single_file_executable_leftovers():
    """단일 실행파일(124 MB)은 접었다. 반쯤 남은 흔적이 다시 자라지 않게 막는다."""
    assert not (ROOT / "backend" / "launcher.py").exists()
    assert not (ROOT / "packaging").exists()
    assert not list(ROOT.glob("*.spec"))
    src = _read(ROOT / "backend" / "app" / "core" / "config.py")
    assert "_MEIPASS" not in src and "frozen" not in src
