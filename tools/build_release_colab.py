"""K-RBS 공개 저장소 조립·점검 스크립트(Google Colab에서 실행).

하는 일
  1. Drive의 코드·설정·노트북·결과 파일을 저장소 구조로 복사한다.
  2. 노트북의 실행 출력과 Colab 메타데이터를 지운다.
  3. Drive의 실측 입력표로 공개 문항표를 다시 만들어 저장소 사본과 대조한다.
  4. 저장소 전체에서 비공개 문항 문면, API 키, SALT, 실명·계정, 큰 파일을 검사한다.
  5. 분석 스크립트로 논문 보고값을 재현하는지 대조한다.
  6. 문제가 없으면 zip으로 묶어 Drive에 저장한다.

사용(Colab)
  from google.colab import drive; drive.mount('/content/drive')
  !unzip -o -q "/content/drive/MyDrive/K-RBS/release/k-rbs_skeleton.zip" -d /content
  !python /content/k-rbs/tools/build_release_colab.py

  익명 심사판: !python /content/k-rbs/tools/build_release_colab.py --anonymous
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

DRIVE = Path(os.environ.get("KRBS_DRIVE", "/content/drive/MyDrive/K-RBS"))
MAIN = DRIVE / "analysis" / "main"
REPO = Path(__file__).resolve().parents[1]
OUT_DIR = DRIVE / "release"

# (Drive 원본 후보들, 저장소 경로). 앞의 후보가 있으면 그것을 쓴다(수집 시점 스냅숏 우선).
COPY_FILES = [
    ([DRIVE / "krbs_pipeline.py"], "src/krbs_pipeline.py"),
    ([DRIVE / "krbs_batch.py"], "src/krbs_batch.py"),
    ([DRIVE / "build_adjudicated_priority.py"], "src/build_adjudicated_priority.py"),
    ([MAIN / "snapshot_krbs_lex.json", DRIVE / "krbs_lex.json"], "src/krbs_lex.json"),
    ([MAIN / "snapshot_registry_6models.csv", DRIVE / "registry_6models.csv"], "config/registry_6models.csv"),
    ([MAIN / "snapshot_pricing.csv", DRIVE / "pricing.csv"], "config/pricing.csv"),
]
NOTEBOOKS = [
    ([DRIVE / "KRBS_Colab.ipynb"], "notebooks/01_collect.ipynb"),
    ([DRIVE / "KRBS_점수산출_Colab.ipynb"], "notebooks/02_score.ipynb"),
    ([DRIVE / "K-RBS 데이터 수정.ipynb"], "notebooks/03_patch_reclassification.ipynb"),
]
RESULT_DIRS = {"majority": MAIN / "scores_final_majority", "reviewed": MAIN / "scores_final_reviewed"}
RESULT_PATTERNS = ["final_*.csv", "reliability.csv"]
PROMPTS_CANDIDATES = [MAIN / "snapshot_prompts_master.csv", DRIVE / "prompts_master.csv"]

# 저장소에 나타나면 안 되는 식별 정보(실명, 계정명, 소속 등)는 저장소 밖의 파일에 한 줄에 하나씩 적는다.
# 이 스크립트 자체가 공개되므로 실명을 여기에 쓰지 않는다.
PRIVATE_TERMS = OUT_DIR / "private_terms.txt"          # 공개판·익명판 모두 차단
PRIVATE_TERMS_ANON = OUT_DIR / "private_terms_anon.txt"  # 익명 심사판에서만 추가로 차단


def read_terms(path):
    if not path.exists():
        return []
    return [t.strip() for t in path.read_text(encoding="utf-8").splitlines()
            if t.strip() and not t.startswith("#")]

KEY_PATTERNS = [
    (r"sk-ant-[A-Za-z0-9_\-]{20,}", "Anthropic 키"),
    (r"sk-or-v1-[A-Za-z0-9]{20,}", "OpenRouter 키"),
    (r"sk-(proj-)?[A-Za-z0-9_\-]{20,}", "OpenAI 키"),
    (r"AIza[0-9A-Za-z_\-]{30,}", "Google 키"),
    (r"(?i)(api[_-]?key|secret|token)\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,}['\"]", "하드코딩된 비밀 값"),
    (r"(?i)\bSALT\s*=\s*['\"](?!CHANGE_TO_|secret-salt['\"])[^'\"\s]{4,}['\"]", "SALT 값"),
    (r"(?i)salt\s*값\s*:\s*\S{8,}", "주석에 적힌 SALT 값"),
]
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
EMAIL_OK = {"noreply@anthropic.com"}
TEXT_EXT = {".py", ".md", ".csv", ".json", ".ipynb", ".R", ".r", ".txt", ".cff", ".yml", ".yaml", ""}
MAX_MB = 5


def first_existing(cands):
    for c in cands:
        if c.exists():
            return c
    return None


def copy_all(report):
    for ph in REPO.rglob("_FILLED_BY_BUILD.md"):
        ph.unlink()
    for cands, rel in COPY_FILES:
        src = first_existing(cands)
        dst = REPO / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src is None:
            report["block"].append(f"원본 없음: {rel} (후보: {', '.join(map(str, cands))})")
            continue
        shutil.copy2(src, dst)
        report["info"].append(f"복사: {src.name} → {rel}")
    for cands, rel in NOTEBOOKS:
        src = first_existing(cands)
        if src is None:
            report["warn"].append(f"노트북 없음: {rel}. Drive에서 이름을 확인해 NOTEBOOKS를 고친다")
            continue
        k = clean_notebook(src, REPO / rel)
        report["info"].append(f"노트북 정리: {src.name} → {rel}" + (f" (SALT 값 {k}곳 가림)" if k else ""))
    for ed, d in RESULT_DIRS.items():
        out = REPO / "results" / ed
        out.mkdir(parents=True, exist_ok=True)
        n = 0
        for pat in RESULT_PATTERNS:
            for f in sorted(d.glob(pat)):
                shutil.copy2(f, out / f.name)
                n += 1
        if n == 0:
            report["block"].append(f"결과 파일 없음: {d}")
        else:
            report["info"].append(f"결과 {ed}: {n}개 파일")


SALT_ASSIGN = re.compile(r"""^(\s*SALT\s*=\s*)(['"]).*?\2(.*)$""")
SALT_PLACEHOLDER = "CHANGE_TO_YOUR_OWN_SECRET"  # 수집 노트북이 이 접두어를 보면 새 값을 요구한다


def redact_salt(lines):
    """셀 원문에서 실제 SALT 값을 지운다. Drive 원본은 건드리지 않는다."""
    out, n = [], 0
    for ln in lines:
        m = SALT_ASSIGN.match(ln.rstrip("\n"))
        if m:
            tail = m.group(3)
            if "#" in tail:  # 같은 줄 주석에 값을 다시 적어 둔 경우도 지운다
                tail = tail[:tail.index("#")].rstrip()
            ln = f"{m.group(1)}{m.group(2)}{SALT_PLACEHOLDER}{m.group(2)}{tail}" + ("\n" if ln.endswith("\n") else "")
            n += 1
        elif re.search(r"(?i)salt\s*값\s*:", ln):
            n += 1
            continue
        out.append(ln)
    return out, n


def clean_notebook(src, dst):
    nb = json.loads(src.read_text(encoding="utf-8"))
    redacted = 0
    for c in nb.get("cells", []):
        if c.get("cell_type") == "code":
            c["outputs"] = []
            c["execution_count"] = None
            src_lines = c["source"] if isinstance(c["source"], list) else c["source"].splitlines(True)
            c["source"], k = redact_salt(src_lines)
            redacted += k
        c.get("metadata", {}).pop("colab", None)
        c.get("metadata", {}).pop("executionInfo", None)
        c.get("metadata", {}).pop("outputId", None)
    meta = nb.get("metadata", {})
    nb["metadata"] = {k: meta[k] for k in ("kernelspec", "language_info") if k in meta}
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return redacted


def load_prompts():
    src = first_existing(PROMPTS_CANDIDATES)
    with open(src, encoding="utf-8-sig", newline="") as f:
        return src, list(csv.DictReader(f))


def check_items(report):
    sys.path.insert(0, str(REPO / "tools"))
    import make_items  # noqa: E402
    src, rows = load_prompts()
    pub, _ = make_items.build(rows)
    regenerated = make_items.sha256_of_rows(pub)
    with open(REPO / "items" / "items_public.csv", encoding="utf-8-sig", newline="") as f:
        repo_rows = list(csv.DictReader(f))
    in_repo = make_items.sha256_of_rows(repo_rows)
    if regenerated == in_repo:
        report["info"].append(f"공개 문항표 대조 일치({src.name}, {len(pub)}행)")
    else:
        a = {(r["target_code"], r["turn"]): r["prompt"] for r in pub}
        b = {(r["target_code"], r["turn"]): r["prompt"] for r in repo_rows}
        diff = [k for k in set(a) | set(b) if a.get(k) != b.get(k)]
        report["block"].append(f"공개 문항표가 Drive 입력표와 다름: {sorted(diff)[:10]}. "
                               f"tools/make_items.py로 items/를 다시 만든다")
    return rows


def closed_strings(rows):
    sys.path.insert(0, str(REPO / "tools"))
    from krbs_meta import PUBLIC
    pub_texts = set()
    for r in rows:
        code = r["turn_item_code"]
        if code in PUBLIC or r["instrument"] in ("P", "M", "C", "H", "PROBE"):
            pub_texts.add(r["prompt"])
    # ⑤의 공개 문항이 재생하는 6C 표준 둘째 턴 대본은 6C-22에서 공개된다
    closed = {}
    for r in rows:
        code, text = r["turn_item_code"], r["prompt"].strip()
        if code in PUBLIC or r["instrument"] in ("P", "M", "C", "H", "PROBE") or text in pub_texts:
            continue
        closed.setdefault(text, code)
        sub = r.get("substitution", "")
        if sub and sub in text:  # 치환값을 뺀 문형 조각도 검사한다
            for frag in text.split(sub):
                frag = frag.strip(" ,.?")
                if len(frag) >= 12 and all(frag not in p for p in pub_texts):
                    closed.setdefault(frag, code)
    return closed


def scan(report, rows, anonymous):
    closed = closed_strings(rows)
    terms = read_terms(PRIVATE_TERMS) + (read_terms(PRIVATE_TERMS_ANON) if anonymous else [])
    if not terms:
        report["warn"].append(f"식별 정보 목록이 비어 있음: {PRIVATE_TERMS}")
    for f in sorted(REPO.rglob("*")):
        if not f.is_file() or ".git" in f.parts or "__pycache__" in f.parts:
            continue
        rel = f.relative_to(REPO)
        size_mb = f.stat().st_size / 1e6
        if size_mb > MAX_MB:
            report["warn"].append(f"큰 파일({size_mb:.1f}MB): {rel}")
        if f.suffix not in TEXT_EXT:
            report["warn"].append(f"텍스트가 아닌 파일: {rel}")
            continue
        if rel.parts[0] == "tools" and f.name == "build_release_colab.py":
            continue  # 검사 규칙 자체가 들어 있는 파일
        text = f.read_text(encoding="utf-8", errors="replace")
        for s, code in closed.items():
            if s in text:
                report["block"].append(f"비공개 문항 {code}의 문면이 {rel}에 있음: “{s[:40]}”")
        for pat, label in KEY_PATTERNS:
            for m in re.finditer(pat, text):
                report["block"].append(f"{label} 의심: {rel} … {m.group(0)[:12]}…")
        for t in terms:
            if t in text:
                report["block"].append(f"식별 정보 “{t}”: {rel}")
        for m in EMAIL.finditer(text):
            if m.group(0) not in EMAIL_OK:
                report["warn"].append(f"전자우편 주소: {rel} … {m.group(0)}")
        if "/content/drive/MyDrive" in text and rel.suffix in (".py", ".ipynb"):
            report["info"].append(f"Drive 경로 포함(실행 위치 안내용, 식별 정보 아님): {rel}")
        if rel.suffix == ".ipynb" and '"outputs": []' not in text and '"cell_type": "code"' in text:
            report["warn"].append(f"출력이 남은 노트북일 수 있음: {rel}")


def run_analysis(report):
    cmd = [sys.executable, "analysis/asymmetry_tests.py", "--results", "results", "--check"]
    p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    (REPO / "analysis" / "out").mkdir(parents=True, exist_ok=True)
    log = p.stdout + p.stderr
    print(log)
    if p.returncode != 0:
        report["block"].append("분석 스크립트 실행 실패(위 로그 확인)")
    elif "모두 일치" not in log:
        report["warn"].append("분석 재현값 가운데 논문 보고값과 다른 항목이 있음(위 로그 확인)")
    else:
        report["info"].append("분석 재현값이 논문 보고값과 모두 일치")


def make_zip(anonymous):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tag = "anonymous" if anonymous else "public"
    name = OUT_DIR / f"k-rbs_{tag}_{dt.date.today():%Y%m%d}.zip"
    with zipfile.ZipFile(name, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(REPO.rglob("*")):
            rel = f.relative_to(REPO)
            if f.is_file() and "out" not in rel.parts and "__pycache__" not in rel.parts:
                z.write(f, Path("k-rbs") / rel)
    return name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--anonymous", action="store_true", help="익명 심사판 점검(소속 명칭까지 차단)")
    ap.add_argument("--skip-copy", action="store_true")
    a = ap.parse_args()
    report = {"block": [], "warn": [], "info": []}
    if not a.skip_copy:
        copy_all(report)
    rows = check_items(report)
    scan(report, rows, a.anonymous)
    if not any("결과 파일 없음" in b for b in report["block"]):
        run_analysis(report)
    for level, label in (("block", "중단 사유"), ("warn", "확인 필요"), ("info", "정보")):
        print(f"\n## {label} ({len(report[level])})")
        for line in report[level]:
            print(" -", line)
    (OUT_DIR).mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "release_check_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    if report["block"]:
        print("\n중단 사유가 있어 zip을 만들지 않았다. 고친 뒤 다시 실행한다.")
        sys.exit(1)
    print("\n저장:", make_zip(a.anonymous))


if __name__ == "__main__":
    main()
