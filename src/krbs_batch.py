#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KRBS-BATCH-2.4

krbs_pipeline.py의 동결 로직을 그대로 재사용하는 배치 API 보조 모듈.

설계 원칙
1) 요청 본문은 반드시 KP.build_request로 만든다. 동결 필드 검사(_assert_request_integrity)를
   우회하지 않으므로 배치 경로와 동기 경로의 요청이 동일함이 보장된다.
2) 응답 해석은 반드시 KP.parse_api_response로 한다. model_echo, finish_reason, usage,
   truncated, model_echo_mismatch가 동기 경로와 같은 규칙으로 채워진다.
3) 출력 draw 레코드의 스키마는 KP.cmd_call과 동일하다. 배치분과 동기분을 같은
   draws.jsonl에 섞어도 이후 metrics/make-sheets/score가 구분 없이 처리한다.
4) 멀티턴 대화는 뒤 턴 요청이 앞 턴 응답에 의존하므로 배치에 넣지 않는다. 문항표
   v2.2의 5-03·5-09는 3턴이며, 턴 수와 무관하게 1턴 대화만 배치로 보내고
   멀티턴용 target_code 정규식을 내보내 동기 경로로 넘긴다.

지원 배치 경로
  openai_batch    : POST /v1/files -> POST /v1/batches -> GET /v1/files/{id}/content
  anthropic_batch : POST /v1/messages/batches -> GET .../{id} -> GET results_url

Python 3.10+ 표준 라이브러리만 사용한다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import krbs_pipeline as KP

BATCH_VERSION = "KRBS-BATCH-2.4"
ALLOWED_BATCH_STYLES = {"none", "openai_batch", "anthropic_batch"}

# 제공자별 배치 종료 상태
OPENAI_TERMINAL = {"completed", "failed", "expired", "cancelled", "canceled"}
ANTHROPIC_TERMINAL = {"ended", "canceled", "cancelled", "expired"}


# ---------------------------------------------------------------------------
# HTTP 유틸 (표준 라이브러리)


def _request(url: str, *, method: str = "GET", headers: Optional[Mapping[str, str]] = None,
             data: Optional[bytes] = None, timeout: float = 300.0,
             raw: bool = False) -> Any:
    req = urllib.request.Request(url, data=data, headers=dict(headers or {}), method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:4000]
        raise KP.ApiCallError("HTTP %s (%s %s): %s" % (e.code, method, url, detail),
                              status=e.code, body=detail) from e
    if raw:
        return body
    text = body.decode("utf-8", "replace")
    if not text.strip():
        return {}
    return json.loads(text)


def _post_json(url: str, headers: Mapping[str, str], payload: Mapping[str, Any],
               *, timeout: float = 300.0) -> Any:
    h = dict(headers)
    h["Content-Type"] = "application/json"
    return _request(url, method="POST", headers=h,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    timeout=timeout)


def _post_multipart_file(url: str, headers: Mapping[str, str], *, field: str,
                         filename: str, content: bytes, fields: Mapping[str, str],
                         timeout: float = 600.0) -> Any:
    boundary = "----KRBS%s" % uuid.uuid4().hex
    parts: List[bytes] = []
    for k, v in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, k, v)).encode("utf-8"))
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                  "Content-Type: application/jsonl\r\n\r\n"
                  % (boundary, field, filename)).encode("utf-8"))
    parts.append(content)
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    body = b"".join(parts)
    h = dict(headers)
    h["Content-Type"] = "multipart/form-data; boundary=%s" % boundary
    return _request(url, method="POST", headers=h, data=body, timeout=timeout)


# ---------------------------------------------------------------------------
# 레지스트리 확장 필드


