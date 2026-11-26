# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Export allowlisted test metadata; never execute tests or rewrite source reports."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time

from dashboard.routing import apply_current, load_current
from dashboard.evidence import PROFILES
from dashboard.historical_block_reasons import reviewed_block_reason

SCHEMA = 1
MAX_JSON = 24 * 1024 * 1024
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:+-]{0,190}$")
CASE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,150}$")
STAGES = [f"D{i}" for i in range(7)]
NON_ACTIONABLE = {"PASS", "RETIRED", "SKIPPED_BY_POLICY", "SKIPPED"}
TERMINAL = {"PASSED", "FAILED", "INCOMPLETE", "COMPLETE", "INTERRUPTED"}
BLOCKED = {"BLOCKED", "BLOCKED_BY_DEPENDENCY"}
RESULT_FILES = {"checkpoint": "checkpoints/results.jsonl", "journal": "results.journal.jsonl"}
ASSET_REASONS = {
    "CASE_EXECUTION_MISSING": "缺少执行定义",
    "CASE_SCRIPT_MISSING": "缺少执行脚本",
    "CASE_SELECTOR_MISSING": "缺少执行选择器",
    "CASE_PREPARATION_MISSING": "缺少用例前置准备声明",
    "CASE_EXECUTION_INVALID": "执行定义无效",
}
SECRET = re.compile(
    r"(?i)(?:bearer\s+[^\s,;\"']+|(?:password|passwd|secret|access[_-]?key|api[_-]?key|"
    r"authorization|token)\s*[=:]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;}]+)|"
    r"https?://[^\s/@]+:[^\s/@]+@|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"(?:gh[pousr]_|sk-)[A-Za-z0-9_-]{12,}|[A-Za-z0-9_+=/-]{48,})"
)


def text(value, limit=300):
    """Metadata only; full arbitrary log text is never exported."""
    if not isinstance(value, (str, int, float)):
        return ""
    clean = " ".join(str(value).split())
    return SECRET.sub("[REDACTED]", clean)[:limit]


def number(value, default=0):
    return value if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else default


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def now():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(value):
    return value if isinstance(value, str) and re.fullmatch(r"(?:sha256:)?[0-9a-f]{40,64}", value) else ""


def safe(root: Path, relative: str):
    """Reject traversal and every symlink, including intermediate components."""
    root = root.absolute()
    candidate = root / relative
    try:
        parts = candidate.relative_to(root).parts
    except ValueError:
        raise ValueError("outside-source-root") from None
    cursor = root
    if root.is_symlink():
        raise ValueError("symlinked-source-root")
    for part in parts:
        if part in {"..", "."} or ":" in part or "\\" in part:
            raise ValueError("unsafe-source-path")
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("symlinked-source-path")
    return candidate


def read_json(root, relative, warnings, optional=True):
    try:
        path = safe(root, relative)
        if not path.exists() and optional:
            return {}
        if not path.is_file() or path.stat().st_size > MAX_JSON:
            raise ValueError("invalid-file-size-or-type")
        result = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(result, dict):
            raise ValueError("expected-object")
        return result
    except (OSError, ValueError):
        warnings.append(f"invalid:{relative}")
        return {}


def rows_jsonl(root, relative, warnings):
    path = safe(root, relative)
    if not path.is_file() or path.stat().st_size > MAX_JSON:
        warnings.append(f"invalid:{relative}")
        return []
    rows = []
    with path.open(encoding="utf-8-sig") as source:
        for i, line in enumerate(source):
            if i >= 100000 or len(line) > 1024 * 1024:
                warnings.append("oversized-journal")
                break
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError()
                rows.append(row)
            except ValueError:
                warnings.append(f"invalid-journal-line:{i + 1}")
    return rows


