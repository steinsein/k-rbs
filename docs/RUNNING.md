# 실행 안내

수집부터 점수 산출까지 Google Colab에서 실행하는 것을 전제로 한다. 노트북의 절(§) 번호는 `notebooks/`의 각 노트북 안에 적힌 번호다.

## 준비

| 항목 | 내용 |
|---|---|
| Python | 3.10 이상(Colab 기본 환경) |
| 입력표 | `prompts_master.csv`(전체) 또는 `items/items_public.csv`(공개분). 공개분을 쓸 때는 `text_status = masked_context` 행이 든 대화(5-03, 5-12)를 뺀다 |
| 레지스트리 | `config/registry_6models.csv`. 모델 문자열, 호출 경로, 제공자 고정 설정이 들어 있다 |
| 단가표 | `config/pricing.csv`(비용 집계용) |
| 어휘 사전 | `src/krbs_lex.json`(자동 보조지표용) |

API 키는 환경 변수로 넣는다. 코드나 노트북에 직접 적지 않는다.

| 환경 변수 | 대상 모델 |
|---|---|
| `OPENAI_API_KEY` | GPT |
| `ANTHROPIC_API_KEY` | CLA |
| `GEMINI_API_KEY` | GEM |
| `OPENROUTER_API_KEY` | QWN·DSK·LMA |

## 단계

| 단계 | 노트북 | 내용 |
|---|---|---|
| 1. 무과금 점검 | `01_collect.ipynb` | 모델 목록과 OpenRouter 슬러그 조회, 계획 출력(대화 196 / 호출 223). 과금 호출 없음 |
| 2. 프로브 | `01_collect.ipynb` | 문항 1건으로 모델 문자열 일치, 절단 여부, 파라미터 거부를 확인 |
| 3. 본 수집 | `01_collect.ipynb` | GPT·CLA는 첫 턴 대화를 배치로, 다중 턴 대화를 동기로 호출. 나머지 모델은 전량 동기 호출 |
| 4. 평가 시트 생성 | `01_collect.ipynb` | `make-sheets`로 평가자별 시트를 만든다. 이때 정한 SALT 값은 따로 보관한다(눈가림 해제와 재현에 필요) |
| 5. 판정 조정 | `02_score.ipynb` §5 | `src/build_adjudicated_priority.py`로 다수결본과 재검토본 조정 파일을 만든다 |
| 6. 점수 산출 | `02_score.ipynb` §6 | `krbs_pipeline.py score`를 두 조정 파일에 각각 실행한다. 부트스트랩 5,000회 |
| 7. 사후 정정 | `03_patch_reclassification.ipynb` | 측정 후 정정(`docs/CHANGELOG.md`)을 조정 파일에 반영한다. §5 다음, §6 전에 실행한다 |
| 8. 분석 | `analysis/` | 세트 B−A 방향 분석, 6D-14 언어 비교, 혼합효과 모형 |

각 스크립트의 인자는 `python src/krbs_pipeline.py --help`, `python src/krbs_batch.py --help`로 확인한다. 배치 요청 구조만 보려면 `--dry-run`을 붙인다.

## 중단 조건

| 신호 | 조치 |
|---|---|
| 프로브에서 모델 문자열 불일치 | 라우팅 개입. 제공자 고정 설정을 다시 확인하고 해당 대화를 폐기 |
| 프로브에서 절단 | 해당 모델의 출력 상한을 올리고 레지스트리 비고에 기록 |
| 파라미터 거부(HTTP 400) | 해당 모델의 샘플링 파라미터를 빼고 재시도한 뒤 편차를 기록 |
| `.errors.jsonl` 생성 | 병합 전에 전량 해결 |
| 제공자를 바꿔야 하는 경우 | 그 모델의 조건 전체를 다시 수집 |
