TITLE = "Memory Grove"
TAGLINE = "给长期记忆加来源、有效期和冲突修订，避免旧事实悄悄覆盖新事实。"
KIND = "memory_fact"
FIELDS = [
    {"name": "subject", "label": "记忆主题", "type": "text", "required": True, "placeholder": "客户A的偏好"},
    {"name": "fact", "label": "事实", "type": "text", "required": True, "placeholder": "偏好邮件沟通"},
    {"name": "source", "label": "来源", "type": "text", "required": True, "placeholder": "2026-12-05 客户会议纪要"},
    {"name": "valid_until", "label": "有效期（可空）", "type": "text", "placeholder": "2027-12-31"},
    {"name": "supersedes_id", "label": "替代哪条记忆 ID（可空）", "type": "text"},
]
ACTIONS = [{"value": "resolve", "label": "处理冲突"}]


def create(p, existing=None):
    subject = str(p.get("subject", "")).strip()
    fact = str(p.get("fact", "")).strip()
    source = str(p.get("source", "")).strip()
    if not subject or not fact or not source:
        raise ValueError("主题、事实、来源都不能为空")
    active = [
        r for r in (existing or [])
        if r.get("payload", {}).get("subject") == subject and r.get("result", {}).get("status") == "active"
    ]
    conflict = next((r for r in active if r.get("payload", {}).get("fact") != fact), None)
    supersedes = str(p.get("supersedes_id", "")).strip()
    status = "conflict" if conflict and not supersedes else "active"
    return {
        "subject": subject,
        "fact": fact,
        "source": source,
        "valid_until": p.get("valid_until", ""),
        "supersedes_id": supersedes or (conflict["id"] if conflict else ""),
        "conflict_with": conflict["id"] if conflict and not supersedes else "",
        "status": status,
        "summary": f"{subject}: {fact} / {status}",
    }


def act(record, action, form):
    if action != "resolve":
        raise ValueError("未知操作")
    choice = str(form.get("note", "")).strip() or "keep_new"
    result = dict(record["result"])
    if choice == "keep_old":
        result["status"] = "superseded"
        result["active_fact"] = "旧事实保留"
    else:
        result["status"] = "active"
        result["active_fact"] = result["fact"]
    result["summary"] = f"{result['subject']}: 冲突已处理 / {result['status']}"
    return result


def demo():
    old = {"id": "old1", "payload": {"subject": "客户A的偏好", "fact": "偏好电话沟通"}, "result": {"status": "active"}}
    created = create({"subject": "客户A的偏好", "fact": "偏好邮件沟通", "source": "2026-12-05 会议纪要"}, existing=[old])
    return {"created": created, "action": act({"id": "new1", "result": created}, "resolve", {"note": "keep_new"})}