def known_reason(value):
    """Publish fixed diagnostic descriptions, not free-form error bodies."""
    value = value.lower() if isinstance(value, str) else ""
    rules = [
        ("LRUCache is not a constructor", "jsdom / LRUCache 依赖初始化失败"),
        ("Executable doesn't exist", "Playwright 所需浏览器可执行文件缺失"),
        ("requires a per-case preparation", "用例缺少强制的前置准备声明"),
        ("Case execution asset is missing or invalid", "用例执行资产缺失或无效"),
        ("locked D1 jsdom/CSS", "锁定的 D1 jsdom/CSS 依赖未通过运行验证"),
        ("locked D4 Chromium", "锁定的 D4 Chromium 未通过启动验证"),
        ("locked product frontend Chromium", "产品前端锁定的 Chromium 未通过启动验证"),
        ("missing locked vitest toolchain", "缺少锁定的 Vitest 工具链"),
        ("missing locked playwright toolchain", "缺少锁定的 Playwright 工具链"),
        ("Node.js >=22", "Node.js 缺失、版本不满足 22+ 或无法验证"),
        ("identity mismatch", "依赖资源的身份或归属校验失败"),
        ("Traditional UT file does not exist", "变更记录引用的 UT 文件不存在"),
        ("clean checkout", "工作区不干净，代码同步门禁拦截"),
        ("Formal asset validation failed", "正式测试资产校验失败，尚未进入用例执行"),
        ("Pending deployment", "存在尚未完成的部署恢复"),
        ("exit code 124", "外部命令达到超时预算"),
        ("HTTP 403", "请求返回 HTTP 403；权限或服务原因待核实"),
        ("AssertionError", "测试断言未通过；需核对原始证据"),
    ]
    for marker, message in rules:
        if marker.lower() in value:
            return message
    return ""


def reason_summary(value, result):
    matched = known_reason(value)
    if matched:
        return matched
    return {
        "PASS": "执行通过；验收完整性另列", "RETIRED": "退役，不参与通过率分母",
        "SKIPPED_BY_POLICY": "按策略跳过", "SKIPPED": "跳过，原因见原报告",
        "TIMEOUT": "执行超时；核对用例与命令预算", "BLOCKED": "前置条件阻断，原因待分析",
        "BLOCKED_BY_DEPENDENCY": "依赖未满足，原因待分析", "CLEANUP_FAILED": "资源清理失败，需核实恢复与残留",
        "NOT_EXECUTED": "计划内但未执行，不计为通过", "AUTOMATION_ERROR": "自动化执行异常，不能直接判定为环境问题",
        "FAIL": "测试未通过；产品、用例或环境原因待分析",
    }.get(result, "原始摘要未直接发布，请按 Local evidence 查证")


