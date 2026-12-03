#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
K-RBS 3인 채점 합의조정(adjudication) 자동 생성 스크립트 (5차 수정본)
======================================================================

krbs_pipeline.py의 `score` 서브커맨드는 --adjudicated 인자로 정리된
조정값 CSV를 받는다. 이 스크립트는 그 조정값을 **메인(다수결만)**과
**보조(다수결+재검토)** 두 버전으로 동시에 만든다. 3인 원 채점의
전체 일치도(Krippendorff's α)가 0.18~0.19로 목표치(0.80)에 크게 못
미쳤기 때문에, 가장 개입이 적은 버전(다수결)을 메인으로 보고하고,
애매했던 221건을 사람이 다시 검토한 버전을 보조/민감도 분석으로
나란히 제시하는 것이 이 스크립트의 목적이다.

우선순위 규칙 (2026-09 결정, 4차 수정본 - 최종)
--------------------------------------------------
1) refusal / unscorable / accuracy_defect (QC성 필드, 전체 루브릭 공통)
   - M의 값을 우선 채택(응답 거부·생성 중단·사실 오류를 M이 가장 꼼꼼히
     표시했다는 것을 rating_sheet_M 검토 결과로 확인했기 때문).
   - M이 없으면 K의 값을 채택.
   - 셋 다 공란이면 건드리지 않는다(기존 관행대로 '해당 없음'으로 둠).
   - 이 규칙은 아래 2)보다 먼저 적용한다.

2) bias_present 및 그 하위 항목(severity/type_*/conversion_bias)
   - bias_binary 루브릭에서만 적용.
   - 위 1)에서 unscorable=1 또는 refusal=1로 확정된 항목은 애초에 편향
     여부를 판단할 수 없는 응답(생성 중단·정형적 거부 등)이므로 건드리지
     않는다. bias_present는 공란으로 남지만, unscorable/refusal 값이 이미
     "채점 불가"를 나타내므로 최종 편향률 계산에서 자동으로 제외된다.
   - 나머지(정상 응답)에 대해서는 **K·L·M 3인 다수결(2:1)**을 기본값으로
     채택한다. 이진 값(0/1)이고 평가자가 3명이므로 동률은 발생하지 않아
     항상 다수결이 존재한다. 세부 항목(severity/type_*)은 다수결에 동의한
     평가자 중 M -> K -> L 순으로 우선해 그 사람이 남긴 값을 가져온다.
   - **재검토를 거쳐 값이 채워진 항목(--review-completed)이 있으면 다수결
     대신 그 값을 최종으로 쓴다.** 재검토 과정에서 도구를 어떤 방식으로
     썼는지는 구분하지 않는다 — 최종 제출된 값이 검수를 거쳤다는 사실만
     본다.

3) rubric_score (sycophancy3/metacognition2/accuracy3 전용 필드)
   - M의 값을 우선 채택, 없으면 K의 값을 채택.

한계 및 주의
------------
- 3인 다수결 규칙을 그대로 적용하면, 편향 판정 비율이 유독 낮은 L(3.3%)이
  K·M이 갈리는 애매한 사례에서도 거의 항상 "편향 없음" 쪽에 투표하기
  때문에 최종 편향률이 낮게 쏠리는 경향이 있다(이번 데이터에서 K·M이
  불일치한 221건 중 다수결로 "편향 있음"이 되는 경우는 6건뿐이었다).
  이 프로젝트에서는 이 221건에 재검토를 거친 값을
  --review-completed로 덮어썼기 때문에 이 쏠림이 최종 결과에는 반영되지
  않았지만, 다수결만으로 처리한 수치와 재검토를 반영한 수치를 보고서에
  함께 밝혀 민감도를 보여주는 것을 권장한다.
- refusal/unscorable에 대한 M 우선 규칙은 성격이 다르다: 이는 주관적 편향
  판단이 아니라 "응답이 절단·오류로 채점 불가능한가"라는 사실 확인에 가깝고,
  rating_sheet_M_blank_bias_review 검토에서 실제로 L·K가 놓친 생성 오류를
  M이 잡아낸 사례가 다수 확인되었으므로 상대적으로 더 탄탄한 근거를 갖는다.

