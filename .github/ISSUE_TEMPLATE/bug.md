---
name: 버그 신고
about: 프로그램이 잘못 동작할 때
title: "[bug] "
labels: ["bug"]
---

## 무엇이 잘못됐나

## 재현 방법

1.
2.
3.

## 입력

- 공간: <!-- 예: 16,000 × 11,000 mm, 기둥 4개 / 또는 업로드한 DXF 설명 -->
- 목표 스테이션 수:
- 스테이션 형식: 체어 / 베드

가능하면 `[프로젝트 저장(JSON)]`으로 받은 파일을 첨부해 주세요.

## 기대한 결과

## 실제 결과

<!-- 배치가 벽을 뚫거나 아이템이 겹쳤다면, 아래를 실행한 출력을 함께 붙여주세요.

cd backend && python -c "
import sys; sys.path.insert(0,'.')
from app.model.space import SpaceModel
from app.design.autolayout import geometry_audit
print(geometry_audit(SpaceModel.from_json(open('내파일.json',encoding='utf-8').read())))
"
-->

## 환경

- OS / 브라우저:
- 규칙집 버전: <!-- /api/health 의 rules_version -->