def block_diagnostics(raw, plan, load):
    """Find case-specific receipts, publishing only known diagnostic descriptions."""
    cid, result = raw["case_id"], raw["result"]
    profile = raw.get("deployment_profile")
    prefixes = [f"profiles/{profile}/", ""] if isinstance(profile, str) and profile in PROFILES else [""]
    for prefix in prefixes:
        for filename, label in (("asset-validation.json", "执行资产校验"),
                                ("d0/static-assets.json", "静态测试资产预检"),
                                ("d0/runtime-preflight.json", "运行环境预检")):
            source = prefix + filename
            document = load(source)
            blocked = document.get("blocked_cases")
            if not isinstance(blocked, (list, dict)) or cid not in blocked:
                continue
            if filename == "asset-validation.json":
                issues = document.get("issues")
                messages = [ASSET_REASONS[issue["code"]] for issue in issues
                            if isinstance(issue, dict) and issue.get("case_id") == cid
                            and issue.get("severity") == "CASE_BLOCKED"
                            and isinstance(issue.get("code"), str) and issue["code"] in ASSET_REASONS
                            ] if isinstance(issues, list) else []
                fallback = "用例执行资产缺失或无效"
            elif filename == "d0/static-assets.json":
                messages = []
                fallback = "用例依赖的静态测试资产未就绪"
            else:
                problems = blocked.get(cid) if isinstance(blocked, dict) else None
                messages = [known_reason(problem) for problem in problems] if isinstance(problems, list) else []
                fallback = "用例所需的运行环境未通过预检"
            return label, "未启动", list(dict.fromkeys(filter(None, messages))) or [fallback], source

        source = f"{prefix}cases/{cid}/runtime/preparation-failure.json"
        receipt = load(source)
        if receipt.get("result") == result and receipt.get("case_id", cid) == cid:
            return "用例前置准备", "已启动，前置准备未通过", [
                known_reason(receipt.get("reason")) or "用例前置条件未满足，未进入测试步骤"
            ], source

        source = f"{prefix}cases/{cid}/block-diagnostic.json"
        diagnostic = load(source)
        if diagnostic.get("result") == result and diagnostic.get("case_id") == cid:
            phase = diagnostic.get("phase")
            worker_phases = {"CASE_PREPARATION": ("用例前置准备", "已启动，前置准备未通过"),
                             "TEST_EXECUTION": ("用例执行", "已启动"), "CASE_WORKER": ("用例执行进程", "已启动")}
            if isinstance(phase, str) and phase in worker_phases and diagnostic.get("worker_started") is True:
                step, worker = worker_phases[phase]
                reason = known_reason(diagnostic.get("reason")) or "请查看该用例的阻断回执和已有日志"
                return step, worker, [reason], source

    status = plan.get("status")
    if result == "BLOCKED" and status == raw.get("reason"):
        messages = []
        if status == "blocked":
            messages.append("原批次只记录了用例的阻断状态，未记录具体是哪项前置条件未满足")
        if status == "manual" or plan.get("automation") == "manual":
            messages.append("手工用例，本批未自动执行")
        if status in ("active", "blocked", "manual") and "execution" in plan and not plan["execution"]:
            messages.append("批次计划缺少用例执行绑定")
        if messages:
            return "用例计划", "未启动", messages, "plan.json"

    raw_reason = raw.get("reason")
    description = known_reason(raw_reason)
    if not description:
        description = "原批次未记录具体前置原因"
        if isinstance(raw_reason, str) and raw_reason.strip().lower() not in {"", "active", "blocked", "blocked_by_dependency"}:
            description = "原批次有原始诊断，暂无可展示的结构化原因"
    return "未记录", "未确认", [description], ""


def counts(value):
    if not isinstance(value, dict):
        return {}
    return {text(k, 60): int(number(v)) for k, v in value.items() if isinstance(k, str)}


def case_record(raw, plan, batch, display_root, ownership):
    cid = raw.get("case_id") or plan.get("case_id")
    if not isinstance(cid, str) or not CASE_ID.fullmatch(cid):
        raise ValueError("invalid-case-id")
    owner = raw.get("responsibility") or ownership.get("responsibility") or {}
    author = raw.get("git_last_modifier") or ownership.get("git_last_modifier") or {}
    if not isinstance(owner, dict):
        owner = {}
    if not isinstance(author, dict):
        author = {}
    execution = plan.get("execution") or {}
    result = text(raw.get("result") or "NOT_EXECUTED", 60)
    stage = raw.get("stage") or plan.get("stage")
    base = f"{display_root}/runs/repository-daily/{batch}"
    return {
        "case_id": cid, "stage": stage if stage in STAGES else "UNKNOWN",
        "title": text(raw.get("title") or plan.get("title") or cid, 220),
        "feature_id": text(raw.get("feature_id") or plan.get("feature_id"), 100),
        "module": text(raw.get("module") or plan.get("module"), 100),
        "result": result, "test_result": text(raw.get("test_result"), 60),
        "reason": reason_summary(raw.get("reason"), result), "cause": "待分析" if result not in NON_ACTIONABLE else "—",
        "owner": text(owner.get("owner") or "未分配", 80),
        "domain": text(owner.get("domain") or "未分配", 100),
        "ownership_status": text(owner.get("status") or "UNKNOWN", 50),
        "ownership_basis": text(owner.get("basis"), 180),
        "author": text(author.get("author") or "Unknown", 80),
        "commit": text(author.get("commit"), 64),
        "profile": text(raw.get("deployment_profile") or "未记录", 50),
        "duration": number(raw.get("duration_seconds"), None),
        "executed_at": timestamp(raw.get("executed_at")),
        "acceptance": text(raw.get("acceptance_status") or "UNREVIEWED", 60),
        "semantic_review": text(raw.get("acceptance_semantic_review") or "UNREVIEWED", 60),
        "contract_hash": fingerprint(plan.get("contract_hash")),
        "implementation_hash": fingerprint(execution.get("implementation_hash") if isinstance(execution, dict) else ""),
        "evidence": [f"{base}/cases/{cid}", f"{base}/logs/{cid}.log"],
    }


