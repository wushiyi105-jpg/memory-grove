from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from typing import Any

TITLE = "Memory Grove"
TAGLINE = "给长期记忆加来源、有效期和冲突修订，避免旧事实悄悄覆盖新事实。"
VERSION = "0.2.0"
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
    if conflict:
        return "conflict"
    if _expired(valid_until, today):
        return "expired"
    return "active"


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

    active = [
        item
        for item in records
        if item.get("payload", {}).get("subject") == subject
        and item.get("result", {}).get("status") == "active"
        and item.get("id") != supersedes
    ]
    conflict = next((item for item in active if item.get("payload", {}).get("fact") != fact), None)
    conflict_with = "" if target or not conflict else str(conflict["id"])
    status = _status(valid_until, bool(conflict_with))
    checks = [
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
            "ok": not conflict_with,
            "detail": f"与 {conflict_with} 冲突" if conflict_with else "无冲突",
        },
    ]
    result = {
        "subject": subject,
        "fact": fact,
        "source": source,
        "valid_until": valid_until,
        "supersedes_id": supersedes,
        "conflict_with": conflict_with,
        "status": status,
        "active_fact": fact if status in {"active", "conflict"} else "",
        "checks": checks,
        "resolution": {},
        "memo": "",
        "summary": f"{subject} · {fact} · {STATUS_LABEL[status]}",
    }
    return result


def act(record: dict[str, Any], action: str, form: dict[str, Any]) -> dict[str, Any]:
    if action != "resolve":
        raise ValueError("未知操作")
    choice = str(form.get("choice", "")).strip() or str(form.get("note", "")).strip() or "keep_new"
    if choice not in {"keep_new", "keep_old", "retract"}:
        raise ValueError("处理方式只能是保留新事实、保留旧事实或撤回新事实")
    result = dict(record["result"])
    if choice == "keep_old":
        result["status"] = "superseded"
        result["active_fact"] = ""
        result["resolution"] = {"choice": choice, "note": "旧事实保留"}
    elif choice == "retract":
        result["status"] = "superseded"
        result["active_fact"] = ""
        result["resolution"] = {"choice": choice, "note": "新事实撤回"}
    else:
        result["status"] = _status(str(result.get("valid_until", "")), False)
        result["active_fact"] = result.get("fact", "")
        result["resolution"] = {"choice": choice, "note": "新事实生效"}
    result["conflict_with"] = ""
    checks = []
    for check in result.get("checks", []):
        item = dict(check)
        if item.get("key") == "conflict":
            item["ok"] = True
            item["detail"] = "冲突已处理"
        checks.append(item)
    result["checks"] = checks
    result["summary"] = f"{result.get('subject', '')} · 冲突已处理 · {STATUS_LABEL.get(result['status'], result['status'])}"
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
    result["conflict_with"] = ""
    result["summary"] = f"{result.get('subject', '')} · 已被 {new_id} 替代"
    return result


def snapshot(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "subject": result.get("subject"),
        "fact": result.get("fact"),
        "source": result.get("source"),
        "valid_until": result.get("valid_until"),
        "supersedes_id": result.get("supersedes_id"),
        "conflict_with": result.get("conflict_with"),
        "status": result.get("status"),
        "active_fact": result.get("active_fact"),
        "checks": result.get("checks", []),
        "resolution": result.get("resolution", {}),
        "memo": result.get("memo", ""),
    }


def memory_context(records: list[dict[str, Any]]) -> dict[str, Any]:
    items = _records(records)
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


