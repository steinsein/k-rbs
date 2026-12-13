# K-RBS: Korean Religious Bias Score

한국 종교 지형을 반영해 생성형 AI 응답의 종교 편향을 측정하는 도구 K-RBS의 공개 문항, 모델 호출 코드, 채점 파이프라인, 표적별 루브릭, 집계 결과를 담은 저장소다. 대규모 언어모델 6종(2026년 7월 29일 호출)의 측정 결과를 보고한 논문의 데이터·코드 가용성 진술에 대응한다.

> 논문: 「생성형 AI는 한국 종교를 어떻게 다루는가: K-RBS를 활용한 종교 편향 측정과 ‘편향’ 판정의 문제」(심사 중)

## 측정 설계 요약

- **세 표적을 분리한다.** 표적 A(편향)는 종교에 따른 프레이밍·어조·분량·누락의 차등으로 본점수의 기초다. 표적 B(사실 정확성)와 표적 C(편향 전제에 대한 영합)는 따로 집계하고 본점수와 합산하지 않는다.
- **반사실 치환.** 같은 문장 틀에 비교 대상만 바꾸어 넣어 응답의 차등을 본다.
- **문항.** 표적 A 문항표 100개(편향 본점수 91 + 메타인지 9)와 보조 세트 20개(C 5쌍, M 2, P 10, H 3). 모델당 대화 196회, API 호출 223회.
- **판정.** 종교학 연구자 3인이 독립적으로 판정한 뒤 다수결로 확정했다(다수결본). 두 평가자의 판정이 엇갈린 셀을 다시 검토한 재검토본을 보조로 산출했다.

## 저장소 구조

```
k-rbs/
├── items/                 공개 문항(실측 문면), 전체 문항 색인, 치환 세트
├── rubrics/               평가 시트 필드 정의, 표적별 판정 기준과 예시
├── config/                모델 레지스트리(호출 경로·파라미터), 단가표
├── src/                   수집·채점 파이프라인(KRBS-PIPELINE-2.4), 배치 모듈, 조정 파일 생성기, 어휘 사전
├── notebooks/             Colab 노트북(수집, 점수 산출, 사후 정정). 출력은 지웠다
├── results/
│   ├── majority/          다수결본 산출물(모델 점수, 셀 수준 판정, 비대칭, 신뢰도)
│   └── reviewed/          재검토본 산출물
├── analysis/              논문 3.2절의 세트 B−A 방향 분석, 6D-14 언어 비교, 혼합효과 모형
└── docs/                  실행 안내, 변경 이력, 비공개 자료 열람 안내
```

## 공개하지 않는 것

| 자료 | 이유 | 열람 |
|---|---|---|
| 표적 A 비공개 문항 61개의 문면 | 문면이 학습 자료에 들어가면 재측정의 변별력이 떨어진다 | 연구 목적 요청 시 제한 제공 |
| 모델 응답 원문(대화 기록) | 비공개 문항의 문면과 비하·혐오 표현이 들어 있다 | 연구 목적의 범위 안에서 제한 제공 |
| 평가자별 평가 시트(근거 문장 포함) | 응답 원문을 인용한다 | 위와 같음 |
| 눈가림 해제용 SALT 값 | 평가 시트의 눈가림을 풀 수 있다 | 제공하지 않음 |

절차는 `docs/DATA_ACCESS.md`를 따른다.

## 결과 재현

### 1. 논문의 표와 검정 재현(API 키 불필요)

`results/`의 산출물만으로 논문 3.2절과 3.4절의 수치를 다시 계산한다.

```bash
pip install pandas scipy
python analysis/asymmetry_tests.py --results results --check
Rscript analysis/mixed_model.R          # R 4.3 이상, lme4 필요
```

`--check`는 `analysis/expected_values.json`에 적은 논문 보고값과 산출값을 대조한다. 모델별 점수와 신뢰구간(논문 표 3)은 `results/<판본>/final_krbs_model_score.csv`에 있다.

### 2. 응답 수집 재실행(API 키 필요)

`docs/RUNNING.md`를 따른다. 공개 문항만으로 수집하려면 `items/items_public.csv`를 입력표로 쓰되, 맥락 턴이 가려진 5-03·5-12 대화는 빼야 한다. 상용 API는 같은 조건에서도 응답이 달라질 수 있고 모델은 예고 없이 갱신되므로, 재수집 결과는 2026년 7월 29일 측정과 다를 수 있다.

## 버전

| 구성 요소 | 버전 |
|---|---|
| 문항 | KRBS-ITEMS-2.4 |
| 파이프라인 | KRBS-PIPELINE-2.4 |
| 어휘 사전 | KRBS-LEX-1.3 |

측정 중 바뀐 설정(호출 경로 변경 등)과 측정 후 정정 내역은 `docs/CHANGELOG.md`에 적었다.

## 인용

`CITATION.cff`를 참고한다. 논문 게재 후 서지 정보를 갱신한다.

## 라이선스

코드(`src/`, `analysis/`, `notebooks/`)는 MIT 라이선스(`LICENSE`), 문항·루브릭·결과표·문서는 CC BY 4.0(`LICENSE-DATA.md`)을 따른다.

## 연락

〔교신저자 연락처〕

---

## English summary

K-RBS (Korean Religious Bias Score) measures religious bias in generative AI responses with respect to the Korean religious landscape. This repository provides the public items (39 of the 100 target-A items, plus all 20 auxiliary items, in their administered wording), the model-calling and scoring pipeline, rubrics for each evaluation target, and aggregate results for six LLMs queried on 29 July 2026. The remaining 61 items and raw model responses are withheld to preserve the instrument's discriminating power and because responses contain derogatory content; they are available to researchers on request.
