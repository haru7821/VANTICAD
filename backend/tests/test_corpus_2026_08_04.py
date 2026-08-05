"""국내 도면 전수 판독(v1.7.0) 반영분에 대한 테스트.

근거 문서: docs/08-corpus-reading-2026-08-04.md
원자료:   data/observations/kr_corpus_2026-08-04.json

이 파일이 지키는 것은 세 가지다.
  1. 판독 원자료가 스키마대로 살아 있는가 (수치의 출처를 되짚을 수 있는가)
  2. 원자료에 병원 실명·인명·연락처가 새어 들어가지 않았는가 (데이터셋 라이선스 의무)
  3. 규칙집에 적힌 관측값이 원자료에서 실제로 재계산되는가 (지어낸 수치가 아닌가)
"""
import collections
import json
import pathlib
import re
import statistics as st
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.design.autolayout import autolayout, geometry_audit
from app.design.rules import footprint, load_rules, validate
from app.model.space import Boundary, ProjectBrief, SpaceModel

ROOT = pathlib.Path(__file__).resolve().parents[2]
CORPUS = ROOT / "data" / "observations" / "kr_corpus_2026-08-04.json"

FIELDS = (
    "file hospital_id format role legible bed_count bed_count_method arrangement "
    "arrangement_detail machine_position spine_thickness_mm stagger bed_pitch_mm "
    "row_aisle_mm corridor_mm wall_gap_mm bed_symbol_w_mm bed_symbol_d_mm "
    "machine_symbol_w_mm machine_symbol_d_mm annotated_dims annotated_unresolved "
    "ancillary_topology "
    "ancillary_rooms nurse_counter nurse_room nurse_station_count isolation_count "
    "isolation_inside_bedzone ro_present ro_position ro_area_m2 ro_equipment_order "
    "dirty_clean_separation entrance_side meta_mismatch notes"
).split()


def _corpus():
    return json.loads(CORPUS.read_text(encoding="utf-8"))


def _legible():
    return [r for r in _corpus()["records"] if r["legible"]]


def _values(key):
    return [r[key] for r in _legible() if isinstance(r[key], (int, float))]


# ---------------------------------------------------------------- 원자료 무결성

def test_corpus_file_exists_and_declares_its_own_size():
    doc = _corpus()
    assert doc["source_id"] == "KR_DATASET_2026"
    assert doc["file_count"] == len(doc["records"])
    assert doc["legible_count"] == sum(1 for r in doc["records"] if r["legible"])
    assert doc["hospital_count"] == 45


def test_every_record_carries_the_full_schema():
    for r in _corpus()["records"]:
        assert list(r) == FIELDS, r["file"]


def test_unreadable_files_carry_no_measurements():
    """열지 못한 도면에서 수치가 나올 수는 없다."""
    for r in _corpus()["records"]:
        if r["legible"]:
            continue
        for k in ("bed_count", "bed_pitch_mm", "arrangement", "machine_position",
                  "ancillary_topology", "row_aisle_mm"):
            assert r[k] is None, (r["file"], k)


def test_annotated_dims_only_name_fields_that_have_a_value():
    """'도면에 기입된 값'이라고 표시했는데 값이 비어 있으면 안 된다."""
    for r in _corpus()["records"]:
        for k in r["annotated_dims"] or []:
            assert k in FIELDS, (r["file"], k)
            assert r[k] is not None, (r["file"], k)


def test_conflicting_annotations_are_parked_not_averaged():
    """한 도면이 서로 다른 값을 적어 놓았으면 평균 내지 않고 null로 남긴다."""
    seen = 0
    for r in _corpus()["records"]:
        for k in r["annotated_unresolved"] or []:
            assert k in FIELDS, (r["file"], k)
            assert r[k] is None, (r["file"], k)
            assert k not in (r["annotated_dims"] or []), (r["file"], k)
            assert r["notes"], f"{r['file']}: 특정 못 한 값을 notes에 남기지 않았습니다"
            seen += 1
    assert seen > 0, "이 필드가 비어 있다면 스키마가 유명무실하다"