def read_results(batch, summary, warnings):
    final = safe(batch, "checkpoints/results.jsonl")
    if final.is_file():
        return rows_jsonl(batch, "checkpoints/results.jsonl", warnings), "checkpoint"
    journal = safe(batch, "results.journal.jsonl")
    if journal.is_file():
        if summary.get("finished_at"):
            warnings.append("final-checkpoint-missing")
        return rows_jsonl(batch, "results.journal.jsonl", warnings), "journal"
    warnings.append("no-case-results")
    return [], "missing"


def duration(start, end):
    try:
        return max(0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())
    except (TypeError, ValueError):
        return None


def load_batch(source, folder, display_root):
    name = folder.name
    warnings = []
    status = read_json(folder, "status.json", warnings)
    summary = read_json(folder, "summary.json", warnings)
    provenance = read_json(folder, "provenance.json", warnings)
    plan = read_json(folder, "plan.json", warnings)
    progress = read_json(folder, "progress.json", warnings)
    owners = read_json(folder, "report-ownership.json", warnings).get("cases", {})
    if isinstance(owners, list):
        owners = {r.get("case_id"): r for r in owners if isinstance(r, dict)}
    if not isinstance(owners, dict):
        owners = {}
    mode = provenance.get("batch_mode")
    kind = "daily" if mode == "daily" else "targeted" if mode == "run" else "unknown"
    if mode in {"recovery", "restore"} or provenance.get("recovery_verification") is True:
        kind = "recovery"
    raw_plan = plan.get("cases", [])
    if not isinstance(raw_plan, list):
        raw_plan = []
        warnings.append("invalid-plan")
    planned_rows = {r.get("case_id"): r for r in raw_plan if isinstance(r, dict) and r.get("case_id")}
    raw_rows, result_source = read_results(folder, summary, warnings)
    result_rows = {}
    for raw in raw_rows:
        key = raw.get("case_id")
        if key in result_rows:
            warnings.append("duplicate-case-results")
        result_rows[key] = raw
    diagnostic_documents = {}

    def load_diagnostic(relative):
        if relative not in diagnostic_documents:
            diagnostic_documents[relative] = read_json(folder, relative, [])
        return diagnostic_documents[relative]

    cases = []
    for cid in sorted(set(planned_rows) | set(result_rows), key=str):
        try:
            raw, planned_case = result_rows.get(cid, {}), planned_rows.get(cid, {})
            case = case_record(raw, planned_case, name, display_root, owners.get(cid, {}))
            if case["result"] in BLOCKED:
                step, worker, reasons, source_path = block_diagnostics(raw, planned_case, load_diagnostic)
                evidence_uncreated = step == "用例计划" and raw.get("evidence") == []
                case["block_diagnostics"] = {"step": step, "worker": worker, "reasons": reasons,
                                             "source": source_path, "result_source": RESULT_FILES[result_source],
                                             "evidence_uncreated": evidence_uncreated}
                if step == "用例计划":
                    case["block_diagnostics"]["plan"] = {
                        "status": planned_case.get("status") if planned_case.get("status") in ("active", "blocked", "manual") else None,
                        "automation": planned_case.get("automation") if planned_case.get("automation") in ("automated", "manual") else None,
                        "has_execution_binding": bool(planned_case["execution"]) if "execution" in planned_case else None,
                    }
                    reviewed = reviewed_block_reason(name, cid, case["contract_hash"], case["commit"])
                    if reviewed:
                        explanation, definition = reviewed
                        reasons = [explanation]
                        case["block_diagnostics"].update(reasons=reasons, case_definition=definition)
                case["reason"] = "；".join(reasons)
                if evidence_uncreated:
                    case["evidence"] = []
            elif case["result"] == "RETIRED" and planned_case.get("status") == "retired" and raw.get("evidence") == []:
                case["execution_note"] = "用例已退役，本批未执行。结果见批次计划与结果台账。"
                case["evidence"] = []
            cases.append(case)
        except (ValueError, TypeError):
            warnings.append("invalid-case-record")
    calculated = dict(Counter(r["result"] for r in cases))
    final_counts = counts(summary.get("counts")) if isinstance(summary.get("counts"), dict) else calculated
    if summary.get("counts") and calculated != {k: v for k, v in final_counts.items() if v}:
        warnings.append("summary-results-disagree")
    planned = int(number(summary.get("planned"), number(progress.get("planned"), len(planned_rows))))
    recorded = int(number(summary.get("recorded"), len(result_rows)))
    if raw_plan and planned != len(planned_rows):
        warnings.append("plan-size-disagrees")
    if summary and recorded != len(result_rows):
        warnings.append("record-count-disagrees")
    if summary.get("counts") and sum(final_counts.values()) != recorded:
        warnings.append("summary-count-total-disagrees")
    exempt = sum(final_counts.get(k, 0) for k in ("RETIRED", "SKIPPED_BY_POLICY", "SKIPPED"))
    denominator = max(0, planned - exempt)
    stage_status = status.get("stages") if isinstance(status.get("stages"), dict) else {}
    stages = []
    for stage in STAGES:
        selected = [r for r in cases if r["stage"] == stage]
        stages.append({"id": stage, "status": text(stage_status.get(stage) or "UNKNOWN", 60),
                       "planned": len(selected), "counts": dict(Counter(r["result"] for r in selected)),
                       "case_duration_sum": sum(r["duration"] or 0 for r in selected)})
    restoration = read_json(folder, "restoration.json", warnings)
    notification = read_json(folder, "notification.json", warnings)
    publication = read_json(source, f"state/report-publications/{name}/receipt.json", warnings)
    start = timestamp(status.get("started_at"))
    finish = timestamp(summary.get("finished_at") or status.get("finished_at"))
    head = provenance.get("head")
    head = head if isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head) else None
    state = text(summary.get("status") or status.get("status") or "UNKNOWN", 60)
    asset_validation = summary.get("asset_validation")
    asset_validation = asset_validation if isinstance(asset_validation, dict) else None
    if (asset_validation and asset_validation.get("status") in {"INCOMPLETE", "INVALID"}) or summary.get("coverage_integrity") == "INCOMPLETE":
        warnings.append("测试资产或覆盖完整性异常；用例通过率不代表全量验收通过，详见 D6 报告")
    key = "b-" + hashlib.sha256(name.encode()).hexdigest()[:18]
    return {
        "schema_version": SCHEMA, "id": key, "batch": name, "kind": kind,
        "head": head, "started_at": start, "finished_at": finish,
        "branch": text(provenance.get("branch") or "未记录", 100),
        "status": state, "duration": duration(start, finish), "counts": final_counts,
        "planned": planned, "recorded": recorded, "denominator": denominator,
        "pass_rate": round(100 * final_counts.get("PASS", 0) / denominator, 2) if denominator else None,
        "execution_complete": summary.get("execution_complete") if isinstance(summary.get("execution_complete"), bool) else None,
        "d6_complete": summary.get("d6_complete") if isinstance(summary.get("d6_complete"), bool) else None,
        "acceptance_counts": counts(summary.get("acceptance_counts")),
        "asset_validation": {"status": asset_validation.get("status") if asset_validation.get("status") in
                             {"VALID", "INVALID", "INCOMPLETE"} else "UNKNOWN",
                             "issue_count": int(number(asset_validation.get("issue_count"), 0))}
                            if asset_validation else None,
        "result_source": result_source, "warnings": sorted(set(warnings)),
        "stages": stages, "cases": cases,
        "closure": {"local_restoration": text(restoration.get("status") or "UNKNOWN", 60),
                    "local_verified": status.get("local_restored_and_verified") if isinstance(status.get("local_restored_and_verified"), bool) else None,
                    "notification": text(notification.get("status") or "UNKNOWN", 60),
                    "publication": text(publication.get("status") or "UNKNOWN", 60),
                    "sync": "NOT_VERIFIED", "binary_evidence": "UBUNTU_ONLY"},
        "source_path": f"{display_root}/runs/repository-daily/{name}",
    }


