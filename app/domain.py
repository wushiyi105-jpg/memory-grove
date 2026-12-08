from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from typing import Any

TITLE = "Memory Grove"
TAGLINE = "给长期记忆加来源、有效期和冲突修订，避免旧事实悄悄覆盖新事实。"
VERSION = "0.2.3"
KIND = "memory_fact"

STATUS_LABEL = {
    "active": "生效",
    "conflict": "有冲突",
    "superseded": "已替代",
    "expired": "已过期",
}

CAPABILITIES = [
    {"key": "judge", "label": "判断", "hint": "判断当前记忆集是否可信、哪里有冲突或过期"},
    {"key": "explain", "label": "解释", "hint": "解释冲突、来源与有效期的来龙去脉"},
    {"key": "generate", "label": "生成", "hint": "生成可编辑的修订与清理方案"},
    {"key": "observe", "label": "观察", "hint": "按工具结果逐步检查冲突与来源"},
]
MODEL_REVIEW_CAPABILITIES = ("judge", "explain", "generate", "observe")
REQUIRED_REVIEW_CAPABILITIES = ("judge", "generate")

FIELDS = [
    {
        "name": "subject",
        "label": "记忆主题",
        "type": "text",
        "required": True,
        "placeholder": "客户A的偏好",
        "maxlength": 80,
    },
    {
        "name": "fact",
        "label": "事实",
        "type": "text",
        "required": True,
        "placeholder": "偏好邮件沟通",
        "maxlength": 300,
    },
    {
        "name": "source",
        "label": "来源",
        "type": "text",
        "required": True,
        "placeholder": "2026-12-05 客户会议纪要",
        "maxlength": 300,
    },
    {
        "name": "valid_until",
        "label": "有效期（可空，YYYY-MM-DD）",
        "type": "text",
        "placeholder": "2027-12-31",
        "maxlength": 10,
    },
    {
        "name": "supersedes_id",
        "label": "替代哪条记忆 ID（可空）",
        "type": "text",
        "placeholder": "旧记忆的 12 位 ID",
        "maxlength": 32,
    },
]
ACTIONS = [
    {"value": "resolve", "label": "处理冲突"},
]