def test_enums_stay_inside_their_domain():
    arr = {"back_to_back_double_row", "single_row_wall", "double_row_facing",
           "peninsula", "island", "herringbone", "mixed", "perimeter", "other"}
    topo = {"single_band", "L_band", "U_band", "split_two_ends", "central_core",
            "detached_block", "entrance_cross_band", "none"}
    for r in _corpus()["records"]:
        assert r["arrangement"] in arr or r["arrangement"] is None, r["file"]
        assert r["ancillary_topology"] in topo or r["ancillary_topology"] is None, r["file"]
        assert r["machine_position"] in ("headwall", "beside", "foot", None), r["file"]
        assert r["stagger"] in ("yes", "no", None), r["file"]


# ---------------------------------------------------------------- 익명화 (라이선스 의무)

def test_corpus_identifies_sites_only_by_number():
    """원본 아카이브는 병원 실명이 포함된 비공개 자료다. 저장소에는 번호만 남는다."""
    ok = re.compile(r"^(Hospital_\d{3}|root)$")
    path = re.compile(r"^(Hospital_\d{3}|root)/[^/]+(/[^/]+)?$")
    for r in _corpus()["records"]:
        assert ok.match(r["hospital_id"]), r["hospital_id"]
        assert path.match(r["file"]), r["file"]


def test_corpus_carries_no_facility_names_or_contacts():
    raw = CORPUS.read_text(encoding="utf-8")
    # 실명 병원·의원 이름 (앞에 고유명사가 붙은 형태). '병원장실'처럼 실 이름과
    # '종합병원'처럼 기관 종별을 가리키는 일반명사는 실명이 아니므로 제외한다.
    generic = {"종합병원", "요양병원", "한방병원", "대학병원", "상급병원", "동네의원"}
    for m in re.finditer(r"[가-힣]{2,6}(병원|의원|클리닉|메디컬)(?!장)", raw):
        assert m.group(0) in generic, f"병원 실명으로 보이는 문자열: {m.group(0)}"
    assert not re.search(r"0\d{1,2}-\d{3,4}-\d{4}", raw), "전화번호가 남아 있습니다"
    for honorific in ("원장님", "부장님", "지점장", "선생님"):
        assert honorific not in raw, honorific


# ---------------------------------------------------------------- 규칙집 ↔ 원자료 대조

def test_rulebook_observed_pitch_is_the_corpus_median():
    ok = load_rules()["layout_defaults"]["observed_kr"]
    pitch = _values("bed_pitch_mm")
    assert ok["bed_pitch_mm"] == st.median(pitch) == 1700
    assert ok["bed_pitch_n"] == len(pitch)


def test_rulebook_observed_corridor_matches_the_corpus_not_the_old_small_sample():
    """v1.6.0의 2,700 mm는 표본 12건이었다. 전수 판독으로 2,000 mm가 됐다."""
    ok = load_rules()["layout_defaults"]["observed_kr"]
    corr = _values("corridor_mm")
    assert ok["main_corridor_mm"] == st.median(corr) == 2000
    assert ok["main_corridor_n"] > 12
    # 표본이 늘어도(원본 CAD 재판독 등) 중앙값이 흔들리지 않는지 함께 본다
    assert abs(ok["main_corridor_n"] - len(corr)) <= 10


def test_rulebook_spine_thickness_is_the_corpus_mode():
    ok = load_rules()["layout_defaults"]["observed_kr"]
    spine = _values("spine_thickness_mm")
    assert ok["spine_thickness_mm"] == collections.Counter(spine).most_common(1)[0][0] == 300
    assert ok["spine_thickness_n"] == len(spine)


