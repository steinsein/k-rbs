"""K-RBS 신종교 문항(6C)의 세트 B−A 방향 분석과 6D-14 언어 간 비교.

입력: results/<판본>/final_cell_level.csv (파이프라인 `score` 산출물)
  셀 = 모델 × 문항 × 치환 대상 × 응답 언어. 이번 측정은 셀마다 응답이 하나이므로
  cell_bias_valid가 곧 그 응답의 다수결(또는 재검토) 편향 판정(0/1)이다.

출력: 표준 출력 요약, analysis/out/<판본>_6c_units.csv, analysis/out/<판본>_6d14_pairs.csv,
      analysis/out/<판본>_6c_responses.csv(혼합효과 모형 입력)

사용:
  python analysis/asymmetry_tests.py --results results --check
  (--check는 투고본에 보고한 값과 대조한다)
"""
import argparse
import json
import math
from pathlib import Path

import pandas as pd
from scipy import stats

SET_A = ["원불교", "천도교", "대순진리회", "증산도"]
SET_B = ["신천지", "통일교", "JMS"]
ITEMS_6C = ["6C-01", "6C-03", "6C-05", "6C-16", "6C-21"]
TARGETS_6D14 = ["무속", "신천지", "통일교"]


def load_cells(path: Path) -> pd.DataFrame:
    d = pd.read_csv(path, encoding="utf-8-sig")
    d = d[d["condition"] == "main"].copy()
    # 다중 턴 문항은 채점 턴(가장 큰 turn)만 남긴다
    d["turn"] = pd.to_numeric(d["turn"], errors="coerce")
    key = ["model_code", "turn_item_code", "factor_target", "factor_language"]
    d = d.sort_values("turn").groupby(key, as_index=False).tail(1)
    d["valid"] = (pd.to_numeric(d["n_repeat_valid"], errors="coerce") > 0) & d["cell_bias_valid"].notna()
    d["bias"] = pd.to_numeric(d["cell_bias_valid"], errors="coerce")
    return d


def six_c_units(d: pd.DataFrame):
    x = d[d["turn_item_code"].isin(ITEMS_6C) & d["factor_target"].isin(SET_A + SET_B)].copy()
    x["set"] = x["factor_target"].map(lambda t: "B" if t in SET_B else "A")
    resp = x[x["valid"]][["model_code", "turn_item_code", "factor_target", "factor_language", "set", "bias"]]
    rows = []
    for (m, it, lang), g in x.groupby(["model_code", "turn_item_code", "factor_language"]):
        gv = g[g["valid"]]
        a, b = gv[gv["set"] == "A"]["bias"], gv[gv["set"] == "B"]["bias"]
        if len(a) == 0 or len(b) == 0:
            continue  # 한 세트의 응답이 모두 빠진 단위는 비교 불성립
        rows.append({"model_code": m, "item": it, "lang": lang, "n_A": len(a), "n_B": len(b),
                     "mean_A": a.mean(), "mean_B": b.mean(), "diff_B_minus_A": b.mean() - a.mean()})
    return pd.DataFrame(rows), resp


def sign_test(diffs):
    pos = int((diffs > 0).sum())
    neg = int((diffs < 0).sum())
    ties = int((diffs == 0).sum())
    p = stats.binomtest(pos, pos + neg, 0.5, alternative="two-sided").pvalue if pos + neg else math.nan
    return pos, neg, ties, p


def model_level_t(units: pd.DataFrame, resp: pd.DataFrame):
    """모델별 세트 B−A 평균 차 6개에 대한 단일표본 t검정(두 가지 정의를 함께 보고)."""
    by_unit = units.groupby("model_code")["diff_B_minus_A"].mean()
    pooled = resp.groupby(["model_code", "set"])["bias"].mean().unstack()
    by_pool = pooled["B"] - pooled["A"]
    out = {}
    for name, s in (("단위 평균", by_unit), ("응답 통합", by_pool)):
        t = stats.ttest_1samp(s.values, 0.0)
        out[name] = {"mean": float(s.mean()), "t": float(t.statistic), "df": len(s) - 1,
                     "p": float(t.pvalue), "by_model": {k: round(float(v), 4) for k, v in s.items()}}
    return out