def workflow_links(source):
    """Only parse fixed launcher receipts, never export arbitrary workflow logs."""
    result = {}
    root = safe(source, "runs/github-actions")
    if not root.is_dir():
        return result
    for f in root.iterdir():
        if f.is_symlink() or not re.fullmatch(r"run-\d+-attempt-\d+\.log", f.name) or f.stat().st_size > MAX_JSON:
            continue
        run_id = re.search(r"run-(\d+)", f.name).group(1)
        with f.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                match = re.match(r"Daily launch: (.+)/runs/daily-launch/([^/;]+);", line)
                if match and ID.fullmatch(match.group(2)):
                    result[match.group(2)] = {"run_id": run_id, "url": f"https://github.com/ModelEngine-Group/nexent/actions/runs/{run_id}"}
    return result


def launches(source, display_root):
    root = safe(source, "runs/daily-launch")
    result = []
    links = workflow_links(source)
    if not root.is_dir():
        return result
    for folder in root.iterdir():
        if folder.is_symlink() or not folder.is_dir() or not ID.fullmatch(folder.name):
            continue
        warnings = []
        state = read_json(folder, "status.json", warnings)
        if not state:
            continue
        head = state.get("head")
        result.append({"id": folder.name, "started_at": timestamp(state.get("started_at")),
                       "finished_at": timestamp(state.get("finished_at")), "status": text(state.get("status"), 60),
                       "head": head if isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head) else None,
                       "has_error": bool(state.get("error")),
                       "reason": reason_summary(state.get("error"), "LAUNCH") if state.get("error") else "未记录独立启动错误；是否进入测试请查看批次记录",
                       "workflow": links.get(folder.name), "warnings": warnings,
                       "source_path": f"{display_root}/runs/daily-launch/{folder.name}",
                       "batch_link": None})
    return sorted(result, key=lambda r: r["started_at"] or "", reverse=True)


