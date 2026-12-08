from __future__ import annotations

import html
import json
from typing import Any

from . import domain

NAV = [
    ("/app", "工作台"),
    ("/app/memories", "记忆"),
    ("/app/memories/new", "新建"),
    ("/app/ai", "AI 记录"),
    ("/app/settings/ai", "模型设置"),
    ("/help", "帮助"),
]

STATUS_CLASS = {
    "active": "ok",
    "conflict": "warn",
    "expired": "muted",
    "superseded": "muted",
}


def e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _json(value: Any) -> str:
    return e(json.dumps(value, ensure_ascii=False, indent=2))


def _nav(active: str = "") -> str:
    links = "".join(
        f'<a class="nav-link{" active" if active == href else ""}" href="{href}">{e(label)}</a>'
        for href, label in NAV
    )
    return f'<nav class="nav" aria-label="主导航">{links}</nav>'


def layout(title: str, body: str, active: str = "", message: str = "", error: str = "") -> str:
    notice = f'<div class="notice" role="status">{e(message)}</div>' if message else ""
    alert = f'<div class="alert" role="alert">{e(error)}</div>' if error else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} · {e(domain.TITLE)}</title>
<style>
:root {{
  --paper: #f5f1e6; --paper-2: #fffdf7; --ink: #24302a; --muted: #6b766d;
  --line: #d8d2c0; --leaf: #2e6b4f; --leaf-2: #dce9dc; --clay: #a55336;
  --amber: #c58a2b; --shadow: 0 16px 40px rgba(42, 54, 44, .09);
}}
* {{ box-sizing: border-box; }}
html {{ background: var(--paper); }}
body {{
  margin: 0; color: var(--ink); background:
    radial-gradient(1100px 500px at 85% -10%, #e4ecdf 0, transparent 60%),
    linear-gradient(180deg, #f7f3e8, #f1ecdf 70%);
  font: 15px/1.65 "Iowan Old Style", "Palatino Linotype", "Songti SC", serif;
}}
a {{ color: var(--leaf); text-decoration-thickness: 1px; text-underline-offset: 3px; }}
.shell {{ max-width: 1160px; margin: 0 auto; padding: 0 26px 56px; }}
.header {{
  display: flex; align-items: center; justify-content: space-between; gap: 18px;
  padding: 22px 0 18px; border-bottom: 1px solid var(--line); flex-wrap: wrap;
}}
.brand {{ display: flex; gap: 12px; align-items: center; color: var(--ink); text-decoration: none; }}
.mark {{
  width: 38px; height: 38px; border-radius: 50% 50% 44% 56%; display: grid; place-items: center;
  background: var(--leaf); color: #f6f1e4; font-size: 19px; box-shadow: inset 0 0 0 4px #4c8969;
}}
.brand strong {{ font-size: 19px; letter-spacing: .02em; display: block; }}
.brand small {{ color: var(--muted); font: 11px/1.2 ui-monospace, monospace; letter-spacing: .16em; }}
.nav {{ display: flex; gap: 6px; flex-wrap: wrap; }}
.nav-link {{
  color: var(--muted); padding: 7px 10px; border-radius: 999px; text-decoration: none;
  font: 13px/1.4 ui-sans-serif, system-ui, sans-serif;
}}
.nav-link:hover, .nav-link.active {{ color: var(--leaf); background: var(--leaf-2); }}
.notice, .alert {{
  margin: 16px 0; padding: 10px 14px; border-radius: 12px;
  font: 13px/1.5 ui-sans-serif, system-ui, sans-serif;
}}
.notice {{ background: #e2efe3; border: 1px solid #b9d5bd; }}
.alert {{ background: #f7e0d7; border: 1px solid #dfb19c; color: #6d2b1b; }}
.hero {{ padding: 56px 0 28px; display: grid; grid-template-columns: 1.25fr .75fr; gap: 28px; align-items: end; }}
.eyebrow {{ font: 11px/1.4 ui-monospace, monospace; letter-spacing: .18em; color: var(--clay); text-transform: uppercase; }}
h1 {{ font-size: clamp(38px, 6vw, 68px); line-height: .98; margin: 12px 0 18px; font-weight: 500; letter-spacing: -.03em; }}
h2 {{ font-size: clamp(24px, 3vw, 34px); line-height: 1.15; margin: 30px 0 12px; font-weight: 500; }}
h3 {{ font-size: 18px; margin: 0 0 8px; font-weight: 600; }}
.lede {{ font-size: 18px; color: #435148; max-width: 680px; margin: 0 0 22px; }}
.actions {{ display: flex; gap: 10px; flex-wrap: wrap; }}
.btn {{
  display: inline-flex; align-items: center; justify-content: center; gap: 7px;
  background: var(--leaf); color: #fdf9ef; border: 1px solid var(--leaf);
  padding: 10px 16px; border-radius: 10px; font: 13px/1.2 ui-sans-serif, system-ui, sans-serif;
  text-decoration: none; cursor: pointer;
}}
.btn:hover {{ background: #23543d; }}
.btn.secondary {{ background: transparent; color: var(--leaf); }}
.btn.danger {{ background: transparent; color: var(--clay); border-color: #d3a38f; }}
.btn.small {{ padding: 6px 10px; font-size: 12px; }}
.panel {{
  background: rgba(255, 253, 247, .8); border: 1px solid var(--line); border-radius: 18px;
  padding: 22px; box-shadow: var(--shadow); min-width: 0; overflow-wrap: anywhere;
}}
.hero-card {{ background: #24352c; color: #e9efe3; border-color: #24352c; }}
.hero-card .muted {{ color: #b9c8ba; }}
.muted {{ color: var(--muted); }}
.mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }}
.grid {{ display: grid; gap: 16px; }}
.grid > * {{ min-width: 0; }}
.grid.two {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.grid.three {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
.stats {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 26px 0 8px; }}
.stat {{ background: var(--paper-2); border: 1px solid var(--line); border-radius: 14px; padding: 16px; }}
.stat .n {{ font-size: 34px; line-height: 1; display: block; margin-bottom: 7px; }}
.stat .l {{ font: 12px/1.3 ui-sans-serif, system-ui, sans-serif; color: var(--muted); }}
.section-head {{ display: flex; align-items: baseline; justify-content: space-between; gap: 14px; margin: 34px 0 10px; border-bottom: 1px solid var(--line); padding-bottom: 8px; }}
.section-head h2, .section-head h3 {{ margin: 0; }}
.toolbar {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin: 16px 0; }}
.toolbar input, .toolbar select {{ max-width: 280px; }}
.card {{ background: var(--paper-2); border: 1px solid var(--line); border-radius: 16px; padding: 18px; }}
.card + .card {{ margin-top: 12px; }}
.badge {{
  display: inline-flex; align-items: center; border-radius: 999px; padding: 3px 9px;
  font: 11px/1.4 ui-sans-serif, system-ui, sans-serif; background: #ece8dc; color: #5a645b;
}}
.badge.ok {{ background: var(--leaf-2); color: #28543e; }}
.badge.warn {{ background: #f4e3bd; color: #765013; }}
.badge.muted {{ background: #e8e3d6; color: #6e746b; }}
.fact {{ font-size: 18px; margin: 8px 0; }}
.meta {{ color: var(--muted); font-size: 13px; }}
.checks {{ list-style: none; padding: 0; margin: 10px 0 0; }}
.checks li {{ padding: 7px 0; border-bottom: 1px dashed var(--line); font-size: 13px; }}
.checks li:last-child {{ border-bottom: 0; }}
.check-ok::before {{ content: "✓"; color: var(--leaf); margin-right: 7px; }}
.check-no::before {{ content: "!"; color: var(--clay); margin-right: 7px; font-weight: 700; }}
label {{ display: block; font: 12px/1.5 ui-sans-serif, system-ui, sans-serif; color: #455147; margin-bottom: 14px; }}
input, select, textarea {{
  width: 100%; margin-top: 5px; padding: 10px 11px; border: 1px solid #cfc8b6; border-radius: 9px;
  background: #fffdf8; color: var(--ink); font: inherit;
}}
input:focus, select:focus, textarea:focus, .btn:focus-visible, a:focus-visible {{
  outline: 3px solid #9cc8aa; outline-offset: 2px;
}}
textarea {{ min-height: 100px; resize: vertical; }}
.form-card {{ max-width: 720px; }}
.form-row {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
details {{ border: 1px solid var(--line); border-radius: 12px; padding: 12px 14px; background: #fffdf7; margin: 10px 0; }}
summary {{ cursor: pointer; font: 13px/1.5 ui-sans-serif, system-ui, sans-serif; }}
pre {{
  overflow: auto; background: #26312a; color: #e9efe3; border-radius: 12px; padding: 14px;
  font: 12px/1.55 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  max-width: 100%;
}}
.timeline {{ list-style: none; padding: 0; margin: 0; }}
.timeline li {{ border-left: 2px solid #b9cbb9; margin-left: 6px; padding: 0 0 16px 18px; position: relative; }}
.timeline li::before {{ content: ""; width: 8px; height: 8px; background: var(--leaf); border-radius: 50%; position: absolute; left: -5px; top: 7px; }}
.footer {{ border-top: 1px solid var(--line); margin-top: 42px; padding-top: 16px; color: var(--muted); font: 12px/1.6 ui-sans-serif, system-ui, sans-serif; }}
.empty {{ padding: 44px 24px; text-align: center; border: 1px dashed #c9c0ac; border-radius: 18px; background: rgba(255,253,247,.55); }}
@media (max-width: 900px) {{
  .hero {{ grid-template-columns: 1fr; }} .grid.two, .grid.three {{ grid-template-columns: 1fr; }}
}}
@media (max-width: 620px) {{
  .shell {{ padding: 0 16px 36px; }} .header {{ padding-top: 14px; }}
  .stats {{ grid-template-columns: 1fr 1fr; }} .form-row {{ grid-template-columns: 1fr; }}
  h1 {{ font-size: 40px; }} .hero {{ padding-top: 30px; }}
}}
</style>
</head>
<body>
<div class="shell">
<header class="header">
  <a class="brand" href="/app"><span class="mark" aria-hidden="true">✿</span><span><strong>Memory Grove</strong><small>MEMORY WITH SOURCES</small></span></a>
  {_nav(active)}
</header>
{notice}{alert}
{body}
<footer class="footer">
  Memory Grove {e(domain.VERSION)} · 本地优先 · 记忆带来源、有效期与替代关系 ·
  <a href="/api/health">健康检查</a>
</footer>
</div>
</body></html>"""


def landing() -> str:
    body = f"""
<section class="hero">
  <div>
    <div class="eyebrow">长期记忆 · 可解释修订</div>
    <h1>别让旧事实<br>悄悄变成现在的答案。</h1>
    <p class="lede">{e(domain.TAGLINE)} 每条事实都带来源、有效期和替代链；冲突先被人确认，再进入下一轮记忆。</p>
    <div class="actions">
      <a class="btn" href="/app">进入工作台</a>
      <a class="btn secondary" href="/app/memories/new">写入第一条记忆</a>
      <a class="btn secondary" href="/help">看使用边界</a>
    </div>
  </div>
  <div class="panel hero-card">
    <div class="eyebrow">一条记忆的生命周期</div>
    <p class="mono">active → conflict → superseded / expired</p>
    <p>冲突不是错误，是待确认的修订点。保留来源和有效期，才能解释为什么现在相信这一条。</p>
    <p class="muted mono">BYOK 可选 · 每次外发逐次确认 · Key 服务端加密</p>
  </div>
</section>
<section class="grid three">
  <div class="card"><h3>来源可回指</h3><p class="muted">没有来源的事实不进入生效状态，冲突项能回到具体记忆 ID。</p></div>
  <div class="card"><h3>冲突可修订</h3><p class="muted">同主题出现不同事实时标为冲突，由人选择保留新事实、保留旧事实或撤回。</p></div>
  <div class="card"><h3>外发可确认</h3><p class="muted">四项 AI 能力由 BYOK 模型完成；请求先预览，再逐次确认，输出须显式采纳才进入正式复核。</p></div>
</section>
"""
    return layout("把记忆种成有来源的花园", body, "/app")


def _memory_card(item: dict[str, Any]) -> str:
    result = item.get("result", {})
    status = str(result.get("status", ""))
    return f"""
<article class="card">
  <div class="meta"><span class="badge {STATUS_CLASS.get(status, '')}">{e(domain.STATUS_LABEL.get(status, status))}</span>
  <span class="mono">{e(item['id'])}</span> · {e(result.get('subject', ''))}</div>
  <div class="fact">{e(result.get('fact', ''))}</div>
  <p class="meta">来源：{e(result.get('source', ''))} · 有效期：{e(result.get('valid_until') or '长期')}</p>
  <a href="/app/memories/{e(item['id'])}">查看详情与修订 →</a>
</article>"""


def workbench(items: list[dict[str, Any]], stats: dict[str, int], run_counts: dict[str, int], message: str = "", error: str = "") -> str:
    recent = "".join(_memory_card(item) for item in items[:4]) or empty("还没有记忆", "先写一条带来源的事实，再开始检查冲突。", '<a class="btn" href="/app/memories/new">新建记忆</a>')
    body = f"""
<section class="hero" style="padding-bottom:8px">
  <div>
    <div class="eyebrow">工作台 / 今日状态</div>
    <h1>记忆不是库存，<br>是一份可修订的账。</h1>
    <p class="lede">先看冲突和过期，再写入下一条事实。四项能力都从当前记忆集出发，不用猜。</p>
    <div class="actions"><a class="btn" href="/app/memories/new">新建记忆</a><a class="btn secondary" href="/app/memories?status=conflict">只看冲突</a></div>
  </div>
  <div class="panel">
    <div class="eyebrow">AI 调用</div>
    <p><strong>{run_counts.get('total', 0)}</strong> 次运行 · local {run_counts.get('local', 0)} · BYOK {run_counts.get('byok', 0)}</p>
    <p class="muted">核心判断由已配置的 BYOK 模型完成；请求在确认页逐次放行，采纳后才进入正式复核与冲突门禁。</p>
    <a href="/app/ai">查看 AI 记录 →</a>
  </div>
</section>
<section class="stats" aria-label="记忆统计">
  <div class="stat"><span class="n">{stats.get('active', 0)}</span><span class="l">生效</span></div>
  <div class="stat"><span class="n">{stats.get('conflicts', 0)}</span><span class="l">冲突</span></div>
  <div class="stat"><span class="n">{stats.get('expired', 0)}</span><span class="l">过期</span></div>
  <div class="stat"><span class="n">{stats.get('superseded', 0)}</span><span class="l">已替代</span></div>
</section>
<div class="section-head"><h2>最近的记忆</h2><a href="/app/memories">全部记忆 →</a></div>
{recent}
<div class="section-head"><h2>从这里开始</h2></div>
<div class="grid three">
  <div class="card"><h3>写入带来源的事实</h3><p class="muted">主题、事实、来源三项必填；有效期留空表示长期。</p><a href="/app/memories/new">新建 →</a></div>
  <div class="card"><h3>处理一条冲突</h3><p class="muted">先由模型判断并生成方案，采纳正式复核后，再由人选择保留新事实、保留旧事实或撤回。</p><a href="/app/memories?status=conflict">筛选冲突 →</a></div>
  <div class="card"><h3>用四项能力检查</h3><p class="muted">判断、解释、生成、观察都从同一份记忆上下文出发；BYOK 输出逐次确认，采纳后进入正式记录。</p><a href="/app/ai">AI 记录 →</a></div>
</div>
"""
    return layout("工作台", body, "/app", message, error)


def memories_page(items: list[dict[str, Any]], status: str = "", q: str = "", message: str = "", error: str = "") -> str:
    options = "".join(
        f'<option value="{key}"{" selected" if status == key else ""}>{e(label)}</option>'
        for key, label in [("", "全部状态"), ("active", "生效"), ("conflict", "有冲突"), ("expired", "已过期"), ("superseded", "已替代")]
    )
    cards = "".join(_memory_card(item) for item in items) or empty("没有符合条件的记忆", "换一个筛选条件，或新建一条带来源的事实。")
    body = f"""
<div class="section-head"><h1 style="font-size:42px;margin:0">记忆</h1><a class="btn" href="/app/memories/new">新建记忆</a></div>
<form class="toolbar" method="get" action="/app/memories">
  <label style="margin:0;flex:1">搜索主题或摘要<input name="q" value="{e(q)}" placeholder="例如：客户A"></label>
  <label style="margin:0">状态<select name="status">{options}</select></label>
  <button class="btn secondary" type="submit">筛选</button>
</form>
<p class="meta">共 {len(items)} 条</p>
{cards}
"""
    return layout("记忆列表", body, "/app/memories", message, error)


def new_page(form: dict[str, Any] | None = None, error: str = "") -> str:
    form = form or {}
    rows = []
    for field in domain.FIELDS:
        name = field["name"]
        rows.append(
            f'<label>{e(field["label"])}'
            f'<input name="{e(name)}" value="{e(form.get(name, ""))}" '
            f'placeholder="{e(field.get("placeholder", ""))}" maxlength="{field.get("maxlength", 300)}"'
            f'{" required" if field.get("required") else ""}></label>'
        )
    body = f"""
<div class="section-head"><h1 style="font-size:42px;margin:0">新建记忆</h1><a href="/app/memories">返回列表</a></div>
<div class="panel form-card">
  <p class="muted">同一主题已有不同事实且未指定替代关系时，会自动进入“有冲突”，等待人确认。要修订旧事实，填写它的 ID。</p>
  <form method="post" action="/app/memories/create">
    {''.join(rows)}
    <div class="actions"><button class="btn" type="submit">写入记忆</button><a class="btn secondary" href="/app">取消</a></div>
  </form>
</div>
"""
    return layout("新建记忆", body, "/app/memories/new", error=error)


def _checks(item: dict[str, Any]) -> str:
    rows = []
    for check in item.get("result", {}).get("checks", []):
        css = "check-ok" if check.get("ok") else "check-no"
        rows.append(f'<li class="{css}"><strong>{e(check.get("label", ""))}</strong> · {e(check.get("detail", ""))}</li>')
    return f'<ul class="checks">{"".join(rows)}</ul>' if rows else '<p class="muted">没有检查项。</p>'


def _format_output(output: dict[str, Any]) -> str:
    if not output:
        return '<p class="muted">没有输出。</p>'
    parts = []
    for key in ("verdict", "risk", "confidence", "summary", "status", "branch", "title", "next_action"):
        if key in output:
            parts.append(f'<p><span class="badge">{e(key)}</span> {e(output[key])}</p>')
    if output.get("body"):
        parts.append(f'<p>{e(output["body"])}</p>')
    if output.get("findings"):
        parts.append('<ul class="checks">' + "".join(
            f'<li class="check-no"><span class="mono">{e(item.get("qid", ""))}</span> {e(item.get("finding", ""))}</li>'
            for item in output["findings"]
        ) + "</ul>")
    if output.get("suggestions"):
        parts.append('<ul class="checks">' + "".join(
            f'<li><span class="mono">{e(item.get("qid", ""))}</span> {e(item.get("suggestion", ""))}</li>'
            for item in output["suggestions"]
        ) + "</ul>")
    if output.get("steps"):
        parts.append('<ol class="timeline">' + "".join(
            f'<li><strong>{e(step.get("tool", ""))}</strong> <span class="mono">{_json(step.get("args", {}))}</span><br>'
            f'<span class="muted">{e(step.get("reason", ""))}</span><details><summary>工具返回</summary><pre>{_json(step.get("result", {}))}</pre></details></li>'
            for step in output["steps"]
        ) + "</ol>")
    parts.append(f'<details><summary>原始输出</summary><pre>{_json(output)}</pre></details>')
    return "".join(parts)


def _run_adopted(result: dict[str, Any], run: dict[str, Any]) -> bool:
    review = result.get("model_review") if isinstance(result.get("model_review"), dict) else {}
    entries = review.get("entries") if isinstance(review.get("entries"), dict) else {}
    entry = entries.get(run.get("capability")) if isinstance(entries.get(run.get("capability")), dict) else {}
    return entry.get("run_id") == run.get("id")


def _review_pack(item: dict[str, Any], ready: bool, reason: str) -> str:
    pack = item.get("result", {}).get("model_review") if isinstance(item.get("result", {}).get("model_review"), dict) else {}
    entries = pack.get("entries") if isinstance(pack.get("entries"), dict) else {}
    if not entries:
        return '<div class="notice">尚无正式模型复核。判断与生成必须由 BYOK 模型运行、逐次确认并采纳后，才能提交冲突处理。</div>'
    state = "当前有效" if ready else f"当前不可用：{reason}"
    cards = []
    for capability in domain.MODEL_REVIEW_CAPABILITIES:
        entry = entries.get(capability)
        if not isinstance(entry, dict):
            continue
        cards.append(
            f'<div class="panel"><h3>{e(capability)}</h3>'
            f'<p class="meta">模型 {e(entry.get("model", ""))} · run <span class="mono">{e(entry.get("run_id", ""))}</span> · {e(entry.get("created_at", ""))}</p>'
            f'{_format_output(entry.get("output", {}))}</div>'
        )
    return (
        f'<div class="notice">正式模型复核：{e(state)} · 绑定版本 {e(pack.get("bound_version", ""))}</div>'
        + (f'<div class="grid two">{"".join(cards)}</div>' if cards else "")
    )


def detail_page(
    item: dict[str, Any],
    runs: list[dict[str, Any]],
    pending: dict[str, Any] | None,
    message: str = "",
    error: str = "",
    review_ready: bool = False,
    review_reason: str = "",
) -> str:
    result = item.get("result", {})
    status = str(result.get("status", ""))
    conflict_ids = [str(value) for value in (result.get("conflict_ids") or []) if str(value)]
    if not conflict_ids and result.get("conflict_with"):
        conflict_ids = [str(result.get("conflict_with"))]
    run_rows = "".join(
        f'<li><a href="/app/ai/runs/{e(run["id"])}">{e(run["capability"])}</a> · {e(run["provider"])} · {e(run["created_at"])} · {e("已采纳" if _run_adopted(result, run) else "未采纳")}</li>'
        for run in runs[:8]
    ) or "<li class='muted'>还没有 AI 运行。</li>"
    resolve = ""
    if status == "conflict":
        targets = "".join(
            f'<option value="{e(fid)}">替代 {e(fid)}</option>'
            for fid in conflict_ids
        )
        if review_ready:
            resolve = f"""
<div class="panel" style="margin-top:16px">
  <h3>处理这条冲突</h3>
  <p class="muted">待处理对象：{len(conflict_ids)} 条。保留新事实时会替代所选的一条；若还有其它不同事实，本条会继续保持冲突，直到逐条处理。提交时还会再次核对模型复核版本与记忆集摘要。</p>
  <form method="post" action="/app/memories/{e(item['id'])}/resolve">
    <label>要替代的旧事实<select name="target_id">{targets}</select></label>
    <label>处理方式<select name="choice">
      <option value="keep_new">保留新事实，替代所选旧事实</option>
      <option value="keep_old">保留旧事实，把这条标为已替代</option>
      <option value="retract">撤回这条新事实</option>
    </select></label>
    <button class="btn" type="submit">提交处理</button>
  </form>
</div>"""
        else:
            resolve = f"""
<div class="panel" style="margin-top:16px">
  <h3>处理这条冲突</h3>
  <p class="alert">正式模型复核尚未满足：{e(review_reason)}。先运行判断与生成，确认后逐项采纳，再回来提交处理。</p>
</div>"""
    pending_html = ""
    if pending:
        pending_html = f'<div class="notice">有一个待确认请求：<a href="/app/ai/pending/{e(pending["id"])}">去确认</a>（{e(pending["status"])}）</div>'
    conflict_link = ""
    if conflict_ids:
        conflict_link = " · 与 " + "、".join(
            f'<a href="/app/memories/{e(fid)}">{e(fid)}</a>' for fid in conflict_ids
        ) + " 冲突"
    review_html = _review_pack(item, review_ready, review_reason)
    body = f"""
<p class="meta"><a href="/app/memories">记忆</a> / <span class="mono">{e(item['id'])}</span></p>
<div class="section-head">
  <div><span class="badge {STATUS_CLASS.get(status, '')}">{e(domain.STATUS_LABEL.get(status, status))}</span>
  <h1 style="font-size:38px;margin:8px 0 0">{e(result.get('subject', ''))}</h1></div>
  <div class="actions"><a class="btn secondary" href="/app/memories/{e(item['id'])}/export">导出 JSON</a></div>
</div>
<div class="grid two">
  <div class="panel">
    <div class="fact">{e(result.get('fact', ''))}</div>
    <p class="meta">来源：{e(result.get('source', ''))}</p>
    <p class="meta">有效期：{e(result.get('valid_until') or '长期')}{conflict_link}</p>
    <p class="meta">版本 {e(item.get('version', 0))} · 创建 {e(item.get('created_at', ''))}</p>
    {_checks(item)}
  </div>
  <div class="panel">
    <h3>修订与备注</h3>
    <form method="post" action="/app/memories/{e(item['id'])}/memo">
      <label>备注<textarea name="memo" maxlength="500">{e(result.get('memo', ''))}</textarea></label>
      <button class="btn secondary" type="submit">保存备注</button>
    </form>
    <p class="meta">替代链：{e(result.get('supersedes_id') or '无')} → 本条 {('→ ' + e(result.get('superseded_by'))) if result.get('superseded_by') else ''}</p>
  </div>
</div>
{review_html}
{resolve}
{pending_html}
<div class="section-head"><h2>四项 AI 能力</h2></div>
<div class="grid two">
  <div class="card"><h3>判断</h3><p class="muted">当前记忆集是否可信，冲突和过期在哪里。</p><form method="post" action="/app/memories/{e(item['id'])}/ai/judge"><button class="btn secondary" type="submit">运行判断</button></form></div>
  <div class="card"><h3>解释</h3><p class="muted">为什么是现在这个状态，哪些来源支撑。</p><form method="post" action="/app/memories/{e(item['id'])}/ai/explain"><button class="btn secondary" type="submit">运行解释</button></form></div>
  <div class="card"><h3>生成</h3><p class="muted">生成可编辑的修订与清理方案。</p><form method="post" action="/app/memories/{e(item['id'])}/ai/generate"><button class="btn secondary" type="submit">生成方案</button></form></div>
  <div class="card"><h3>观察</h3><p class="muted">按工具结果逐步检查冲突、详情与来源规则。</p><form method="post" action="/app/memories/{e(item['id'])}/ai/observe"><button class="btn secondary" type="submit">开始观察</button></form></div>
</div>
<div class="section-head"><h2>AI 运行</h2><a href="/app/ai">全部记录 →</a></div>
<ul class="timeline">{run_rows}</ul>
"""
    return layout(result.get("subject", "记忆详情"), body, "/app/memories", message, error)


def ai_page(runs: list[dict[str, Any]], counts: dict[str, int]) -> str:
    rows = "".join(
        f'<article class="card"><div class="meta"><span class="badge">{e(run["capability"])}</span> <span class="mono">{e(run["id"])}</span> · {e(run["provider"])}</div>'
        f'<p><a href="/app/ai/runs/{e(run["id"])}">查看运行</a> · 记忆 <span class="mono">{e(run["record_id"])}</span> · {e(run["created_at"])}</p></article>'
        for run in runs
    ) or empty("还没有 AI 运行", "打开一条记忆，运行判断、解释、生成或观察。")
    body = f"""
<div class="section-head"><h1 style="font-size:42px;margin:0">AI 记录</h1><span class="muted">共 {counts.get('total', 0)} 次</span></div>
<div class="grid three">
  <div class="stat"><span class="n">{counts.get('local', 0)}</span><span class="l">旧本地运行</span></div>
  <div class="stat"><span class="n">{counts.get('byok', 0)}</span><span class="l">BYOK 确认后</span></div>
  <div class="stat"><span class="n">{counts.get('total', 0)}</span><span class="l">总运行</span></div>
</div>
{rows}
"""
    return layout("AI 记录", body, "/app/ai")


def run_detail(
    run: dict[str, Any],
    record: dict[str, Any] | None = None,
    adopted: bool = False,
    error: str = "",
) -> str:
    output = run.get("output", {})
    actions = ""
    if run.get("provider") == "local":
        actions = '<p class="alert">这是旧版本地规则运行，不能采纳为正式模型复核，也不参与冲突门禁。</p>'
    elif adopted:
        actions = '<p class="notice">该模型输出已采纳为正式复核；记录版本或记忆集一旦变化，需要重新运行并采纳。</p>'
    elif record:
        actions = f"""
<form method="post" action="/app/ai/runs/{e(run['id'])}/adopt">
  <input type="hidden" name="record_id" value="{e(record['id'])}">
  <input type="hidden" name="record_version" value="{e(record.get('version', 0))}">
  <button class="btn" type="submit">采纳为正式模型复核</button>
</form>
<p class="muted">采纳会再次核对该运行的记录版本、记忆集摘要、模型提供方与输出实质内容；任一项不符就拒绝。</p>"""
    else:
        actions = '<p class="alert">对应的记忆不存在，不能采纳。</p>'
    body = f"""
<p class="meta"><a href="/app/ai">AI 记录</a> / <span class="mono">{e(run['id'])}</span></p>
<div class="section-head"><div><span class="badge">{e(run['capability'])}</span><h1 style="font-size:36px;margin:8px 0 0">运行详情</h1></div><span class="muted">{e(run['provider'])} · {e(run['model'])}</span></div>
<div class="grid two">
  <div class="panel"><h3>对象与成本</h3><p class="meta">记忆 <a href="/app/memories/{e(run['record_id'])}">{e(run['record_id'])}</a></p><p class="meta">延迟 {e(run['latency_ms'])} ms · 输入 {e(run['input_tokens'])} / 输出 {e(run['output_tokens'])} tokens</p><p class="meta">{e(run['created_at'])}</p></div>
  <div class="panel"><h3>输出</h3>{_format_output(output)}</div>
</div>
<div class="panel"><h3>正式复核采纳</h3>{actions}</div>
<details><summary>请求输入与原始记录</summary><pre>{_json({'input': run.get('input', {}), 'output': output})}</pre></details>
"""
    return layout("AI 运行", body, "/app/ai", error=error)


def pending_page(pending: dict[str, Any], record: dict[str, Any], error: str = "") -> str:
    snapshot = pending.get("request_snapshot", {})
    request = pending.get("request_json", {})
    status = pending.get("status", "")
    if status == "pending":
        actions = f"""
<div class="actions">
  <form method="post" action="/app/ai/pending/{e(pending['id'])}/confirm"><input type="hidden" name="record_id" value="{e(record['id'])}"><button class="btn" type="submit">确认并发送</button></form>
  <form method="post" action="/app/ai/pending/{e(pending['id'])}/cancel"><input type="hidden" name="record_id" value="{e(record['id'])}"><button class="btn danger" type="submit">取消</button></form>
</div>"""
    else:
        actions = '<p class="alert">这个请求当前不能发送；如已处理，请刷新详情查看恢复链接。</p>'
    body = f"""
<p class="meta"><a href="/app/memories/{e(record['id'])}">返回记忆</a> / 待确认</p>
<div class="section-head"><div><span class="badge warn">待确认</span><h1 style="font-size:38px;margin:8px 0 0">先看要发什么，再决定。</h1></div><span class="mono">{e(pending['id'])}</span></div>
<div class="grid two">
  <div class="panel">
    <h3>请求摘要</h3>
    <p class="meta">能力：{e(pending['capability'])} · 状态：{e(status)} · 第 {e(int(pending.get('step', 0)) + 1)} 步</p>
    <p class="meta">目的地：{e(request.get('endpoint', ''))}</p>
    <p class="meta">模型：{e(request.get('model', ''))} · 输出上限：{e(request.get('max_tokens', ''))} tokens</p>
    <p class="meta">记录版本：{e(pending.get('record_version', 0))} · 创建：{e(pending['created_at'])}</p>
    <details open><summary>发送给模型的消息</summary><pre>{_json(request.get('messages', []))}</pre></details>
    <details><summary>记录快照（确认绑定）</summary><pre>{_json(snapshot)}</pre></details>
  </div>
  <div class="panel">
    <h3>确认规则</h3>
    <p class="muted">确认时会再次核对记忆版本、模型配置、Key 指纹和发送内容；任一项变化都会作废本次确认，不会把旧结果写到新记忆上。</p>
    <p class="muted">这是逐次授权：同一次观察的下一步会生成新的确认请求，不会自动连环外发。</p>
    {actions}
  </div>
</div>
"""
    return layout("确认模型请求", body, "/app/memories", error=error)


def settings_page(settings: dict[str, Any], message: str = "", error: str = "") -> str:
    mode = settings.get("mode", "local")
    body = f"""
<div class="section-head"><h1 style="font-size:42px;margin:0">模型设置</h1><span class="muted">默认不上传；未配置时核心 AI 不可用</span></div>
<div class="panel form-card">
  <form method="post" action="/app/settings/ai">
    <label>模式<select name="mode">
      <option value="local"{" selected" if mode == "local" else ""}>local：不启用模型，核心 AI 不可用，零外发</option>
      <option value="byok"{" selected" if mode == "byok" else ""}>byok：用户自己的 OpenAI 兼容端点</option>
    </select></label>
    <div class="form-row">
      <label>端点<input name="base_url" value="{e(settings.get('base_url', ''))}" placeholder="https://api.openai.com/v1"></label>
      <label>模型名<input name="model_name" value="{e(settings.get('model_name', ''))}" placeholder="gpt-4o-mini"></label>
    </div>
    <div class="form-row">
      <label>超时（秒）<input name="timeout_seconds" value="{e(settings.get('timeout_seconds', 20))}" type="number" min="1" max="60"></label>
      <label>输出上限 tokens<input name="max_output_tokens" value="{e(settings.get('max_output_tokens', 900))}" type="number" min="64" max="4000"></label>
    </div>
    <label>每日 BYOK 请求上限<input name="daily_limit" value="{e(settings.get('daily_limit', 20))}" type="number" min="1" max="200"></label>
    <label>API Key（留空表示不修改；仅保存在服务端，浏览器不读取已保存值）
      <input name="api_key" type="password" autocomplete="off" placeholder="sk-...">
    </label>
    <label><span><input name="clear_key" type="checkbox" style="width:auto;margin-right:8px">清除已保存的 Key</span></label>
    <div class="actions"><button class="btn" type="submit">保存设置</button><a class="btn secondary" href="/app">返回工作台</a></div>
  </form>
  <p class="meta" style="margin-top:14px">Key 状态：{e('已保存 · 指纹 ' + settings.get('api_key_fingerprint', '') if settings.get('api_key_saved') else '未保存')} · 配置代际 {e(settings.get('settings_generation', 0))}</p>
  <p class="muted">Key 使用 AES-GCM 加密，AAD 为 memory-grove/byok/v1；密钥来自 MEMORY_GROVE_SECRET_KEY 或数据目录下的密钥文件。</p>
  <p class="alert">默认 local 不生成任何正式 AI 结果；四项能力会明确提示“模型未配置”。BYOK 输出必须确认并显式采纳，才能进入记录的正式复核和冲突处理门禁。</p>
</div>
"""
    return layout("模型设置", body, "/app/settings/ai", message, error)


def help_page() -> str:
    body = """
<div class="section-head"><h1 style="font-size:42px;margin:0">帮助与边界</h1><a href="/app">返回工作台</a></div>
<div class="grid two">
  <div class="panel">
    <h3>怎么用</h3>
    <ol>
      <li>新建一条记忆：主题、事实、来源必填。</li>
      <li>同主题不同事实会自动标为冲突；先运行并采纳判断与生成的模型复核，再选择保留哪一条。</li>
      <li>有效期过后记录标为过期，不再算当前事实。</li>
      <li>四项 AI 能力从当前记忆集出发；BYOK 请求逐次确认，输出须显式采纳。</li>
    </ol>
  </div>
  <div class="panel">
    <h3>明确不做什么</h3>
    <ul>
      <li>不自动把模型输出写成新事实；正式复核只进入记录审核区，冲突处理仍由人确认。</li>
      <li>不验证外部来源的真实性，只记录来源文本。</li>
      <li>不做多用户身份认证或权限隔离。</li>
      <li>不做完整 WCAG 审计；只验证键盘主流程与响应式布局。</li>
      <li>不在本机测试中调用真实模型或使用真实 Key。</li>
    </ul>
  </div>
</div>
<div class="panel" style="margin-top:16px"><h3>数据放在哪</h3><p class="muted">SQLite 默认在 data/app.db，可用 APP_DB 覆盖。BYOK 密钥文件在数据库同目录，权限尽量收窄；生产部署应通过环境变量注入主密钥。</p></div>
"""
    return layout("帮助", body, "/help")


def empty(title: str, text: str, actions: str = "") -> str:
    return f'<div class="empty"><h3>{e(title)}</h3><p class="muted">{e(text)}</p>{actions}</div>'