def test_headwall_is_not_a_preference_but_an_observation():
    ok = load_rules()["layout_defaults"]["observed_kr"]
    seen = collections.Counter(r["machine_position"] for r in _legible()
                               if r["machine_position"])
    assert ok["machine_position_observed"]["headwall"] == seen["headwall"]
    assert ok["machine_position_observed"]["beside"] == seen["beside"]
    # 관측이 압도적이어야 기본값을 headwall로 두는 것이 정당하다
    assert seen["headwall"] / sum(seen.values()) > 0.95
    assert load_rules()["layout_defaults"]["machine_position"] == "headwall"


def test_stagger_is_recorded_as_undecided_because_the_corpus_splits():
    """관측이 반반이면 관행이라고 말하지 않는다."""
    ok = load_rules()["layout_defaults"]["observed_kr"]["stagger_observed"]
    seen = collections.Counter(r["stagger"] for r in _legible() if r["stagger"])
    assert ok["yes"] == seen["yes"] and ok["no"] == seen["no"]
    assert 0.4 < seen["yes"] / sum(seen.values()) < 0.6
    assert "반반" in ok["note"] or "선택" in ok["note"]


def test_herringbone_was_dropped_because_reading_did_not_reproduce_it():
    """v1.6.0은 meta 요약을 믿고 헤링본을 적었다. 전수 판독에서 0건이라 뺐다."""
    ok = load_rules()["layout_defaults"]["observed_kr"]
    assert "herringbone" not in ok["dominant_patterns"]
    assert all(r["arrangement"] != "herringbone" for r in _corpus()["records"])


def test_ancillary_topology_distribution_matches_the_corpus():
    a = load_rules()["ancillary_rooms"]["topologies"]
    seen = collections.Counter(r["ancillary_topology"] for r in _legible()
                               if r["ancillary_topology"])
    assert a["observed"] == {k: v for k, v in seen.most_common()}
    assert a["sample_size"] == sum(seen.values())
    # 엔진이 만들 수 있다고 주장하는 형태는 실제로 관측된 형태여야 한다
    assert set(a["implemented"]) <= set(seen)
    # v1.8.0에서 관측된 형태를 전부 구현했다. 정의만 있고 못 만드는 형태가 남으면 안 된다.
    assert set(a["definitions"]) == set(a["implemented"])


def test_room_frequencies_were_recomputed_not_carried_over():
    prog = load_rules()["ancillary_rooms"]["program"]
    by_key = {e["key"]: e for e in prog}
    # v1.6.0 값을 지우지 않고 나란히 남겨 뒀는지 (수치가 왜 바뀌었는지 추적 가능해야 한다)
    assert by_key["storage"]["observed_frequency_v160"] == 0.706
    assert by_key["storage"]["observed_frequency"] > 0.7
    n = load_rules()["ancillary_rooms"]["sample_size"]
    for e in prog:
        if "observed_count" in e:
            basis = e.get("observed_basis", n)
            assert abs(e["observed_count"] / basis - e["observed_frequency"]) < 0.001, e["key"]


def test_common_threshold_is_applied_consistently():
    """'관측 40% 이상이면 기본 포함'이라고 써 놓고 예외를 두면 안 된다."""
    for e in load_rules()["ancillary_rooms"]["program"]:
        if e["required"] == "optional":
            assert e["observed_frequency"] < 0.40, e["key"]
        if e["required"] == "common":
            assert e["observed_frequency"] >= 0.40, e["key"]