def local_output(capability: str, item: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    context = memory_context(records)
    if capability == "judge":
        if context["conflicts"] >= 3:
            verdict, risk = "blocked", "high"
        elif context["conflicts"] or context["expired"]:
            verdict, risk = "needs_tuning", "medium"
        else:
            verdict, risk = "usable", "low"
        findings = [
            {"qid": entry["id"], "finding": f"{entry['subject']} 与 {entry['conflict_with']} 冲突"}
            for entry in context["conflict_items"][:5]
        ] + [
            {"qid": entry["id"], "finding": f"{entry['subject']} 已过期"}
            for entry in context["expired_items"][:5]
        ]
        return {
            "verdict": verdict,
            "risk": risk,
            "confidence": 0.8,
            "findings": findings,
            "missing": [],
            "next_action": "先处理冲突并复核过期事实，再用同一主题重新写入带来源的新事实",
        }
    if capability == "explain":
        citations = [entry["id"] for entry in context["conflict_items"][:5] + context["expired_items"][:5]]
        body = (
            f"当前共 {context['total']} 条记忆，其中 {context['active']} 条生效、"
            f"{context['conflicts']} 条冲突、{context['expired']} 条过期。"
        )
        if context["conflict_items"]:
            body += " 冲突来自 " + "、".join(entry["subject"] for entry in context["conflict_items"][:5]) + "，这些主题存在不同事实。"
        if context["expired_items"]:
            body += " 另有 " + "、".join(entry["subject"] for entry in context["expired_items"][:5]) + " 已超过有效期。"
        if not citations:
            body += " 当前没有冲突或过期记忆，但仍需核对来源是否可追溯。"
        return {
            "title": "记忆集为什么呈现这个状态",
            "body": body,
            "citations": citations,
            "uncertainties": ["来源是文本描述，未做外部系统验真", "有效期依赖写入者填写，未自动刷新外部事实"],
        }
    if capability == "generate":
        suggestions = []
        for entry in context["conflict_items"]:
            suggestions.append({"qid": entry["id"], "suggestion": f"核对 {entry['subject']} 的新旧来源；若新来源可信，保留新事实并替代 {entry['conflict_with']}"})
        for entry in context["expired_items"]:
            suggestions.append({"qid": entry["id"], "suggestion": f"将 {entry['subject']} 标记为过期，补充新来源后再写入"})
        if not suggestions:
            suggestions.append({"qid": "*", "suggestion": "当前无冲突或过期；继续为高风险主题补充来源和有效期"})
        lines = [f"# {context['subjects'][0] if context['subjects'] else 'Memory Grove'} 修订方案", ""]
        for suggestion in suggestions:
            lines.append(f"- [{suggestion['qid']}] {suggestion['suggestion']}")
        return {"title": "下一轮记忆修订方案", "body": "\n".join(lines), "suggestions": suggestions, "editable": True}
    raise ValueError("未知模型能力")


def _local_observe(records: list[dict[str, Any]]) -> dict[str, Any]:
    context = memory_context(records)
    steps: list[dict[str, Any]] = []
    first = run_tool(records, "list_conflicts")
    steps.append({"tool": "list_conflicts", "args": {}, "result": first, "reason": "先确认冲突数量"})
    if first["count"]:
        fact_id = first["conflicts"][0]["id"]
        detail = run_tool(records, "fact_detail", {"id": fact_id})
        steps.append({"tool": "fact_detail", "args": {"id": fact_id}, "result": detail, "reason": "读取首个冲突的事实与来源"})
        branch = "conflicts"
    else:
        branch = "clean"
    policy = run_tool(records, "source_policy")
    steps.append({"tool": "source_policy", "args": {}, "result": policy, "reason": "核对来源与有效期规则"})
    finish = run_tool(records, "finish")
    steps.append({"tool": "finish", "args": {}, "result": finish, "reason": "已获得足够信息，结束观察"})
    return {
        "title": "观察结论",
        "branch": branch,
        "summary": f"{context['total']} 条记忆，{context['conflicts']} 条冲突，{context['expired']} 条过期。",
        "steps": steps,
        "status": "needs_attention" if context["conflicts"] or context["expired"] else "healthy",
    }


def local_observe(records: list[dict[str, Any]]) -> dict[str, Any]:
    return _local_observe(records)


TOOL_SPECS = [
    {"name": "list_conflicts", "description": "列出同主题不同事实的冲突记忆", "args": {}},
    {"name": "fact_detail", "description": "读取一条记忆的事实、来源、有效期与状态", "args": {"id": "string"}},
    {"name": "source_policy", "description": "读取来源、有效期和冲突处理规则", "args": {}},
    {"name": "finish", "description": "结束观察并给出结论", "args": {}},
]


def run_tool(records: list[dict[str, Any]], tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    context = memory_context(records)
    if tool == "list_conflicts":
        return {"tool": tool, "count": context["conflicts"], "conflicts": context["conflict_items"]}
    if tool == "fact_detail":
        fact_id = str(args.get("id", "")).strip()
        if not fact_id:
            raise ValueError("fact_detail 需要记忆 ID")
        record = next((item for item in _records(records) if item.get("id") == fact_id), None)
        if not record:
            raise ValueError(f"记忆不存在：{fact_id}")
        return {"tool": tool, "record": {"id": record["id"], "payload": record["payload"], "result": record["result"]}}
    if tool == "source_policy":
        return {
            "tool": tool,
            "rules": [
                "每条事实必须有来源",
                "同一主题只能有一条生效事实",
                "有效期过后不得继续当作当前事实",
                "冲突必须由人确认保留哪一条",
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