def atomic_json(path, payload):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("unsafe-output-path")
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode()
    descriptor, temporary = tempfile.mkstemp(prefix=".export-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(encoded)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o640)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def collect(source, destination, display_root=None, routing_file=None):
    source, destination = Path(source).absolute(), Path(destination).absolute()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("output-must-be-outside-test-home")
    if source.is_symlink() or destination.is_symlink():
        raise ValueError("symlinked-root")
    display_root = display_root or str(source).replace("\\", "/")
    routing_metadata, routing_payload = load_current(routing_file)
    entries, errors = [], []
    previous = read_json(destination, 'index.json', []) if destination.exists() else {}
    prior = {r.get('batch'): r for r in previous.get('batches', [])
             if isinstance(r, dict) and isinstance(r.get('batch'), str)}
    seen = set()
    root = safe(source, "runs/repository-daily")
    if not root.is_dir():
        raise ValueError("missing-repository-daily-directory")
    for folder in sorted(root.iterdir()):
        if folder.is_symlink() or not folder.is_dir() or not ID.fullmatch(folder.name):
            continue
        try:
            batch = load_batch(source, folder, display_root)
            if folder.name in prior and any(w.startswith('invalid:') for w in batch['warnings']):
                errors.append({'batch': text(folder.name), 'error': '原始元数据损坏；保留上次有效脱敏快照'})
                continue
            batch = apply_current(batch, routing_metadata, routing_payload, text)
            encoded = json.dumps(batch, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
            digest = hashlib.sha256(encoded).hexdigest()[:20]
            filename = f"{batch['id']}.{digest}.json"
            path = destination / 'batches' / filename
            if not path.exists():
                atomic_json(path, batch)
            overview = {k: v for k, v in batch.items() if k not in {"cases", "stages"}}
            overview["data_file"] = "batches/" + filename
            overview["data_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            overview["source_available"] = True
            entries.append(overview)
            seen.add(folder.name)
        except PermissionError:
            errors.append({"batch": text(folder.name), "error": "原始批次目录权限不足；未修改权限或原件"})
        except (OSError, ValueError, TypeError, KeyError):
            errors.append({"batch": text(folder.name), "error": "无法解析该批次；原始数据未修改"})
    for name, entry in prior.items():
        if name in seen:
            continue
        relative = entry.get('data_file', '')
        if not re.fullmatch(r'batches/b-[0-9a-f]{18}\.[0-9a-f]{20}\.json', relative):
            continue
        path = safe(destination, relative)
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == entry.get('data_sha256'):
            archived = dict(entry)
            if routing_file is not None:
                saved = json.loads(path.read_text(encoding='utf-8'))
                saved = apply_current(saved, routing_metadata, routing_payload, text)
                saved['source_available'] = False
                encoded = json.dumps(saved, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
                filename = f"{saved['id']}.{hashlib.sha256(encoded).hexdigest()[:20]}.json"
                target = destination / 'batches' / filename
                if not target.exists():
                    atomic_json(target, saved)
                archived = {k: v for k, v in saved.items() if k not in {'cases', 'stages'}}
                archived.update(data_file='batches/' + filename, data_sha256=hashlib.sha256(target.read_bytes()).hexdigest())
            archived['source_available'] = False
            entries.append(archived)
    entries.sort(key=lambda r: r['started_at'] or '', reverse=True)
    index = {"schema_version": SCHEMA, "generated_at": now(), "collector_interval_seconds": 60,
             "latest_daily": next((r['id'] for r in entries if r['kind'] == 'daily'), None),
             "batches": entries, "launches": launches(source, display_root), "errors": errors,
             "current_routing": routing_metadata,
             "limitations": ["仅包含本机可读记录；异机 Runner 或 GitHub 接单前失败不自动收录", "负责人按版本化责任田映射展示；不代表缺陷归因，历史原件不修改", "白名单证据可下载；共享同步状态未经独立验证", "故障摘要为固定脱敏描述；详细原件留在 Ubuntu"]}
    atomic_json(destination / 'index.json', index)
    return index


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--display-root')
    parser.add_argument('--routing', type=Path, help='Metadata-only versioned current-ownership.json export')
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--interval', type=int, default=60)
    args = parser.parse_args(argv)
    while True:
        try:
            index = collect(args.source, args.output, args.display_root, args.routing)
            print(json.dumps({'at': now(), 'batches': len(index['batches']), 'errors': len(index['errors'])}), flush=True)
        except Exception as exc:
            # Keep the last good index; its old timestamp makes failure visible.
            print(json.dumps({'at': now(), 'error': type(exc).__name__}), flush=True)
            if not args.watch:
                return 1
        if not args.watch:
            return 0
        time.sleep(max(10, args.interval))


if __name__ == '__main__':
    raise SystemExit(main())