_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def digest(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _date(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not _DATE.match(text):
        raise ValueError("有效期必须是 YYYY-MM-DD 或留空")
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("有效期不是有效日期") from exc
    return text


def _id(value: Any) -> str:
    text = str(value or "").strip()
    if text and not _ID.match(text):
        raise ValueError("记忆 ID 只能使用字母、数字、下划线或短横线")
    return text


def _text(value: Any, label: str, limit: int) -> str:
    text = str(value or "").strip()
    if not 1 <= len(text) <= limit:
        raise ValueError(f"{label}必须在 1 到 {limit} 个字符之间")
    return text


def _records(existing: Any) -> list[dict[str, Any]]:
    return [item for item in (existing or []) if item.get("kind", KIND) == KIND]


def _expired(valid_until: str, today: str | None = None) -> bool:
    return bool(valid_until) and valid_until < (today or _today())


def _status(valid_until: str, conflict: bool, today: str | None = None) -> str:
    if _expired(valid_until, today):
        return "expired"
    if conflict:
        return "conflict"
    return "active"


def _conflict_ids(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = str(value or "").replace("，", ",").split(",")
    result = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def _conflict_detail(ids: list[str]) -> str:
    return f"与 {'、'.join(ids)} 冲突" if ids else "无冲突"


def _update_conflict_check(result: dict[str, Any], ids: list[str]) -> None:
    checks = []
    found = False
    for check in result.get("checks", []):
        item = dict(check)
        if item.get("key") == "conflict":
            item["ok"] = not ids
            item["detail"] = _conflict_detail(ids)
            found = True
        checks.append(item)
    if not found:
        checks.append({"key": "conflict", "label": "同主题无冲突", "ok": not ids, "detail": _conflict_detail(ids)})
    result["checks"] = checks


def _apply_conflict_state(result: dict[str, Any], ids: list[str]) -> dict[str, Any]:
    ids = [] if _expired(str(result.get("valid_until", ""))) else _conflict_ids(ids)
    result["conflict_ids"] = ids
    result["conflict_with"] = ids[0] if ids else ""
    result["status"] = _status(str(result.get("valid_until", "")), bool(ids))
    result["active_fact"] = result.get("fact", "") if result["status"] == "active" else ""
    _update_conflict_check(result, ids)
    result["summary"] = (
        f"{result.get('subject', '')} · {result.get('fact', '')} · "
        f"{STATUS_LABEL.get(result['status'], result['status'])}"
    )
    return result


def create(p: dict[str, Any], existing: Any = None) -> dict[str, Any]:
    subject = _text(p.get("subject", ""), "记忆主题", 80)
    fact = _text(p.get("fact", ""), "事实", 300)
    source = _text(p.get("source", ""), "来源", 300)
    valid_until = _date(p.get("valid_until", ""))
    supersedes = _id(p.get("supersedes_id", ""))
    records = _records(existing)
    target = None
    if supersedes:
        target = next((item for item in records if item.get("id") == supersedes), None)
        if not target:
            raise ValueError("要替代的记忆不存在")
        if target.get("payload", {}).get("subject") != subject:
            raise ValueError("只能替代同一记忆主题的事实")
        if target.get("result", {}).get("status") == "superseded":
            raise ValueError("目标记忆已经被替代")

    conflicts = [
        item
        for item in records
        if item.get("payload", {}).get("subject") == subject
        and item.get("result", {}).get("status") in {"active", "conflict"}
        and item.get("id") != supersedes
        and item.get("payload", {}).get("fact") != fact
        and not _expired(str(item.get("result", {}).get("valid_until", "")))
    ]
    conflict_ids = _conflict_ids([str(item["id"]) for item in conflicts])
    result = {
        "subject": subject,
        "fact": fact,
        "source": source,
        "valid_until": valid_until,
        "supersedes_id": supersedes,
        "conflict_ids": conflict_ids,
        "conflict_with": conflict_ids[0] if conflict_ids else "",
        "status": _status(valid_until, bool(conflict_ids)),
        "active_fact": fact if _status(valid_until, bool(conflict_ids)) == "active" else "",
        "checks": [
            {"key": "source", "label": "来源已记录", "ok": True, "detail": source},
            {
                "key": "expiry",
                "label": "有效期格式",
                "ok": True,
                "detail": valid_until or "长期有效",
            },
            {
                "key": "lineage",
                "label": "替代关系",
                "ok": True,
                "detail": f"替代 {supersedes}" if supersedes else "新建事实",
            },
            {
                "key": "conflict",
                "label": "同主题无冲突",
                "ok": not conflict_ids,
                "detail": _conflict_detail(conflict_ids),
            },
        ],
        "resolution": {},
        "memo": "",
    }
    return _apply_conflict_state(result, conflict_ids)


def act(record: dict[str, Any], action: str, form: dict[str, Any]) -> dict[str, Any]:
    if action != "resolve":
        raise ValueError("未知操作")
    choice = str(form.get("choice", "")).strip() or str(form.get("note", "")).strip() or "keep_new"
    if choice not in {"keep_new", "keep_old", "retract"}:
        raise ValueError("处理方式只能是保留新事实、保留旧事实或撤回新事实")
    result = dict(record["result"])
    ids = _conflict_ids(result.get("conflict_ids") or result.get("conflict_with") or "")
    target_id = str(form.get("target_id", "")).strip()
    if target_id and target_id not in ids:
        raise ValueError("冲突对象不在当前待处理集合中")
    if not target_id and len(ids) > 1 and choice == "keep_new":
        raise ValueError("存在多个冲突对象，请指定要替代的一条")
    selected = target_id or (ids[0] if ids else "")
    if choice == "keep_new":
        remaining = [item for item in ids if item != selected]
        _apply_conflict_state(result, remaining)
        result["resolution"] = {
            "choice": choice,
            "target_id": selected,
            "note": f"保留新事实，替代 {selected}" if selected else "新事实生效",
        }
    elif choice == "keep_old":
        result["status"] = "superseded"
        result["active_fact"] = ""
        result["conflict_ids"] = []
        result["conflict_with"] = ""
        result["resolution"] = {"choice": choice, "target_id": selected, "note": "旧事实保留，本条标记为已替代"}
        _update_conflict_check(result, [])
        result["summary"] = f"{result.get('subject', '')} · 保留旧事实 · {STATUS_LABEL['superseded']}"
    else:
        result["status"] = "superseded"
        result["active_fact"] = ""
        result["conflict_ids"] = []
        result["conflict_with"] = ""
        result["resolution"] = {"choice": choice, "target_id": selected, "note": "新事实撤回"}
        _update_conflict_check(result, [])
        result["summary"] = f"{result.get('subject', '')} · 已撤回 · {STATUS_LABEL['superseded']}"
    return result


def save_memo(record: dict[str, Any], form: dict[str, Any]) -> dict[str, Any]:
    memo = str(form.get("memo", "")).strip()
    if len(memo) > 500:
        raise ValueError("备注不能超过 500 个字符")
    result = dict(record["result"])
    result["memo"] = memo
    return result


def superseded_result(record: dict[str, Any], new_id: str) -> dict[str, Any]:
    result = dict(record["result"])
    result["status"] = "superseded"
    result["active_fact"] = ""
    result["superseded_by"] = new_id
    result["conflict_ids"] = []
    result["conflict_with"] = ""
    _update_conflict_check(result, [])
    result["summary"] = f"{result.get('subject', '')} · 已被 {new_id} 替代"
    return result


def reconcile(records: Any) -> list[dict[str, Any]]:
    """Recompute every live record in each subject from the same in-memory set.

    The caller must run this inside one SQLite write transaction and persist the
    returned changes with their observed versions.
    """
    items = _records(records)
    updates: dict[str, dict[str, Any]] = {}
    subjects = {str(item.get("payload", {}).get("subject", "")) for item in items}
    for subject in subjects:
        group = [item for item in items if str(item.get("payload", {}).get("subject", "")) == subject]
        live = [
            item
            for item in group
            if item.get("result", {}).get("status") in {"active", "conflict"}
            and not _expired(str(item.get("result", {}).get("valid_until", "")))
        ]
        for item in group:
            current = item.get("result", {})
            if current.get("status") == "superseded":
                continue
            valid_until = str(current.get("valid_until", ""))
            if _expired(valid_until):
                desired = dict(current)
                desired["status"] = "expired"
                desired["active_fact"] = ""
                desired["conflict_ids"] = []
                desired["conflict_with"] = ""
                _update_conflict_check(desired, [])
                desired["summary"] = f"{subject} · {current.get('fact', '')} · {STATUS_LABEL['expired']}"
            else:
                others = [
                    other
                    for other in live
                    if other.get("id") != item.get("id")
                    and other.get("payload", {}).get("fact") != item.get("payload", {}).get("fact")
                ]
                desired = _apply_conflict_state(dict(current), [str(other["id"]) for other in others])
            if digest(snapshot(desired)) != digest(snapshot(current)):
                updates[str(item["id"])] = desired
    return [{"id": rid, "result": result} for rid, result in updates.items()]


def snapshot(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "subject": result.get("subject"),
        "fact": result.get("fact"),
        "source": result.get("source"),
        "valid_until": result.get("valid_until"),
        "supersedes_id": result.get("supersedes_id"),
        "superseded_by": result.get("superseded_by", ""),
        "conflict_ids": result.get("conflict_ids", []),
        "conflict_with": result.get("conflict_with"),
        "status": result.get("status"),
        "active_fact": result.get("active_fact"),
        "checks": result.get("checks", []),
        "resolution": result.get("resolution", {}),
        "memo": result.get("memo", ""),
    }


def context_digest(records: Any) -> str:
    items = sorted(_records(records), key=lambda item: str(item.get("id", "")))
    return digest([{"id": item.get("id"), "result": snapshot(item.get("result", {}))} for item in items])


def memory_context(records: list[dict[str, Any]], subject: str | None = None) -> dict[str, Any]:
    items = _records(records)
    if subject is not None:
        items = [item for item in items if str(item.get("payload", {}).get("subject", "")) == subject]
    active = [item for item in items if item["result"].get("status") == "active"]
    conflicts = [item for item in items if item["result"].get("status") == "conflict"]
    expired = [item for item in items if item["result"].get("status") == "expired"]
    superseded = [item for item in items if item["result"].get("status") == "superseded"]
    today = _today()
    expiring = []
    for item in active:
        valid_until = str(item["result"].get("valid_until", ""))
        if not valid_until:
            continue
        try:
            days = (date.fromisoformat(valid_until) - date.fromisoformat(today)).days
        except ValueError:
            continue
        if 0 <= days <= 60:
            expiring.append({"id": item["id"], "subject": item["payload"].get("subject"), "valid_until": valid_until, "days": days})
    return {
        "total": len(items),
        "active": len(active),
        "conflicts": len(conflicts),
        "expired": len(expired),
        "superseded": len(superseded),
        "subjects": sorted({str(item["payload"].get("subject", "")) for item in items}),
        "conflict_items": [
            {
                "id": item["id"],
                "subject": item["payload"].get("subject"),
                "fact": item["result"].get("fact"),
                "source": item["result"].get("source"),
                "conflict_ids": _conflict_ids(item["result"].get("conflict_ids") or item["result"].get("conflict_with") or ""),
                "conflict_with": item["result"].get("conflict_with"),
            }
            for item in conflicts
        ],
        "expired_items": [
            {"id": item["id"], "subject": item["payload"].get("subject"), "fact": item["result"].get("fact")}
            for item in expired
        ],
        "expiring": expiring,
        "recent": [
            {
                "id": item["id"],
                "subject": item["payload"].get("subject"),
                "fact": item["result"].get("fact"),
                "status": item["result"].get("status"),
                "created_at": item.get("created_at"),
            }
            for item in sorted(items, key=lambda value: str(value.get("created_at", "")), reverse=True)[:5]
        ],
    }


def substantive_model_output(
    capability: str,
    output: dict[str, Any],
    valid_ids: list[str] | None = None,
) -> bool:
    """Return whether a model output is substantial enough to become formal review.

    A syntactically valid but empty answer must never unlock the conflict gate.
    """
    if not isinstance(output, dict):
        return False
    if capability == "judge":
        verdict = str(output.get("verdict", ""))
        risk = str(output.get("risk", ""))
        findings = output.get("findings") or []
        return (
            verdict in {"usable", "needs_tuning", "blocked"}
            and risk in {"low", "medium", "high"}
            and (bool(findings) or bool(str(output.get("next_action", "")).strip()))
        )
    if capability == "explain":
        return bool(str(output.get("title", "")).strip()) and bool(str(output.get("body", "")).strip())
    if capability == "generate":
        suggestions = output.get("suggestions") or []
        if not isinstance(suggestions, list) or not suggestions:
            return False
        if not str(output.get("title", "")).strip() or not str(output.get("body", "")).strip():
            return False
        ids = {str(value) for value in (valid_ids or [])}
        for suggestion in suggestions:
            if not isinstance(suggestion, dict):
                return False
            qid = str(suggestion.get("qid", ""))
            if qid != "*" and qid not in ids:
                return False
            if not str(suggestion.get("suggestion", "")).strip():
                return False
        return True
    if capability == "observe":
        steps = output.get("steps") or []
        if not isinstance(steps, list) or not steps:
            return False
        if not str(output.get("summary", "")).strip():
            return False
        return all(
            isinstance(step, dict)
            and bool(str(step.get("tool", "")).strip())
            and isinstance(step.get("result"), dict)
            for step in steps
        )
    return False


def adopt_model_output(
    result: dict[str, Any],
    capability: str,
    output: dict[str, Any],
    *,
    run_id: str,
    model: str,
    created_at: str,
    expected_version: int,
    bound_version: int,
    context_digest: str,
    valid_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Add a validated model review to the record's formal review pack."""
    if capability not in MODEL_REVIEW_CAPABILITIES:
        raise ValueError("未知模型复核能力")
    if not substantive_model_output(capability, output, valid_ids=valid_ids):
        raise ValueError("模型输出缺少实质内容，不能写入正式复核")
    result = dict(result)
    previous = result.get("model_review") if isinstance(result.get("model_review"), dict) else {}
    entries = dict(previous.get("entries") or {}) if int(previous.get("bound_version", -1)) == int(expected_version) else {}
    entries[capability] = {
        "run_id": run_id,
        "model": model,
        "created_at": created_at,
        "output": output,
    }
    result["model_review"] = {
        "bound_version": int(bound_version),
        "context_digest": context_digest,
        "updated_at": created_at,
        "entries": entries,
    }
    result["review_state"] = "model_reviewed"
    return result


def assert_model_review_current(
    result: dict[str, Any],
    *,
    record_version: int,
    context_digest: str,
) -> None:
    """Hard gate: a conflict action needs a current, adopted model review pack."""
    pack = result.get("model_review") if isinstance(result.get("model_review"), dict) else {}
    entries = pack.get("entries") if isinstance(pack.get("entries"), dict) else {}
    missing = [key for key in REQUIRED_REVIEW_CAPABILITIES if key not in entries]
    if missing:
        raise ValueError("提交冲突处理前须先采纳判断与生成的模型复核")
    if int(pack.get("bound_version", -1)) != int(record_version):
        raise ValueError("模型复核基于旧版本，请重新运行并采纳")
    if not pack.get("context_digest") or pack.get("context_digest") != context_digest:
        raise ValueError("记忆集已变化，模型复核失效，请重新运行并采纳")


def model_review_status(
    result: dict[str, Any],
    *,
    record_version: int,
    context_digest: str,
) -> tuple[bool, str]:
    try:
        assert_model_review_current(result, record_version=record_version, context_digest=context_digest)
    except ValueError as exc:
        return False, str(exc)
    return True, ""


TOOL_SPECS = [
    {"name": "list_conflicts", "description": "列出同主题不同事实的冲突记忆", "args": {}},
    {"name": "fact_detail", "description": "读取一条记忆的事实、来源、有效期与状态", "args": {"id": "string"}},
    {"name": "source_policy", "description": "读取来源、有效期和冲突处理规则", "args": {}},
    {"name": "finish", "description": "结束观察并给出结论", "args": {}},
]


def run_tool(
    records: list[dict[str, Any]],
    tool: str,
    args: dict[str, Any] | None = None,
    *,
    subject: str | None = None,
) -> dict[str, Any]:
    args = args or {}
    context = memory_context(records, subject)
    if tool == "list_conflicts":
        return {"tool": tool, "count": context["conflicts"], "conflicts": context["conflict_items"]}
    if tool == "fact_detail":
        fact_id = str(args.get("id", "")).strip()
        if not fact_id:
            raise ValueError("fact_detail 需要记忆 ID")
        record = next((item for item in _records(records) if item.get("id") == fact_id), None)
        if not record:
            raise ValueError(f"记忆不存在：{fact_id}")
        if subject is not None and str(record.get("payload", {}).get("subject", "")) != subject:
            raise ValueError("只能读取当前主题内的记忆")
        return {"tool": tool, "record": {"id": record["id"], "payload": record["payload"], "result": record["result"]}}
    if tool == "source_policy":
        return {
            "tool": tool,
            "rules": [
                "每条事实必须有来源",
                "同一主题只能有一条生效事实",
                "有效期过后不得继续当作当前事实",
                "冲突必须由人确认保留哪一条",
                "同一主题存在多条不同事实时，必须保留尚未解决的冲突，逐条处理",
            ],
        }
    if tool == "finish":
        return {
            "tool": tool,
            "summary": f"{context['total']} 条记忆，{context['conflicts']} 条冲突，{context['expired']} 条过期。",
            "status": "needs_attention" if context["conflicts"] or context["expired"] else "healthy",
        }
    raise ValueError(f"未登记的工具：{tool}")


def demo() -> dict[str, Any]:
    old = {
        "id": "old1",
        "payload": {"subject": "客户A的偏好", "fact": "偏好电话沟通", "source": "2026-11-20 销售记录"},
        "result": {"status": "active"},
        "created_at": "2026-11-20T00:00:00+00:00",
    }
    created = create(
        {
            "subject": "客户A的偏好",
            "fact": "偏好邮件沟通",
            "source": "2026-12-05 客户会议纪要",
            "supersedes_id": "old1",
        },
        existing=[old],
    )
    return {"created": created, "action": act({"id": "new1", "result": created}, "resolve", {"choice": "keep_new"})}