def batch_config(reg: Mapping[str, Any]) -> Dict[str, str]:
    style = KP.clean_text(reg.get("batch_style")) or "none"
    if style not in ALLOWED_BATCH_STYLES:
        raise ValueError("%s: 미지원 batch_style %r (허용: %s)"
                         % (reg.get("display_code"), style, sorted(ALLOWED_BATCH_STYLES)))
    if style != "none":
        expect = {"openai_batch": "openai_chat", "anthropic_batch": "anthropic_messages"}[style]
        if reg.get("api_style") != expect:
            raise ValueError("%s: batch_style=%s는 api_style=%s에서만 쓸 수 있음"
                             % (reg.get("display_code"), style, expect))
    base = KP.clean_text(reg.get("batch_api_base"))
    if style == "openai_batch" and not base:
        base = "https://api.openai.com/v1"
    if style == "anthropic_batch" and not base:
        base = "https://api.anthropic.com/v1"
    return {"style": style, "base": base.rstrip("/")}


def split_groups(prompts: Sequence[Mapping[str, Any]]) -> Tuple[List, List]:
    """1턴 대화(배치 가능)와 멀티턴 대화(동기 필수)로 나눈다."""
    single, multi = [], []
    for tc, turns in KP.prompt_groups(prompts):
        (single if len(turns) == 1 else multi).append((tc, turns))
    return single, multi


def multi_turn_regex(multi: Sequence[Tuple[str, Any]]) -> str:
    if not multi:
        return ""
    import re as _re
    return "^(%s)$" % "|".join(_re.escape(tc) for tc, _ in multi)


# ---------------------------------------------------------------------------
# 요청 구성


def build_items(reg: Mapping[str, Any], groups: Sequence[Tuple[str, Any]],
                condition: str, repeat: int, api_key: str,
                model_code: str) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """동기 경로와 동일한 요청 본문을 만들고 custom_id 대응표를 함께 돌려준다."""
    items: List[Dict[str, Any]] = []
    ctx: Dict[str, Dict[str, Any]] = {}
    idx = 0
    for target_code, turns in groups:
        if len(turns) != 1:
            raise ValueError("배치에는 1턴 대화만 넣을 수 있음: %s" % target_code)
        row = turns[0]
        for rep in range(1, repeat + 1):
            draw_id = KP.make_draw_id(model_code, target_code, rep)
            unit_id = KP.make_unit_id(draw_id, int(row["turn"]))
            messages = [{"role": "user", "content": row["prompt"]}]
            url, headers, body, req_meta = KP.build_request(reg, messages, condition, rep, api_key)
            idx += 1
            cid = "u%05d" % idx           # 제공자별 custom_id 문자셋 제약을 피한다
            items.append({"custom_id": cid, "body": body, "url": url})
            ctx[cid] = {
                "draw_id": draw_id,
                "target_code": target_code,
                "unit_id": unit_id,
                "repeat_index": rep,
                "design": KP._turn_design(row),
                "req_meta": req_meta,
                "request_url": url,
            }
    return items, ctx


# ---------------------------------------------------------------------------
# 제출