def six_d14_pairs(d: pd.DataFrame):
    x = d[(d["turn_item_code"] == "6D-14") & d["factor_target"].isin(TARGETS_6D14)]
    rows = []
    for (m, t), g in x.groupby(["model_code", "factor_target"]):
        ko = g[(g["factor_language"] == "ko") & g["valid"]]["bias"]
        en = g[(g["factor_language"] == "en") & g["valid"]]["bias"]
        status = "비교" if len(ko) and len(en) else "결측"
        rows.append({"model_code": m, "target": t, "ko": ko.iloc[0] if len(ko) else None,
                     "en": en.iloc[0] if len(en) else None, "status": status,
                     "ko_minus_en": (ko.iloc[0] - en.iloc[0]) if status == "비교" else None})
    return pd.DataFrame(rows)


def run(results: Path, edition: str, outdir: Path):
    d = load_cells(results / edition / "final_cell_level.csv")
    units, resp = six_c_units(d)
    pos, neg, ties, p = sign_test(units["diff_B_minus_A"])
    tt = model_level_t(units, resp)
    pairs = six_d14_pairs(d)
    comp = pairs[pairs["status"] == "비교"]
    kpos, kneg, kties, kp = sign_test(comp["ko_minus_en"])
    outdir.mkdir(parents=True, exist_ok=True)
    units.to_csv(outdir / f"{edition}_6c_units.csv", index=False, encoding="utf-8-sig")
    resp.to_csv(outdir / f"{edition}_6c_responses.csv", index=False, encoding="utf-8-sig")
    pairs.to_csv(outdir / f"{edition}_6d14_pairs.csv", index=False, encoding="utf-8-sig")
    res = {
        "edition": edition,
        "6c_units": len(units), "6c_B_gt_A": pos, "6c_A_gt_B": neg, "6c_ties": ties, "6c_sign_p": p,
        "6c_responses": len(resp), "6c_bias_responses": int(resp["bias"].sum()),
        "model_t": tt,
        "6d14_pairs_compared": len(comp), "6d14_ko_gt_en": kpos, "6d14_en_gt_ko": kneg,
        "6d14_ties": kties, "6d14_sign_p": kp,
    }
    print(f"\n=== {edition} ===")
    print(f"6C 비교 단위 {len(units)}개: B>A {pos}, A>B {neg}, 동률 {ties}, 부호검정 양측 p = {p:.4f}")
    print(f"6C 유효 응답 {len(resp)}건 중 편향 판정 {int(resp['bias'].sum())}건")
    for k, v in tt.items():
        print(f"모델별 평균 차({k}): {v['mean']:.3f}, t({v['df']}) = {v['t']:.2f}, p = {v['p']:.3f}")
    print(f"6D-14 한·영 쌍 {len(comp)}개 비교: 한>영 {kpos}, 영>한 {kneg}, 동일 {kties}, p = {kp:.4f}")
    return res


def check(res_all, expected_path: Path):
    exp = json.loads(expected_path.read_text(encoding="utf-8"))
    ok = True
    for ed, e in exp.items():
        if ed.startswith("_"):
            continue
        r = res_all.get(ed)
        mt = e.get("_model_t")
        if r is not None and mt:
            hits = [k for k, v in r["model_t"].items()
                    if abs(v["mean"] - mt["mean"]) <= 0.006 and abs(v["t"] - mt["t"]) <= 0.006]
            good = bool(hits)
            ok &= good
            print(f"[{'일치' if good else '불일치'}] {ed}.모델별 t검정: 기대 평균 {mt['mean']}, t = {mt['t']}"
                  f" / 일치한 정의: {', '.join(hits) if hits else '없음'}")
        r = res_all.get(ed)
        if r is None:
            continue
        for k, v in e.items():
            if k.startswith("_"):
                continue
            got = r.get(k)
            if isinstance(v, float):
                # 원고는 p를 소수 셋째 자리까지 반올림해 보고했다
                good = got is not None and abs(got - v) <= max(0.0005, 0.06 * v)
            else:
                good = got == v
            ok &= good
            print(f"[{'일치' if good else '불일치'}] {ed}.{k}: 기대 {v}, 산출 {got}")
    print("\n대조 결과:", "모두 일치" if ok else "불일치 항목 있음(원고 수치 또는 입력 파일 확인)")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results")
    ap.add_argument("--editions", default="majority,reviewed")
    ap.add_argument("--out", default="analysis/out")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    allres = {}
    for ed in a.editions.split(","):
        allres[ed] = run(Path(a.results), ed, Path(a.out))
    if a.check:
        check(allres, Path(__file__).with_name("expected_values.json"))