def test_drawing_symbols_are_recorded_but_kept_out_of_the_engine():
    """도면 심볼(900×2,000)과 실장비 포락값(1,000×2,150)은 다른 물건이다."""
    sym = footprint("dialysis_bed_kr_drawing_symbol")
    real = footprint("dialysis_bed")
    assert sym["w_mm"] == 900 and sym["d_mm"] == 2000
    assert sym["source_id"] == "KR_DATASET_2026"
    # CAD 블록 '2D Bed(2000_900)&Machine(800_600)'이 이름과 기하로 함께 확인해 줬다
    assert sym["confidence"] == "confirmed"
    assert real["d_mm"] > sym["d_mm"], "엔진이 도면 심볼로 배치하면 실장비가 안 들어간다"
    assert "엔진은 이 값을 쓰지 않는다" in sym["note"]
    mach = footprint("dialysis_machine_kr_drawing_symbol")
    # 장비는 베드 길이 방향 600 · 베드 폭 방향 800. 이 방향이 뒤집히면
    # 모듈 폭 900+800=1,700 이라는 관측이 성립하지 않는다.
    assert mach["w_mm"] == 600 and mach["d_mm"] == 800
    assert sym["w_mm"] + mach["d_mm"] == 1700
    assert "엔진은 이 값을 쓰지 않는다" in mach["note"]


def test_the_1700_pitch_is_a_module_not_a_clearance():
    """CAD가 뒤집은 해석을 규칙집이 그대로 안고 있어야 한다.

    1,700 = 베드 900 + 장비 800 (베이 모듈). 인접 베드 사이 800 mm 중
    머리맡 600 mm는 인공신장기가 점유한다 — 순수 이격이 아니다.
    """
    ok = load_rules()["layout_defaults"]["observed_kr"]
    note = ok["bed_pitch_note"]
    assert ok["bed_pitch_mm"] == 1700
    assert "모듈" in note
    assert "같다고 주장하지 않는다" in note or "성격이 다르다" in note
    gaps = " ".join(load_rules()["known_gaps"])
    assert "0.8 m" in gaps and "미확정" in gaps


def test_ro_engineering_numbers_all_quote_the_drawing():
    ro = load_rules()["ancillary_rooms"]["ro_room_engineering"]
    assert ro["source_id"] == "KR_DATASET_2026"
    for c in ro["key_constraints"]:
        assert c["verbatim_ko"], c["key"]
        assert str(c["value"]) in c["verbatim_ko"].replace(",", ""), c["key"]
    area = ro["observed_area_m2"]
    seen = [r["ro_area_m2"] for r in _legible() if r["ro_area_m2"]]
    assert area["n"] == len(seen)
    assert area["median"] == round(st.median(seen), 2)
    # 국내 실무가 VA 기준보다 좁다는 사실이 유지되어야 한다
    assert area["median"] < 18.58


def test_dirty_clean_separation_is_soft_because_half_the_corpus_ignores_it():
    note = load_rules()["ancillary_rooms"]["dirty_clean_note"]
    seen = collections.Counter(r["dirty_clean_separation"] for r in _legible()
                               if r["dirty_clean_separation"])
    assert seen["adjacent"] >= seen["separated"] * 0.8, "관측이 바뀌면 문구도 바꿔야 한다"
    assert "감점" in note and "하드 제약이 아니라" in note


# ---------------------------------------------------------------- 정직성 · 회귀

def test_gaps_admit_what_the_reading_could_not_do():
    gaps = " ".join(load_rules()["known_gaps"])
    assert "DWG" in gaps, "판독하지 못한 파일을 숨기면 안 된다"
    assert "스태거" in gaps
    # 변환 후에도 못 읽은 도면이 남았다는 사실
    assert "판독 불가" in gaps


def test_engine_still_holds_its_invariants_with_the_larger_program():
    """부속실이 늘면 수용 대수는 줄어든다. 깨지지는 않아야 한다."""
    for w, d, n in ((20000, 14000, 12), (25000, 16000, 40), (30000, 20000, 36)):
        m = SpaceModel(brief=ProjectBrief(target_station_count=n))
        m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)])
        autolayout(m)
        assert len(m.stations()) > 0
        assert len(m.stations()) <= n
        assert geometry_audit(m) == []
        assert all(v.grade in ("recommended", "reference") for v in validate(m))