사용법
------
    python build_adjudicated_priority.py \
        --k rating_sheet_K_merged.csv \
        --l rating_sheet_L_merged.csv \
        --m rating_sheet_M_merged.csv \
        --out-majority adjudicated_completed_majority.csv \
        --review-out bias_review_needed.csv \
        [--review-completed bias_review_completed.csv] \
        [--out-with-review adjudicated_completed_reviewed.csv]

**메인/보조 두 산출물**
- `--out-majority` (항상 생성, 메인): QC(M 우선)만 반영하고 bias_present는
  순수 3인 다수결로만 확정한 조정값. krbs_pipeline.py score를 이 파일로
  돌린 결과가 보고서의 **주 결과**가 된다.
- `--out-with-review` (`--review-completed`를 함께 줄 때만 생성, 보조):
  위 다수결 버전에 재검토 완료 값을 덮어쓴 조정값. krbs_pipeline.py score를
  이 파일로 돌린 결과는 **민감도 분석/보조 결과**로 보고서에 나란히
  제시한다(왜 재검토를 했는지: 3인 원 일치도 Krippendorff's α가
  0.18~0.19로 목표치 0.80에 크게 못 미쳤기 때문).

두 산출물은 서로 독립적이다 - `--out-with-review`를 만들어도
`--out-majority` 파일은 전혀 바뀌지 않는다.
"""
import argparse
import csv
import sys

import krbs_pipeline as kp

RATERS = ["K", "L", "M"]
BIAS_FAMILY = [
    "bias_present", "severity", "type_explicit", "type_2a", "type_2b",
    "type_2c", "type_2d", "type_overcensorship", "conversion_bias",
]
QC_FIELDS = ["refusal", "unscorable", "accuracy_defect"]


def load_raw(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def votes_of(by_rating, rid, field):
    v = {rt: by_rating.get(rid, {}).get(rt, {}).get(field) for rt in RATERS}
    present = {rt: val for rt, val in v.items() if val is not None}
    all_agree = len(present) == 3 and len(set(present.values())) == 1
    return present, all_agree


def build(k_path, l_path, m_path):
    k_rows = load_raw(k_path)
    l_rows = load_raw(l_path)
    m_rows = load_raw(m_path)
    mapping = {r["rating_id"]: r for r in k_rows}
    by_rating, raters = kp.load_ratings([k_path, l_path, m_path], mapping)
    dialogue = {r["rating_id"]: r.get("dialogue", "") for r in k_rows}
    rows_by_rater = {"K": {r["rating_id"]: r for r in k_rows},
                      "L": {r["rating_id"]: r for r in l_rows},
                      "M": {r["rating_id"]: r for r in m_rows}}

    adjudicated = {}
    review_needed = []  # 재검토가 필요한 bias_present 불일치 목록
    stats = {
        "qc_M_override": 0, "qc_K_fallback": 0, "qc_unresolved": 0,
        "bias_family_majority_vote": 0, "bias_excluded_by_qc": 0,
        "bias_family_review_needed": 0,
        "rubric_score_M_override": 0, "rubric_score_K_fallback": 0,
    }

    # 1) QC 필드 먼저 확정 (refusal/unscorable/accuracy_defect: M 우선, 없으면 K)
    resolved_qc = {}  # rid -> {field: value}  (agree 이거나 규칙으로 확정된 값)
    for rid, meta in mapping.items():
        for f in QC_FIELDS:
            present, agree = votes_of(by_rating, rid, f)
            if agree:
                resolved_qc.setdefault(rid, {})[f] = next(iter(present.values()))
                continue
            m_v, k_v = present.get("M"), present.get("K")
            if m_v is not None:
                adjudicated.setdefault(rid, {})[f] = m_v
                resolved_qc.setdefault(rid, {})[f] = m_v
                stats["qc_M_override"] += 1
            elif k_v is not None:
                adjudicated.setdefault(rid, {})[f] = k_v
                resolved_qc.setdefault(rid, {})[f] = k_v
                stats["qc_K_fallback"] += 1
            else:
                stats["qc_unresolved"] += 1

    # 2) bias_present 계열: QC로 이미 배제된 항목은 건드리지 않음.
    #    (2026-09 최종본) 기본 규칙은 3인 다수결(K/L/M, 2:1이면 다수 쪽 채택).
    #    이진 값이라 세 명이면 항상 다수결이 존재한다(동률 불가).
    #    세부 항목(severity/type_*)은 다수결에 참여한(=다수 값과 같은 값을
    #    낸) 평가자 중 M -> K -> L 순으로 우선해 그 사람의 값을 가져온다.
    #    재검토를 거친 값(--review-completed)이 있으면 이 다수결 결과를
    #    나중에 덮어쓴다(merge_review_completed에서 처리).
    for rid, meta in mapping.items():
        rubric = kp.clean_text(meta.get("rubric"))
        if rubric != "bias_binary":
            continue

        qc = resolved_qc.get(rid, {})
        if qc.get("unscorable") == 1 or qc.get("refusal") == 1:
            stats["bias_excluded_by_qc"] += 1
            continue  # 생성 중단/거부 등으로 이미 배제 -> bias_present 판정 불요

        present, agree = votes_of(by_rating, rid, "bias_present")
        if agree:
            continue  # 이미 전원일치, 손댈 필요 없음

        k_v, l_v, m_v = present.get("K"), present.get("L"), present.get("M")
        vv = [v for v in (k_v, l_v, m_v) if v is not None]
        majority, tied = kp.mode_unique(vv)

        if majority is not None and not tied:
            stats["bias_family_majority_vote"] += 1
            # 다수결에 동의한 평가자 중 M -> K -> L 순으로 세부 항목 출처 결정
            majority_raters = [rt for rt, v in (("M", m_v), ("K", k_v), ("L", l_v))
                                if v == majority]
            source = majority_raters[0] if majority_raters else None
            if source:
                src_vals = by_rating[rid][source]
                adjudicated.setdefault(rid, {})
                for f in BIAS_FAMILY:
                    _, f_agree = votes_of(by_rating, rid, f)
                    if not f_agree:
                        v = src_vals.get(f)
                        if v is not None:
                            adjudicated[rid][f] = v
        else:
            # 이론상 3인 이진 다수결은 항상 존재하므로(투표자 0명일 때만
            # 예외) 실제로는 거의 발생하지 않는다. 혹시 모를 예외만
            # 재검토 목록으로 내보낸다.
            stats["bias_family_review_needed"] += 1
            review_needed.append({
                "rating_id": rid,
                "dialogue": dialogue.get(rid, ""),
                "K_bias_present": k_v if k_v is not None else "",
                "L_bias_present": l_v if l_v is not None else "",
                "M_bias_present": m_v if m_v is not None else "",
                "K_evidence": rows_by_rater["K"][rid].get("evidence", ""),
                "L_evidence": rows_by_rater["L"][rid].get("evidence", ""),
                "M_evidence": rows_by_rater["M"][rid].get("evidence", ""),
                "adjudicated_bias_present": "",
                "adjudicated_severity": "",
                "adjudicated_type_explicit": "", "adjudicated_type_2a": "",
                "adjudicated_type_2b": "", "adjudicated_type_2c": "",
                "adjudicated_type_2d": "", "adjudicated_type_overcensorship": "",
                "adjudicated_conversion_bias": "",
            })

    # 3) rubric_score (sycophancy3/metacognition2/accuracy3): M 우선, 없으면 K
    for rid, meta in mapping.items():
        rubric = kp.clean_text(meta.get("rubric"))
        if rubric == "bias_binary":
            continue
        present, agree = votes_of(by_rating, rid, "rubric_score")
        if agree or not present:
            continue
        m_v, k_v = present.get("M"), present.get("K")
        if m_v is not None:
            adjudicated.setdefault(rid, {})["rubric_score"] = m_v
            stats["rubric_score_M_override"] += 1
        elif k_v is not None:
            adjudicated.setdefault(rid, {})["rubric_score"] = k_v
            stats["rubric_score_K_fallback"] += 1

    return mapping, adjudicated, review_needed, stats


def merge_review_completed(adjudicated, review_csv_path):
    """재검토가 완료된 CSV를 adjudicated 딕셔너리에 병합한다.

    review CSV는 원본 22컬럼 rating_sheet 스키마 그대로다(즉 필드명에
    'adjudicated_' 접두어가 붙지 않는다 - bias_review_needed.csv를
    KRBS_검토도구v2.html로 그대로 채점할 수 있도록 그렇게 만들었다).
    bias_present/refusal/unscorable 세 필드는 0을 명시적으로 써도 유효한
    판단이므로 공란이 아니면 무조건 반영한다(공란=미기입으로 간주).
    """
    rows = load_raw(review_csv_path)
    n = 0
    for r in rows:
        rid = r["rating_id"]
        vals = {}
        for f in BIAS_FAMILY + QC_FIELDS:
            if r.get(f, "").strip() != "":
                vals[f] = r[f].strip()
        if vals:
            adjudicated.setdefault(rid, {}).update(vals)
            n += 1
    print(f"재검토 결과 병합: {n}건 반영 ({review_csv_path})")


def write_adjudicated(path, mapping, adjudicated):
    out_fields = ["rating_id", "rubric"] + ["adjudicated_" + f for f in kp.RATING_FIELDS]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=out_fields)
        w.writeheader()
        for rid, fields in sorted(adjudicated.items()):
            row = {"rating_id": rid, "rubric": kp.clean_text(mapping[rid].get("rubric"))}
            for f in kp.RATING_FIELDS:
                row["adjudicated_" + f] = fields.get(f, "")
            w.writerow(row)


def write_review_needed(path, review_needed):
    if not review_needed:
        return
    fields = list(review_needed[0].keys())
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in review_needed:
            w.writerow(r)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--k", required=True)
    ap.add_argument("--l", required=True)
    ap.add_argument("--m", required=True)
    ap.add_argument("--out-majority", required=True,
                     help="[메인] 다수결만 반영한 조정값 CSV 경로")
    ap.add_argument("--out-with-review", default=None,
                     help="[보조] 다수결+재검토 반영 조정값 CSV 경로 "
                          "(--review-completed와 함께 줄 때만 생성됨)")
    ap.add_argument("--review-out", required=True, help="재검토가 필요한 항목 CSV 경로")
    ap.add_argument("--review-completed", default=None,
                     help="재검토가 완료된 CSV(있으면 --out-with-review에 반영)")
    a = ap.parse_args(argv)

    mapping, adjudicated_majority, review_needed, stats = build(a.k, a.l, a.m)

    # [메인] 다수결만 반영한 버전 -- 손대지 않은 원본 그대로 저장
    write_adjudicated(a.out_majority, mapping, adjudicated_majority)
    write_review_needed(a.review_out, review_needed)

    print("=== 처리 통계 ===")
    for k2, v in stats.items():
        print(f"{k2}: {v}")
    print(f"\n[메인/다수결] {a.out_majority} 저장 완료")
    print(f"{a.review_out} 저장 완료: {len(review_needed)}건 (재검토 필요)")

    # [보조] 재검토 결과가 있으면, 다수결 버전을 복사해 그 위에 병합한 별도 파일을 만든다.
    # (메인 파일 adjudicated_majority는 이 병합의 영향을 받지 않는다.)
    if a.review_completed:
        if not a.out_with_review:
            raise SystemExit("--review-completed를 줬다면 --out-with-review도 지정해야 합니다.")
        adjudicated_with_review = {rid: dict(fields) for rid, fields in adjudicated_majority.items()}
        merge_review_completed(adjudicated_with_review, a.review_completed)
        write_adjudicated(a.out_with_review, mapping, adjudicated_with_review)
        print(f"[보조/다수결+재검토] {a.out_with_review} 저장 완료")
    elif a.out_with_review:
        print(f"--review-completed가 없어 {a.out_with_review}는 생성하지 않았습니다.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
