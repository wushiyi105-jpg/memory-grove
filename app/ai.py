from __future__ import annotations

import json
from typing import Any

from . import domain, model
from .ports import ModelGatewayPort


class AIError(RuntimeError):
    pass


SYSTEM_PROMPT = (
    "你是 Memory Grove 的长期记忆助手。你只处理给定的记忆事实、来源、有效期、"
    "冲突与修订关系。不得编造记忆 ID、来源或事实；结论必须能回指到记忆 ID。"
    "任何需要联网的调用都必须由用户在预览后逐次确认。"
    "只输出一个 JSON 对象，不要 Markdown 代码围栏。"
)

SCHEMAS = {
    "judge": '{"verdict":"usable|needs_tuning|blocked","risk":"low|medium|high","confidence":0.0,'
    '"findings":[{"qid":"记忆ID","finding":"..."}],"missing":[],"next_action":"..."}',
    "explain": '{"title":"...","body":"...","citations":["记忆ID"],"uncertainties":["..."]}',
    "generate": '{"title":"...","body":"...","suggestions":[{"qid":"记忆ID","suggestion":"..."}],"editable":true}',
    "observe": '{"action":"list_conflicts|fact_detail|source_policy|finish","args":{},"reason":"..."}',
}


def _context(item: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    result = item["result"]
    context = domain.memory_context(records)
    return {
        "memory_id": item["id"],
        "subject": result.get("subject"),
        "fact": result.get("fact"),
        "source": result.get("source"),
        "valid_until": result.get("valid_until"),
        "status": result.get("status"),
        "conflict_ids": result.get("conflict_ids", []),
        "conflict_with": result.get("conflict_with"),
        "checks": result.get("checks", []),
        "memory": context,
    }


def _messages(
    capability: str,
    item: dict[str, Any],
    payload: dict[str, Any],
    records: list[dict[str, Any]],
    history: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    context = _context(item, records)
    if capability == "observe":
        prompt = {
            "task": "选择下一步记忆检查动作",
            "context": context,
            "history": history or [],
            "tools": domain.TOOL_SPECS,
            "rules": [
                "只能选择已登记工具",
                "先列冲突，再按需读取一条事实详情与来源规则；没有冲突可直接结束",
                "每次只选一个动作",
            ],
        }
    else:
        prompt = {"task": capability, "context": context, "user_input": payload or {}}
    return [
        {"role": "system", "content": SYSTEM_PROMPT + "\n输出 schema：" + SCHEMAS[capability]},
        {"role": "user", "content": json.dumps(prompt, ensure_ascii=False, sort_keys=True)},
    ]


def _request(messages: list[dict[str, str]], ctx: dict[str, Any]) -> dict[str, Any]:
    return {
        "endpoint": model.endpoint(ctx["settings"]["base_url"]),
        "model": ctx["settings"]["model_name"],
        "messages": messages,
        "max_tokens": int(ctx["settings"]["max_output_tokens"]),
        "timeout": int(ctx["settings"]["timeout_seconds"]),
    }


def _preview(capability: str, item: dict[str, Any], ctx: dict[str, Any], messages: list[dict[str, str]]) -> str:
    return (
        f"能力：{capability}\n"
        f"对象：{item['result'].get('subject', '')} / {item['id']}\n"
        f"目的地：{model.endpoint(ctx['settings']['base_url'])} · {ctx['settings']['model_name']}\n"
        f"消息：{len(messages)} 条 · 输出上限 {ctx['settings']['max_output_tokens']} tokens\n"
        "确认前不会发起网络请求。确认页会展示本次请求摘要与记录版本。"
    )


def _json_block(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise AIError("模型响应中没有 JSON 对象")
    try:
        value = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AIError("模型响应 JSON 无法解析") from exc
    if not isinstance(value, dict):
        raise AIError("模型响应必须是 JSON 对象")
    return value


def parse_output(capability: str, text: str) -> dict[str, Any]:
    value = _json_block(text)
    if capability == "judge":
        verdict = str(value.get("verdict", ""))
        risk = str(value.get("risk", ""))
        if verdict not in {"usable", "needs_tuning", "blocked"}:
            raise AIError("judge.verdict 不在允许值内")
        if risk not in {"low", "medium", "high"}:
            raise AIError("judge.risk 不在允许值内")
        findings = value.get("findings")
        if not isinstance(findings, list):
            raise AIError("judge.findings 必须是数组")
        clean_findings = []
        for item in findings[:20]:
            if not isinstance(item, dict):
                raise AIError("judge.findings 项必须是对象")
            clean_findings.append({"qid": str(item.get("qid", ""))[:40], "finding": str(item.get("finding", ""))[:500]})
        return {
            "verdict": verdict,
            "risk": risk,
            "confidence": max(0.0, min(1.0, float(value.get("confidence") or 0))),
            "findings": clean_findings,
            "missing": [str(item)[:80] for item in (value.get("missing") or [])][:50],
            "next_action": str(value.get("next_action", ""))[:800],
        }
    if capability == "explain":
        title = str(value.get("title", ""))[:200]
        body = str(value.get("body", ""))[:4000]
        if not title.strip() or not body.strip():
            raise AIError("explain 输出缺少标题或正文")
        return {
            "title": title,
            "body": body,
            "citations": [str(item)[:40] for item in (value.get("citations") or [])][:20],
            "uncertainties": [str(item)[:500] for item in (value.get("uncertainties") or [])][:10],
        }
    if capability == "generate":
        suggestions = value.get("suggestions")
        if not isinstance(suggestions, list) or not suggestions:
            raise AIError("generate.suggestions 不能为空")
        clean = [
            {"qid": str(item.get("qid", ""))[:40], "suggestion": str(item.get("suggestion", ""))[:500]}
            for item in suggestions[:50]
            if isinstance(item, dict)
        ]
        if not clean or not str(value.get("title", "")).strip() or not str(value.get("body", "")).strip():
            raise AIError("generate 输出缺少标题、正文或实质建议")
        return {
            "title": str(value.get("title", ""))[:200],
            "body": str(value.get("body", ""))[:8000],
            "suggestions": clean,
            "editable": True,
        }
    if capability == "observe":
        action = str(value.get("action", ""))
        if action not in {tool["name"] for tool in domain.TOOL_SPECS}:
            raise AIError(f"observe.action 未登记工具：{action}")
        args = value.get("args") or {}
        if not isinstance(args, dict):
            raise AIError("observe.args 必须是对象")
        return {"action": action, "args": args, "reason": str(value.get("reason", ""))[:800]}
    raise AIError("未知模型能力")


def preview(
    store: Any,
    item: dict[str, Any],
    capability: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if capability not in {cap["key"] for cap in domain.CAPABILITIES}:
        raise ValueError("未知模型能力")
    if not item or item.get("kind") != domain.KIND:
        raise ValueError("记忆不存在")
    payload = payload or {}
    records = store.context_records()
    ctx = store.config_context()
    if ctx["settings"]["mode"] == "local":
        raise AIError("模型未配置：请先在模型设置中填写 BYOK 端点、模型名和 Key")
    messages = _messages(capability, item, payload, records)
    request = _request(messages, ctx)
    pending = store.create_pending(
        record_id=item["id"],
        capability=capability,
        payload=payload,
        messages=messages,
        preview=_preview(capability, item, ctx, messages),
        request=request,
        request_digest=domain.digest(domain.snapshot(item["result"])),
        config_digest=ctx["config_digest"],
        send_digest=domain.digest(messages),
        request_snapshot=domain.snapshot(item["result"]),
        config_snapshot=ctx["config_snapshot"],
        record_version=int(item["version"]),
        context_digest=domain.context_digest(records),
    )
    return {"kind": "pending", "pending": pending}


def confirm(
    store: Any,
    pending_id: str,
    item: dict[str, Any],
    gateway: ModelGatewayPort | None = None,
) -> dict[str, Any]:
    pending = store.get_pending(pending_id, item["id"])
    if not pending:
        raise ValueError("待确认请求不存在")
    if pending["status"] == "completed":
        return store.recover_confirmation(pending_id, item["id"])
    if pending["status"] != "pending":
        raise ValueError("待确认请求已处理，请刷新")
    claimed = store.claim_pending(
        pending_id,
        item["id"],
        request_digest=pending["request_digest"],
        config_digest=pending["config_digest"],
        send_digest=domain.digest(pending["messages"]),
        record_version=pending["record_version"],
    )
    try:
        request = claimed["request_json"]
        if gateway is None:
            result = model.complete(
                base_url=claimed["settings"]["base_url"],
                api_key=claimed["api_key"],
                model=request["model"],
                messages=request["messages"],
                max_tokens=int(request["max_tokens"]),
                timeout=float(request["timeout"]),
            )
        else:
            result = gateway.complete(
                base_url=claimed["settings"]["base_url"],
                api_key=claimed["api_key"],
                model=request["model"],
                messages=request["messages"],
                max_tokens=int(request["max_tokens"]),
                timeout=float(request["timeout"]),
            )
        output = parse_output(claimed["capability"], result.content)
        input_data = {
            "payload": claimed["payload"],
            "request": request,
            "step": int(claimed["step"]),
            "tool_history": claimed["tool_history"],
            "record_version": int(claimed["record_version"]),
            "context_digest": claimed["context_digest"],
            "config_digest": claimed["config_digest"],
        }
        if claimed["capability"] != "observe":
            run = store.finish_pending(
                claimed,
                output,
                model=request["model"],
                latency_ms=result.latency_ms,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                input_data=input_data,
            )
            return {"kind": "run", "run": run}
        store.assert_claim_current(claimed)
        records = store.context_records()
        tool = output["action"]
        tool_result = domain.run_tool(records, tool, output.get("args") or {}, subject=str(item["result"].get("subject", "")))
        history = claimed["tool_history"] + [
            {"tool": tool, "args": output.get("args") or {}, "result": tool_result, "reason": output.get("reason", "")}
        ]
        if tool == "finish":
            final_output = {
                "title": "观察结论",
                "summary": tool_result["summary"],
                "status": tool_result["status"],
                "steps": history,
            }
            run = store.finish_pending(
                claimed,
                final_output,
                model=request["model"],
                latency_ms=result.latency_ms,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                input_data=input_data,
            )
            return {"kind": "run", "run": run}
        if len(history) >= 4:
            raise AIError("观察步骤已达 4 步上限，请重新生成")
        ctx = {
            "settings": claimed["settings"],
            "config_snapshot": claimed["config_snapshot"],
            "config_digest": claimed["config_digest"],
        }
        next_messages = _messages("observe", item, claimed["payload"], records, history)
        next_pending = store.finish_pending_and_create_next(
            claimed,
            next_messages=next_messages,
            next_preview=_preview("observe", item, ctx, next_messages),
            next_request=_request(next_messages, ctx),
            next_send_digest=domain.digest(next_messages),
            next_step=int(claimed["step"]) + 1,
            next_tool_history=history,
        )
        return {"kind": "pending", "pending": next_pending, "step": int(claimed["step"]) + 1, "tool": tool}
    except Exception as exc:
        try:
            store.fail_pending(pending_id, str(exc), claimed["claim_token"])
        except Exception:
            pass
        if isinstance(exc, (AIError, ValueError)):
            raise
        raise AIError(str(exc)) from exc