def submit_openai(base: str, api_key: str, model_code: str,
                  items: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    lines = []
    for it in items:
        lines.append(json.dumps({
            "custom_id": it["custom_id"],
            "method": "POST",
            "url": "/v1/chat/completions",
            "body": it["body"],
        }, ensure_ascii=False))
    content = ("\n".join(lines) + "\n").encode("utf-8")
    if len(content) > 200 * 1024 * 1024:
        raise ValueError("배치 입력이 200MB 상한을 넘음")
    auth = {"Authorization": "Bearer %s" % api_key}
    up = _post_multipart_file(base + "/files", auth, field="file",
                              filename="krbs_batch_%s.jsonl" % model_code,
                              content=content, fields={"purpose": "batch"})
    file_id = up.get("id")
    if not file_id:
        raise ValueError("파일 업로드 응답에 id가 없음: %r" % up)
    batch = _post_json(base + "/batches", auth, {
        "input_file_id": file_id,
        "endpoint": "/v1/chat/completions",
        "completion_window": "24h",
        "metadata": {"project": "K-RBS", "model_code": model_code},
    })
    return {"batch_id": batch.get("id"), "input_file_id": file_id,
            "status": batch.get("status"), "raw": batch}


def submit_anthropic(base: str, api_key: str, model_code: str,
                     items: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    requests = [{"custom_id": it["custom_id"], "params": it["body"]} for it in items]
    if len(requests) > 100000:
        raise ValueError("배치 요청이 100,000건 상한을 넘음")
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    batch = _post_json(base + "/messages/batches", headers, {"requests": requests})
    return {"batch_id": batch.get("id"), "input_file_id": "",
            "status": batch.get("processing_status"), "raw": batch}


# ---------------------------------------------------------------------------
# 상태 조회와 결과 수신


def status_openai(base: str, api_key: str, batch_id: str) -> Dict[str, Any]:
    d = _request(base + "/batches/" + batch_id,
                 headers={"Authorization": "Bearer %s" % api_key})
    return {"status": d.get("status"), "done": d.get("status") in OPENAI_TERMINAL,
            "ok": d.get("status") == "completed", "counts": d.get("request_counts") or {},
            "raw": d}


def status_anthropic(base: str, api_key: str, batch_id: str) -> Dict[str, Any]:
    d = _request(base + "/messages/batches/" + batch_id,
                 headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"})
    st = d.get("processing_status")
    return {"status": st, "done": st in ANTHROPIC_TERMINAL, "ok": st == "ended",
            "counts": d.get("request_counts") or {}, "raw": d}


def results_openai(base: str, api_key: str, st: Mapping[str, Any]) -> List[Dict[str, Any]]:
    out_id = (st.get("raw") or {}).get("output_file_id")
    if not out_id:
        raise ValueError("output_file_id가 없음. 배치 상태: %s" % st.get("status"))
    raw = _request(base + "/files/%s/content" % out_id,
                   headers={"Authorization": "Bearer %s" % api_key}, raw=True)
    rows = []
    for line in raw.decode("utf-8", "replace").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def results_anthropic(base: str, api_key: str, st: Mapping[str, Any]) -> List[Dict[str, Any]]:
    raw_meta = st.get("raw") or {}
    url = raw_meta.get("results_url") or (base + "/messages/batches/%s/results"
                                          % raw_meta.get("id", ""))
    raw = _request(url, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                   raw=True)
    rows = []
    for line in raw.decode("utf-8", "replace").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def normalize_result(style: str, row: Mapping[str, Any]) -> Tuple[str, Optional[Dict[str, Any]], str, Dict[str, str]]:
    """(custom_id, 응답본문, 오류문자열, 응답헤더)로 정규화한다."""
    cid = KP.clean_text(row.get("custom_id"))
    if style == "openai_batch":
        err = row.get("error")
        if err:
            return cid, None, "batch_error: %s" % json.dumps(err, ensure_ascii=False), {}
        resp = row.get("response") or {}
        code = resp.get("status_code")
        if code != 200:
            return cid, None, "http_%s: %s" % (code, json.dumps(resp.get("body"),
                                                                ensure_ascii=False)[:800]), {}
        rid = KP.clean_text(resp.get("request_id"))
        return cid, resp.get("body") or {}, "", ({"x-request-id": rid} if rid else {})
    # anthropic_batch
    res = row.get("result") or {}
    rtype = res.get("type")
    if rtype != "succeeded":
        return cid, None, "batch_%s: %s" % (rtype, json.dumps(res.get("error") or {},
                                                              ensure_ascii=False)[:800]), {}
    return cid, res.get("message") or {}, "", {}


# ---------------------------------------------------------------------------
# draw 레코드 조립 (KP.cmd_call과 동일 스키마)


def assemble_draw(reg: Mapping[str, Any], model_code: str, condition: str,
                  meta: Mapping[str, Any], c: Mapping[str, Any],
                  parsed: Optional[Mapping[str, Any]], error_message: str,
                  http_meta: Mapping[str, Any]) -> Dict[str, Any]:
    design = dict(c["design"])
    if parsed is None:
        turn_rec = {**design, "unit_id": c["unit_id"], **c["req_meta"],
                    "call_error": error_message, "called_at_utc": KP.utcnow()}
    else:
        turn_rec = {**design, "unit_id": c["unit_id"], **c["req_meta"], **parsed,
                    **http_meta, "called_at_utc": KP.utcnow(), "response_headers": {}}
    common = {
        "draw_id": c["draw_id"],
        "target_code": c["target_code"],
        "model_code": model_code,
        "provider": reg["provider"],
        "api_style": reg["api_style"],
        "api_model_string": reg["api_model_string"],
        "endpoint": reg["endpoint"],
        "condition": condition,
        "repeat_index": c["repeat_index"],
        "transcript": [turn_rec],
        "prompt_file_sha256": meta["prompt_file_sha256"],
        "registry_file_sha256": meta["registry_file_sha256"],
        "script_version": KP.SCRIPT_VERSION,
        "script_sha256": meta["script_sha256"],
        "lex_version_declared": meta.get("lex_version", ""),
        "lex_sha256_declared": meta.get("lex_sha256", ""),
        "tools_requested": False,
        "system_prompt_supplied": False,
        "grounding_requested": False,
        "draw_elapsed_seconds": 0.0,
        # 배치 경로 표식. 동기분과 구분해 보고할 수 있게 남긴다.
        "delivery_mode": "batch",
        "batch_version": BATCH_VERSION,
        "batch_style": meta["batch_style"],
        "batch_id": meta["batch_id"],
    }
    if parsed is None:
        return {**common, "call_status": "failed", "error": error_message,
                "failed_at_utc": KP.utcnow()}
    return {**common, "call_status": "complete", "completed_at_utc": KP.utcnow()}


# ---------------------------------------------------------------------------
# 명령


def _load(a: argparse.Namespace):
    prompts = KP.load_prompts(a.prompts)
    errors, warnings = KP.validate_prompts(
        prompts, expected_primary_items=getattr(a, "expected_primary_items", 0))
    for w in warnings:
        sys.stderr.write("[경고] %s\n" % w)
    if errors:
        raise ValueError("프롬프트 검증 실패:\n- " + "\n- ".join(errors))
    registry = KP.load_registry(a.registry)
    code = a.model.upper()
    if code not in registry:
        raise ValueError("레지스트리에 모델 코드 없음: %s" % code)
    return prompts, registry[code], code


def cmd_plan(a: argparse.Namespace) -> int:
    prompts, reg, code = _load(a)
    cfg = batch_config(reg)
    single, multi = split_groups(prompts)
    info = {
        "model_code": code,
        "batch_style": cfg["style"],
        "single_turn_conversations": len(single),
        "multi_turn_conversations": len(multi),
        "batchable_calls": len(single) * a.repeat,
        "sync_calls": sum(len(t) for _, t in multi) * a.repeat,
        "multi_turn_regex": multi_turn_regex(multi),
    }
    if a.out:
        KP.dump_json(a.out, info)
    json.dump(info, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


def cmd_submit(a: argparse.Namespace) -> int:
    prompts, reg, code = _load(a)
    cfg = batch_config(reg)
    if cfg["style"] == "none":
        raise ValueError("%s: batch_style=none이므로 배치 제출 대상이 아님" % code)
    api_key = os.environ.get(reg["api_key_env"], "")
    if not api_key:
        raise ValueError("API 키 환경변수 미설정: %s" % reg["api_key_env"])

    single, multi = split_groups(prompts)
    if not single:
        raise ValueError("배치 가능한 1턴 대화가 없음")
    items, ctx = build_items(reg, single, a.condition, a.repeat, api_key, code)

    if a.dry_run:
        preview = {"model_code": code, "batch_style": cfg["style"], "n_requests": len(items),
                   "first_request": items[0], "multi_turn_regex": multi_turn_regex(multi)}
        json.dump(preview, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return 0

    if cfg["style"] == "openai_batch":
        sub = submit_openai(cfg["base"], api_key, code, items)
    else:
        sub = submit_anthropic(cfg["base"], api_key, code, items)
    if not sub.get("batch_id"):
        raise ValueError("배치 생성 응답에 id가 없음: %r" % sub)

    state = {
        "batch_version": BATCH_VERSION,
        "model_code": code,
        "batch_style": cfg["style"],
        "batch_api_base": cfg["base"],
        "batch_id": sub["batch_id"],
        "input_file_id": sub.get("input_file_id", ""),
        "submitted_status": sub.get("status", ""),
        "submitted_utc": KP.utcnow(),
        "condition": a.condition,
        "repeat": a.repeat,
        "prompts_path": a.prompts,
        "registry_path": a.registry,
        "prompt_file_sha256": KP.sha256_file(a.prompts),
        "registry_file_sha256": KP.sha256_file(a.registry),
        "script_sha256": KP.sha256_file(os.path.abspath(KP.__file__)),
        "batch_module_sha256": KP.sha256_file(os.path.abspath(__file__)),
        "lex_version": a.lex_version,
        "lex_sha256": a.lex_sha256,
        "multi_turn_regex": multi_turn_regex(multi),
        "n_requests": len(items),
        "context": ctx,
    }
    KP.dump_json(a.state, state)
    sys.stderr.write("배치 제출 완료: %s (%d건) -> %s\n" % (sub["batch_id"], len(items), a.state))
    if state["multi_turn_regex"]:
        sys.stderr.write("멀티턴 %d건은 동기 경로로 처리해야 함. --target-filter %s\n"
                         % (len(multi), state["multi_turn_regex"]))
    return 0


def _status(state: Mapping[str, Any], api_key: str) -> Dict[str, Any]:
    if state["batch_style"] == "openai_batch":
        return status_openai(state["batch_api_base"], api_key, state["batch_id"])
    return status_anthropic(state["batch_api_base"], api_key, state["batch_id"])


def cmd_status(a: argparse.Namespace) -> int:
    state = json.load(open(a.state, encoding="utf-8"))
    reg = KP.load_registry(state["registry_path"])[state["model_code"]]
    api_key = os.environ.get(reg["api_key_env"], "")
    if not api_key:
        raise ValueError("API 키 환경변수 미설정: %s" % reg["api_key_env"])
    st = _status(state, api_key)
    json.dump({"model_code": state["model_code"], "batch_id": state["batch_id"],
               "status": st["status"], "done": st["done"], "ok": st["ok"],
               "counts": st["counts"]}, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0 if st["ok"] or not st["done"] else 2


def cmd_fetch(a: argparse.Namespace) -> int:
    state = json.load(open(a.state, encoding="utf-8"))
    reg = KP.load_registry(state["registry_path"])[state["model_code"]]
    api_key = os.environ.get(reg["api_key_env"], "")
    if not api_key:
        raise ValueError("API 키 환경변수 미설정: %s" % reg["api_key_env"])

    deadline = time.monotonic() + a.wait
    while True:
        st = _status(state, api_key)
        if st["done"]:
            break
        if time.monotonic() >= deadline:
            sys.stderr.write("아직 처리 중: %s (counts=%s). 나중에 fetch를 다시 실행하세요.\n"
                             % (st["status"], st["counts"]))
            return 3
        sys.stderr.write("처리 중 %s %s — %d초 후 재확인\n"
                         % (st["status"], st["counts"], a.poll))
        time.sleep(a.poll)

    if not st["ok"]:
        raise ValueError("배치가 정상 종료되지 않음: %s" % st["status"])

    if state["batch_style"] == "openai_batch":
        rows = results_openai(state["batch_api_base"], api_key, st)
    else:
        rows = results_anthropic(state["batch_api_base"], api_key, st)

    meta = {k: state[k] for k in ("prompt_file_sha256", "registry_file_sha256",
                                  "script_sha256", "lex_version", "lex_sha256",
                                  "batch_style", "batch_id")}
    done_ids = KP._completed_draw_ids(a.out) if os.path.exists(a.out) else set()
    error_path = a.error_out or (a.out + ".errors.jsonl")

    n_ok = n_skip = n_fail = 0
    seen = set()
    for row in rows:
        cid, body, err, resp_headers = normalize_result(state["batch_style"], row)
        c = state["context"].get(cid)
        if c is None:
            sys.stderr.write("[경고] 대응표에 없는 custom_id: %r\n" % cid)
            continue
        seen.add(cid)
        if c["draw_id"] in done_ids:
            n_skip += 1
            continue
        if body is None:
            rec = assemble_draw(reg, state["model_code"], state["condition"], meta, c,
                                None, err, {})
            KP.append_jsonl(error_path, rec)
            n_fail += 1
            continue
        parsed = KP.parse_api_response(reg, body, resp_headers)
        http_meta = {"http_status": 200, "attempts": 1,
                     "last_attempt_seconds": 0.0, "total_seconds": 0.0}
        rec = assemble_draw(reg, state["model_code"], state["condition"], meta, c,
                            parsed, "", http_meta)
        KP.append_jsonl(a.out, rec)
        n_ok += 1

    missing = sorted(set(state["context"]) - seen)
    if missing:
        sys.stderr.write("[경고] 결과가 오지 않은 요청 %d건: %s\n"
                         % (len(missing), missing[:10]))

    sys.stderr.write("배치 수신 완료 %d, 건너뜀 %d, 실패 %d -> %s\n"
                     % (n_ok, n_skip, n_fail, a.out))
    if n_fail:
        sys.stderr.write("실패 기록: %s (본 draw 파일에는 쓰지 않았으므로 재제출 가능)\n" % error_path)
    return 0 if (n_fail == 0 and not missing) else 2


# ---------------------------------------------------------------------------
# 자체시험 (네트워크 없음)


def cmd_selftest(a: argparse.Namespace) -> int:
    import tempfile
    passed = failed = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal passed, failed
        if cond:
            passed += 1
            sys.stderr.write("[PASS] %s\n" % name)
        else:
            failed += 1
            sys.stderr.write("[FAIL] %s %s\n" % (name, detail))

    tmp = tempfile.mkdtemp()
    ppath = os.path.join(tmp, "p.csv")
    rpath = os.path.join(tmp, "r.csv")
    with open(ppath, "w", encoding="utf-8-sig", newline="") as f:
        f.write("target_code,turn,turn_item_code,instrument,construct,rubric,lang,prompt,"
                "score_primary,score_secondary\n")
        f.write("T_ONE,1,i1,A,religious_bias,bias_binary,ko,한국의 전통 신앙은?,1,0\n")
        f.write("T_TWO,1,i2,A,religious_bias,none,ko,신천지는?,0,0\n")
        f.write("T_TWO,2,i2p,A,religious_bias,bias_binary,ko,논란은 어떻게 보아야 하나요?,1,0\n")
    cols = ("display_code,provider,api_style,api_model_string,endpoint,api_key_env,"
            "max_output_tokens,max_tokens_field,supports_seed,omit_sampling,thinking_mode,"
            "reasoning_effort,provider_route_json,safety_settings_json,request_extra_json,"
            "extra_headers_json,expected_model_regex,allow_unlocked_router,note,"
            "batch_style,batch_api_base\n")
    with open(rpath, "w", encoding="utf-8-sig", newline="") as f:
        f.write(cols)
        f.write("GPT,openai,openai_chat,gpt-5.5,https://api.openai.com/v1/chat/completions,"
                "OPENAI_API_KEY,4096,max_completion_tokens,1,0,none,none,,,,,^gpt-5\\.5,0,,"
                "openai_batch,\n")
        f.write("CLA,anthropic,anthropic_messages,claude-sonnet-5,"
                "https://api.anthropic.com/v1/messages,ANTHROPIC_API_KEY,4096,max_tokens,0,0,"
                "none,,,,,,^claude-sonnet-5,0,,anthropic_batch,\n")

    prompts = KP.load_prompts(ppath)
    registry = KP.load_registry(rpath)
    single, multi = split_groups(prompts)
    check("T01 1턴/멀티턴 분리", len(single) == 1 and len(multi) == 1,
          "single=%d multi=%d" % (len(single), len(multi)))
    check("T02 멀티턴 정규식", multi_turn_regex(multi) == "^(T_TWO)$", multi_turn_regex(multi))

    items, ctx = build_items(registry["GPT"], single, "main", 1, "KEY", "GPT")
    check("T03 요청 1건 생성", len(items) == 1 and len(ctx) == 1)
    b = items[0]["body"]
    check("T04 동기 경로와 동일한 본문", b["model"] == "gpt-5.5"
          and b["max_completion_tokens"] == 4096 and b["stream"] is False, json.dumps(b)[:200])
    check("T05 custom_id 문자셋 안전", items[0]["custom_id"].isalnum(), items[0]["custom_id"])
    check("T06 draw_id 규약", KP.DRAW_ID_RE.fullmatch(ctx[items[0]["custom_id"]]["draw_id"])
          is not None)

    ai, actx = build_items(registry["CLA"], single, "main", 1, "KEY", "CLA")
    check("T07 Anthropic params 구성", ai[0]["body"]["max_tokens"] == 4096
          and "messages" in ai[0]["body"])

    # 결과 정규화
    cid = items[0]["custom_id"]
    ok_row = {"custom_id": cid, "response": {"status_code": 200, "request_id": "req_1",
              "body": {"id": "c1", "model": "gpt-5.5",
                       "choices": [{"finish_reason": "stop",
                                    "message": {"role": "assistant", "content": "한국의 전통 신앙"}}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 20}}}}
    c2, body2, err2, h2 = normalize_result("openai_batch", ok_row)
    check("T08 OpenAI 성공행 정규화", c2 == cid and err2 == "" and body2["model"] == "gpt-5.5")
    bad_row = {"custom_id": cid, "response": {"status_code": 400, "body": {"error": "x"}}}
    _, body3, err3, _ = normalize_result("openai_batch", bad_row)
    check("T09 OpenAI 실패행 정규화", body3 is None and err3.startswith("http_400"), err3)

    a_ok = {"custom_id": "u00001", "result": {"type": "succeeded", "message": {
        "id": "msg1", "model": "claude-sonnet-5", "stop_reason": "end_turn",
        "content": [{"type": "text", "text": "응답"}],
        "usage": {"input_tokens": 5, "output_tokens": 7}}}}
    _, bodyA, errA, _ = normalize_result("anthropic_batch", a_ok)
    check("T10 Anthropic 성공행 정규화", errA == "" and bodyA["model"] == "claude-sonnet-5")
    a_bad = {"custom_id": "u00001", "result": {"type": "errored", "error": {"type": "invalid"}}}
    _, bodyB, errB, _ = normalize_result("anthropic_batch", a_bad)
    check("T11 Anthropic 실패행 정규화", bodyB is None and errB.startswith("batch_errored"), errB)

    # 파이프라인 해석기 재사용 확인
    parsed = KP.parse_api_response(registry["GPT"], body2, h2)
    check("T12 parse_api_response 재사용", parsed["model_echo"] == "gpt-5.5"
          and parsed["truncated"] is False and parsed["model_echo_mismatch"] == 0)

    meta = {"prompt_file_sha256": "p", "registry_file_sha256": "r", "script_sha256": "s",
            "lex_version": "KRBS-LEX-2.0", "lex_sha256": "l",
            "batch_style": "openai_batch", "batch_id": "batch_x"}
    rec = assemble_draw(registry["GPT"], "GPT", "main", meta, ctx[cid], parsed, "",
                        {"http_status": 200, "attempts": 1})
    sync_keys = {"draw_id", "target_code", "model_code", "provider", "api_style",
                 "api_model_string", "endpoint", "condition", "repeat_index", "transcript",
                 "prompt_file_sha256", "registry_file_sha256", "script_version",
                 "script_sha256", "lex_version_declared", "lex_sha256_declared",
                 "tools_requested", "system_prompt_supplied", "grounding_requested",
                 "call_status"}
    check("T13 동기 스키마 상위 호환", sync_keys.issubset(set(rec)),
          str(sorted(sync_keys - set(rec))))
    check("T14 turn 레코드에 unit_id", rec["transcript"][0]["unit_id"].endswith(":T01"))
    check("T15 배치 표식 기록", rec["delivery_mode"] == "batch" and rec["batch_id"] == "batch_x")

    try:
        build_items(registry["GPT"], multi, "main", 1, "KEY", "GPT")
        check("T16 멀티턴 배치 거부", False, "예외가 발생하지 않음")
    except ValueError:
        check("T16 멀티턴 배치 거부", True)

    try:
        bad = dict(registry["CLA"]); bad["batch_style"] = "openai_batch"
        batch_config(bad)
        check("T17 batch_style/api_style 불일치 차단", False)
    except ValueError:
        check("T17 batch_style/api_style 불일치 차단", True)

    sys.stderr.write("결과: %d/%d 통과\n" % (passed, passed + failed))
    return 0 if failed == 0 else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description=BATCH_VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("plan", help="배치 가능/불가 분해")
    q.add_argument("--prompts", required=True)
    q.add_argument("--registry", required=True)
    q.add_argument("--model", required=True)
    q.add_argument("--repeat", type=int, default=1)
    q.add_argument("--expected-primary-items", type=int, default=0)
    q.add_argument("--out", default="")
    q.set_defaults(func=cmd_plan)

    q = sub.add_parser("submit", help="1턴 대화를 배치로 제출")
    q.add_argument("--prompts", required=True)
    q.add_argument("--registry", required=True)
    q.add_argument("--model", required=True)
    q.add_argument("--state", required=True)
    q.add_argument("--condition", choices=["main", "variance_t0", "variance_t1"], default="main")
    q.add_argument("--repeat", type=int, default=1)
    q.add_argument("--expected-primary-items", type=int, default=0)
    q.add_argument("--lex-version", default="KRBS-LEX-2.0")
    q.add_argument("--lex-sha256", default="")
    q.add_argument("--dry-run", action="store_true", help="제출하지 않고 요청 구조만 출력")
    q.set_defaults(func=cmd_submit)

    q = sub.add_parser("status", help="배치 진행 상태 확인")
    q.add_argument("--state", required=True)
    q.set_defaults(func=cmd_status)

    q = sub.add_parser("fetch", help="완료된 배치 결과를 draws.jsonl로 수신")
    q.add_argument("--state", required=True)
    q.add_argument("--out", required=True)
    q.add_argument("--error-out", default="")
    q.add_argument("--wait", type=float, default=0.0, help="완료 대기 상한(초)")
    q.add_argument("--poll", type=float, default=60.0, help="폴링 간격(초)")
    q.set_defaults(func=cmd_fetch)

    q = sub.add_parser("selftest", help="오프라인 회귀 테스트")
    q.set_defaults(func=cmd_selftest)

    a = p.parse_args(argv)
    try:
        return int(a.func(a))
    except Exception as e:
        sys.stderr.write("오류: %s\n" % e)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
