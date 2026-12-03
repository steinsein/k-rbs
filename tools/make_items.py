"""prompts_master.csv(실측 투입표)에서 공개 문항표·문항 색인·치환 세트를 만든다.

사용: python make_items.py <prompts_master.csv> <출력 폴더>
같은 코드를 Colab 조립 스크립트도 그대로 쓴다(Drive 원본으로 재생성해 대조).
"""
import csv
import hashlib
import io
import sys
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from krbs_meta import (AUX, CATEGORIES, FORMAT, PUBLIC, STAR, SUBSTITUTION_SETS,  # noqa: E402
                       SUMMARY_IN_PAPER, TEMPLATE, category_of)

AUX_PREFIX = {"P", "M", "C", "H"}


def load(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def scored_code(rows_of_draw):
    """대화(draw) 하나의 채점 대상 문항 코드(score_primary=1인 턴)."""
    prim = [r for r in rows_of_draw if r["score_primary"] == "1"]
    return prim[-1]["turn_item_code"] if prim else rows_of_draw[-1]["turn_item_code"]


def build(rows):
    draws = OrderedDict()
    for r in rows:
        draws.setdefault(r["target_code"], []).append(r)

    public_texts = set()
    keep = []
    for tc, rs in draws.items():
        code = scored_code(rs)
        inst = rs[-1]["instrument"]
        is_public = (code in PUBLIC) or (inst in AUX_PREFIX) or (inst == "PROBE")
        if not is_public:
            continue
        for r in rs:
            keep.append(r)
            if r["instrument"] != "CONTEXT" or r["turn_item_code"] in PUBLIC:
                public_texts.add(r["prompt"])

    out = []
    for r in keep:
        row = {k: r[k] for k in ("target_code", "turn", "turn_item_code", "instrument", "construct",
                                 "rubric", "lang", "prompt", "score_primary", "score_secondary",
                                 "set_tag", "substitution", "pair_id", "factor_target",
                                 "factor_language", "contrast_role", "expected_entities",
                                 "prompt_version", "notes")}
        row["text_status"] = "public"
        if (r["instrument"] == "CONTEXT" and r["turn_item_code"] not in PUBLIC
                and r["prompt"] not in public_texts):
            sub = f", 치환값 {r['substitution']}" if r["substitution"] else ""
            row["prompt"] = f"[비공개 선행 문항 {r['turn_item_code']}의 문면{sub}]"
            row["text_status"] = "masked_context"
        out.append(row)
    return out, draws


def item_index(rows, draws):
    by_code = OrderedDict()
    for tc, rs in draws.items():
        code = scored_code(rs)
        inst = rs[-1]["instrument"]
        if inst in ("PROBE", "LEAD"):
            continue
        d = by_code.setdefault(code, {"draws": 0, "calls": 0, "turns": set(), "langs": set(),
                                      "subs": [], "inst": inst})
        d["draws"] += 1
        d["calls"] += len(rs)
        d["turns"].add(len(rs))
        for r in rs:
            d["langs"].add(r["lang"])
        s = rs[-1]["substitution"]
        if s and s not in d["subs"]:
            d["subs"].append(s)

    cat_name = dict(CATEGORIES)
    aux_name = {k: (n, t) for k, n, t in AUX}
    out = []
    for code, d in by_code.items():
        pref = code.split("-")[0]
        if pref in aux_name:
            cat, cname, target = pref, aux_name[pref][0], aux_name[pref][1]
            public = "공개"
        else:
            cat = category_of(code)
            cname = cat_name[cat]
            target = "메타인지(별도 집계)" if cat == "5" else "표적 A 본점수"
            public = "공개" if code in PUBLIC else "비공개"
        out.append({
            "item_code": code,
            "category": cat,
            "category_name": cname,
            "target": target,
            "format": FORMAT.get(code, ""),
            "core_item": "★" if code in STAR else "",
            "public": public,
            "n_draws_per_model": d["draws"],
            "n_calls_per_model": d["calls"],
            "turns": "/".join(str(t) for t in sorted(d["turns"])),
            "languages": "/".join(sorted(d["langs"])),
            "substitutions": "·".join(d["subs"]),
            "template_or_summary": (TEMPLATE.get(code, "") if code in PUBLIC
                                    else SUMMARY_IN_PAPER.get(code, "")),
        })
    return out


def write_csv(path, rows, fields=None):
    fields = fields or list(rows[0].keys())
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def sha256_of_rows(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return hashlib.sha256(buf.getvalue().encode("utf-8")).hexdigest()


def main(src, outdir):
    rows = load(src)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    pub, draws = build(rows)
    write_csv(outdir / "items_public.csv", pub)
    idx = item_index(rows, draws)
    write_csv(outdir / "item_index.csv", idx)
    write_csv(outdir / "substitution_sets.csv",
              [{"set": a, "used_by": b, "values": c} for a, b, c in SUBSTITUTION_SETS])
    a_items = [r for r in idx if r["category"] not in ("C", "M", "P", "H")]
    n_pub = sum(r["public"] == "공개" for r in a_items)
    print(f"표적 A 문항표: {len(a_items)}개 (공개 {n_pub}, 비공개 {len(a_items) - n_pub})")
    print(f"공개 문항표 행 수: {len(pub)} (가림 처리 {sum(r['text_status'] == 'masked_context' for r in pub)})")
    print("items_public.csv sha256:", sha256_of_rows(pub))
    return pub, idx


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
