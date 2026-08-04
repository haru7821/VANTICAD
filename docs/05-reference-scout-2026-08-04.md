# 레퍼런스 조사 기록 — 2026-08-04 (S1', reference-scout)

`data/rules/dialysis_rules_v1.json` v1.0.0 → **v1.1.0** 갱신의 근거 기록.
조사 원칙: **수치를 지어내지 않는다.** 못 찾은 것은 `unverified`로 남기고 그 사실을 적는다.

---

## 1. 요약

| Gap | 상태 | 확인된 값 | 출처 |
|---|---|---|---|
| Fresenius 4008 S classix | `confirmed` | 1,370(H) × 500(W) × 650(D) mm, 86 kg | [FMC 브로슈어](https://freseniusmedicalcare.com/content/dam/fresenius-medical-care/global/en/02_healthcare-professionals/pdf/haemodialysis/Br_4008S_classix_05_14_GB_w.pdf) |
| Fresenius 5008 CorDiax | `confirmed` | 1,620 × 480 × 720 mm (농축액 랙 전개 시 D 860), 125 kg | [FMC 브로슈어](https://d17eythm3w95tp.cloudfront.net/media/481/5008-cordiax-broschuere-01-14-gb-w-rgb.pdf) |
| Fresenius 6008 CAREsystem | `confirmed` | 베이스 **520(W) × 900(D)**, H 1,680, 115 kg | [FMC Technical Data](https://freseniusmedicalcare.com/content/dam/fresenius-medical-care/canada/pdf/6008-CAREsystem-Technical-Data.pdf) |
| Nikkiso DBB-EXA | `confirmed` | 베이스 **510 × 740**, H 1,610, 90 kg | [Nikkiso EU](https://nikkisomedical.eu/fileadmin/downloads/broschueren/Broschueren_Okt_2024/Englisch/NIKKISO_Hemodialysis_System_DBB-EXA_EN.pdf) |
| Nikkiso DBB-07 | `confirmed` | 베이스 **490 × 750**, H 1,460, 95 kg | [Nikkiso](https://nikkisomedical.com/wp-content/uploads/2017/06/NIKKISO_DBB-07_EN_2017-04_ver7pkt4.pdf) |
| Nikkiso DBB-27 / DBB-100NX | `unverified` | 미확인 (제조사 스펙시트 미발견) | — |
| JMS SDS-50 | `estimated` | 1,380 × 440 × 310 mm, 68 kg (유통 카탈로그) | [MedicalExpo](https://www.medicalexpo.com/prod/jms-north-america-corporation/product-106347-1114660.html) |
| 투석 리클라이너 (전개 시) | `confirmed` | 폭 832 / 전개깊이 **1,905** / 등받이 1,232 mm | [Champion 85·86 컷시트](https://www.championchair.com/wp-content/uploads/2020/04/85-86_Series-Recliner-Cut-Sheet.pdf) |
| 병상 1개당 6 ㎡ | `confirmed` **승격** | "병상 1개당 면적 최소 6제곱미터 이상" | [복지부 공문 자원정책 제2021-211](https://www.kha.or.kr/kha_home/notice_list.do?mode=download&articleNo=37715&attachNo=355671) |
| 격리실 1실 이상 | `confirmed` **승격** | "투석할 수 있는 1개 이상의 격리실 설치" | 동일 공문 |
| **스테이션 간 이격 0.8 m** | `estimated` **유지** | ⚠️ 공문 본문에 없음. 언론 1건만 기재 | [bosa](http://www.bosa.co.kr/news/articleView.html?idxno=2204901) |
| 수처리실 정량 기준 (국내) | `unverified` | 공문은 "정수실을 갖추도록" 정성 기재만 | 동일 공문 |
| 손위생 세면대 개수 (국내) | `unverified` | 공문은 "손씻기 시설" 정성 기재만 | 동일 공문 |
| 복도 유효폭 | `confirmed` | **1,200 mm** (양옆 거실 시 1,500) | [서울시 장애인편의시설 설치 매뉴얼](https://www.nld.go.kr/upload/contents02/seoul_menual(2016).pdf) |
| 출입구 통과 유효폭 | `confirmed` | **800 mm** + 전면 유효거리 1,200 mm | 동일 매뉴얼 |
| 인접 침상 간격 2 m | `estimated` (신규) | 2 m 유지 **또는** 물리적 차단막 | [KJICP 25(1):11](https://synapse.koreamed.org/upload/synapsexml/1128kjhaicp/pdf/kjicp-25-011.pdf) |
| 국내 평면도 사례 5건 | `unverified` | **0건** — 병원이 평면도를 공개하지 않음 | — |
| KSN 인증평가 조사표 | 비공개 확정 | 정량 시설 문항 미공개 | — |

---

## 2. 설계에 직접 영향을 준 발견 3가지

### (1) 종전 인공신장기 치수가 크게 과소했다

`dialysis_machine` 플레이스홀더 **400 × 600 mm**는 실제와 맞지 않는다.
확인된 모든 주류 기종의 **베이스** 풋프린트가 480~520 × 650~900 mm였다.
특히 6008(520 × 900)과 5008(농축액 랙 전개 시 깊이 860)은 종전 값의 1.5배다.

→ v1.1.0에서 **520 × 900 (`estimated`, 포락 최대값)** 으로 교체했다.
→ **이 값으로 산출한 과거 배치 결과는 전부 무효다.** 배치 엔진은 이 전제 위에서 다시 검증되어야 한다.

### (2) 국내 인공신장실은 체어가 아니라 **침상** 기반이다

복지부 권고안과 국내 문헌이 일관되게 "**병상** 1개당 면적", "**침상**간 이격거리", "인접한 **침상**"이라는 용어를 쓴다.
실제 사례에서도 시화병원 인공신장센터는 "혈액투석장비(FMC 5008S) 36대"에 "전 병상을 전동침대로 설치"했다고 명시한다
([시화병원](https://www.shhosp.co.kr/group/medical/centerIntro38.do), [신가병원](http://www.singahospital.co.kr/sub/page.php?page_code=info_02)).

→ 면적 규칙이 FGI 체어형 7.43 ㎡가 아니라 국내 6 ㎡/병상인 것과 정합한다.
→ **그런데 `dialysis_bed`(1,000 × 2,100 mm)는 여전히 `planning` 플레이스홀더다.**
   실제 기본 유닛일 가능성이 가장 높은 값이 미확인 상태라는 뜻이며, **현재 규칙집에서 가장 위험한 수치다.**

### (3) 시야 규칙과 실제 체어가 충돌한다

`SIGHTLINE_OBSTRUCTION_HEIGHT`(당시 1,066 mm, 이후 출처 재대조로 1,118 mm로 정정)에 대해 Champion 85 등받이 높이는 1,232 mm(XL 1,257)로 **166 mm 초과**한다.

→ 규칙 note에 "적용 대상은 가구·파티션·수납장이며 투석 체어/침대 자체는 제외"를 명시해 오탐을 막았다.

---

## 3. 배치 유형(gap #4)에 대한 소견

**목표한 국내 평면도 5건을 1건도 확보하지 못했다.** 병원 홈페이지는 인공신장센터를 사진과 장비 목록으로만 소개하고 평면도를 싣지 않는다.
건축 학술 경로(대한건축학회·AURIC·RISS)에서도 인공신장실 배치 유형을 분류한 논문을 찾지 못했다.
가장 근접한 문헌은 「감염 예방을 위한 인공신장실 의료 환경에 대한 고찰 — 근거 기반의 디자인 중심으로」([KCI ART002384385](https://www.kci.go.kr/kciportal/landing/article.kci?arti_id=ART002384385))이나 본문 열람에 실패했다.

→ 따라서 `preferred_arrangement`를 **국내 근거로는 결정할 수 없다.**
   v1.1.0에서 `double_row_facing`으로 바꾼 것은 **통로를 두 열이 공유해 수용 대수를 높인다는 기하학적 이유**일 뿐이며,
   이 사실을 `preferred_arrangement_note`에 명시해 두었다.

---

## 4. 조사 실패 항목과 그 이유

| 항목 | 실패 원인 |
|---|---|
| 2021 권고안 [붙임1] 원문 | KHA 게시판에 HWP(attachNo=355672)로 존재. 바이너리 파싱 불가 |
| law.go.kr 편의증진법 별표1 원문 | 전 경로 접근 차단. 수치는 관공서 매뉴얼로 교차확인했으나 조·호 번호는 2차 출처 기반 |
| 질병관리청 감염관리 지침(제2판) | PDF 본문 파싱 실패. 정량 수치 포함 여부 미확인 |
| Nikkiso DBB-27 / DBB-100NX | 제조사 스펙시트 미발견 |
| 국산 투석기·투석의자 | **과업 전제가 틀렸다.** 대성마리프는 공기압박·림프부종 기기 전문이고, 인성메디칼은 카테터·수액 소모품 업체다. 두 곳 모두 투석기/투석의자를 만들지 않는다. 국내 시장은 수입 기종 중심으로 추정 |

---

## 5. 다음 조사 우선순위

1. **국내 전동 투석침대 실측 치수** — 현재 최우선. 국내 의료기기 유통사(오스템·메디플러스 등) 카탈로그 경로
2. **2021 권고안 [붙임1] HWP 원문** — 확보하면 gap 2건(수처리실·세면대)과 0.8 m 근거가 한 번에 해결된다
3. law.go.kr 원문 대조로 편의증진법 조·호 번호 확정
