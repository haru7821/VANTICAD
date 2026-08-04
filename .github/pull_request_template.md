<!-- 먼저 CONTRIBUTING.md 를 읽어주세요. -->

## 무엇을 왜

## 체크리스트

- [ ] `cd backend && python -m pytest tests -q` 통과
- [ ] 코드에 치수 매직넘버 없음 — 설계 수치는 `rule()` / `footprint()` / `defaults()` 경유
- [ ] 새 수치를 썼다면 `data/rules/dialysis_rules_v1.json`에 `source_id`·`confidence`와 함께 추가
- [ ] 사용자 대면 문구가 전부 한국어
- [ ] 어떤 규칙도 "법적 필수"로 표시하지 않음
- [ ] 배치 엔진을 건드렸다면 `geometry_audit(model) == []` 을 확인하는 테스트 추가
- [ ] 반례 테스트를 넣었음 (깨져야 할 때 깨지는지)

## 실행 출력

<!-- "동작할 것입니다"는 반려됩니다. 실제 실행 결과를 붙여주세요. -->

```
```

## 규칙집을 바꿨다면

- 바뀐 규칙 ID:
- 근거 URL:
- `confidence` 변경:  →
