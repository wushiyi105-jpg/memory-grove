from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import ai, domain, ui
from .store import Store
from .use_cases import MemoryUseCase

STORE: Store | None = None
USE_CASE: MemoryUseCase | None = None
ID = r"([a-f0-9]{12})"


def _location(path: str) -> str:
    """Keep redirect headers ASCII-safe; Chinese messages are percent-encoded."""
    base, _, query = path.partition("?")
    if not query:
        return path
    params = parse_qs(query, keep_blank_values=True)
    encoded = "&".join(f"{quote(str(key), safe='')}={quote(str(values[-1]), safe='')}" for key, values in params.items())
    return f"{base}?{encoded}" if encoded else base


def _json(data: object, code: int = 200) -> tuple[int, str, str]:
    return code, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False, indent=2)


def _html(body: str, code: int = 200) -> tuple[int, str, str]:
    return code, "text/html; charset=utf-8", body


class Handler(BaseHTTPRequestHandler):
    server_version = "MemoryGrove/0.2.3"

    def _send(self, code: int, content_type: str, body: str, headers: dict[str, str] | None = None) -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _read_form(self) -> dict[str, str]:
        length = min(int(self.headers.get("Content-Length", "0")), 1_000_000)
        raw = self.rfile.read(length).decode("utf-8")
        return {key: values[-1] for key, values in parse_qs(raw, keep_blank_values=True).items()}

    def _store(self) -> Store:
        if STORE is None:
            raise RuntimeError("store not initialized")
        return STORE

    def _use_case(self) -> MemoryUseCase:
        if USE_CASE is None:
            raise RuntimeError("use case not initialized")
        return USE_CASE

    def _pending_record(self, pending_id: str) -> tuple[dict, dict] | None:
        pending = self._store().get_pending(pending_id)
        if not pending:
            return None
        record = self._store().get(pending["record_id"])
        if not record:
            return None
        return pending, record

    def _record(self, rid: str) -> dict | None:
        item = self._store().get(rid)
        if not item or item.get("kind") != domain.KIND:
            return None
        return item

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        store = self._store()
        if path == "/":
            return self._send(*_html(ui.landing()))
        if path == "/app":
            items = store.list(domain.KIND)
            return self._send(*_html(ui.workbench(
                items,
                store.dashboard(),
                store.run_counts(),
                query.get("msg", [""])[-1],
                query.get("err", [""])[-1],
            )))
        if path == "/app/memories":
            status = query.get("status", [""])[-1]
            q = query.get("q", [""])[-1].strip().lower()
            items = store.list(domain.KIND, limit=500)
            if status:
                items = [item for item in items if item["result"].get("status") == status]
            if q:
                items = [
                    item for item in items
                    if q in str(item["result"].get("subject", "")).lower()
                    or q in str(item["result"].get("summary", "")).lower()
                    or q in str(item["result"].get("source", "")).lower()
                ]
            return self._send(*_html(ui.memories_page(items, status, q, query.get("msg", [""])[-1], query.get("err", [""])[-1])))
        if path == "/app/memories/new":
            return self._send(*_html(ui.new_page()))
        match = re.fullmatch(r"/app/memories/" + ID, path)
        if match:
            item = self._record(match.group(1))
            if not item:
                return self._send(*_html(ui.layout("未找到", ui.empty("记忆不存在", "返回列表重新选择一条记忆。")), 404))
            runs = store.list_runs(item["id"])
            pending = (store.list_pending(item["id"]) or [None])[0]
            review_ready, review_reason = store.model_review_status(item["id"])
            return self._send(*_html(ui.detail_page(
                item,
                runs,
                pending,
                query.get("msg", [""])[-1],
                query.get("err", [""])[-1],
                review_ready,
                review_reason,
            )))
        match = re.fullmatch(r"/app/memories/" + ID + r"/export", path)
        if match:
            item = self._record(match.group(1))
            if not item:
                return self._send(*_json({"error": "not found"}, 404))
            review_ready, review_reason = store.model_review_status(item["id"])
            pack = item["result"].get("model_review") if isinstance(item["result"].get("model_review"), dict) else {}
            entries = pack.get("entries") if isinstance(pack.get("entries"), dict) else {}
            data = {
                "product": domain.TITLE,
                "version": domain.VERSION,
                "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "record": item,
                "context": domain.memory_context(store.context_records()),
                "runs": store.list_runs(item["id"]),
                "boundary": {
                    "identity_authenticated": False,
                    "receipt_tamper_proof": False,
                    "screen_reader_tested": False,
                    "wcag_full_audit": False,
                    "real_model_sent": False,
                    "model_reviewed": review_ready,
                    "model_review_status": review_reason,
                    "model_review_capabilities": sorted(entries),
                    "model_review_required_for_conflict": list(domain.REQUIRED_REVIEW_CAPABILITIES),
                    "model_review_bound_version": pack.get("bound_version"),
                },
            }
            return self._send(*_json(data))
        if path == "/app/ai":
            return self._send(*_html(ui.ai_page(store.list_runs(), store.run_counts())))
        match = re.fullmatch(r"/app/ai/runs/" + ID, path)
        if match:
            run = store.get_run(match.group(1))
            if not run:
                return self._send(*_html(ui.layout("未找到", ui.empty("AI 记录不存在", "返回 AI 记录列表。")), 404))
            record = store.get(run["record_id"])
            pack = (record or {}).get("result", {}).get("model_review") or {}
            entries = pack.get("entries") if isinstance(pack.get("entries"), dict) else {}
            adopted = (entries.get(run["capability"]) or {}).get("run_id") == run["id"]
            return self._send(*_html(ui.run_detail(run, record, adopted)))
        match = re.fullmatch(r"/app/ai/pending/" + ID, path)
        if match:
            pair = self._pending_record(match.group(1))
            if not pair:
                return self._send(*_html(ui.layout("未找到", ui.empty("待确认请求不存在", "可能已过期或被处理。")), 404))
            pending, record = pair
            if pending["status"] == "completed":
                try:
                    recovered = store.recover_confirmation(pending["id"], record["id"])
                except ValueError as exc:
                    return self._send(*_html(ui.pending_page(pending, record, str(exc)), 409))
                if recovered["kind"] == "run":
                    return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/ai/runs/{recovered['run']['id']}"})
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/ai/pending/{recovered['pending']['id']}"})
            return self._send(*_html(ui.pending_page(pending, record)))
        if path == "/app/settings/ai":
            saved = "设置已保存。" if query.get("saved", [""])[-1] else ""
            return self._send(*_html(ui.settings_page(store.get_settings(), saved, query.get("err", [""])[-1])))
        if path == "/help":
            return self._send(*_html(ui.help_page()))
        if path == "/api/health":
            return self._send(*_json({"status": "ok", "product": domain.TITLE, "version": domain.VERSION}))
        return self._send(*_html(ui.layout("未找到", ui.empty("页面不存在", "检查网址或返回工作台。")), 404))

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        form = self._read_form()
        store = self._store()
        use_case = self._use_case()
        try:
            if path == "/app/memories/create":
                item = use_case.create(form)
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/memories/{item['id']}"})
            match = re.fullmatch(r"/app/memories/" + ID + r"/resolve", path)
            if match:
                item = use_case.resolve(match.group(1), form)
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": _location(f"/app/memories/{item['id']}?msg=冲突处理已保存")})
            match = re.fullmatch(r"/app/memories/" + ID + r"/memo", path)
            if match:
                item = use_case.save_memo(match.group(1), form)
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": _location(f"/app/memories/{item['id']}?msg=备注已保存")})
            match = re.fullmatch(r"/app/memories/" + ID + r"/ai/(judge|explain|generate|observe)", path)
            if match:
                item = self._record(match.group(1))
                if not item:
                    raise ValueError("记忆不存在")
                outcome = ai.preview(store, item, match.group(2), form)
                if outcome["kind"] == "run":
                    return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/ai/runs/{outcome['run']['id']}"})
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/ai/pending/{outcome['pending']['id']}"})
            match = re.fullmatch(r"/app/ai/runs/" + ID + r"/adopt", path)
            if match:
                record_id = form.get("record_id", "")
                version = int(form.get("record_version", "0"))
                item = store.adopt_model_run(record_id, match.group(1), expected_version=version)
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": _location(f"/app/memories/{item['id']}?msg=模型复核已采纳")})
            match = re.fullmatch(r"/app/ai/pending/" + ID + r"/confirm", path)
            if match:
                record_id = form.get("record_id", "")
                item = self._record(record_id)
                if not item:
                    raise ValueError("记忆不存在")
                outcome = ai.confirm(store, match.group(1), item)
                if outcome["kind"] == "run":
                    return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/ai/runs/{outcome['run']['id']}"})
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/ai/pending/{outcome['pending']['id']}"})
            match = re.fullmatch(r"/app/ai/pending/" + ID + r"/cancel", path)
            if match:
                record_id = form.get("record_id", "")
                store.cancel_pending(match.group(1), record_id)
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": f"/app/memories/{record_id}?msg=已取消待确认请求"})
            if path == "/app/settings/ai":
                store.save_settings(form, api_key=form.get("api_key", ""), clear_key=bool(form.get("clear_key")))
                return self._send(303, "text/plain; charset=utf-8", "", {"Location": "/app/settings/ai?saved=1"})
        except (ValueError, ai.AIError) as exc:
            if path == "/app/memories/create":
                return self._send(*_html(ui.new_page(form, str(exc)), 400))
            if path == "/app/settings/ai":
                return self._send(*_html(ui.settings_page(store.get_settings(), error=str(exc)), 400))
            if path.startswith("/app/ai/runs/"):
                run_id = path.split("/")[4]
                run = store.get_run(run_id)
                if run:
                    record = store.get(run["record_id"])
                    pack = (record or {}).get("result", {}).get("model_review") or {}
                    entries = pack.get("entries") if isinstance(pack.get("entries"), dict) else {}
                    adopted = (entries.get(run["capability"]) or {}).get("run_id") == run["id"]
                    return self._send(*_html(ui.run_detail(run, record, adopted, str(exc)), 400))
            if path.startswith("/app/ai/pending/"):
                pair = self._pending_record(path.split("/")[4])
                if pair:
                    return self._send(*_html(ui.pending_page(pair[0], pair[1], str(exc)), 400))
            return self._send(*_html(ui.layout("操作失败", ui.empty("操作未完成", str(exc))), 400))
        except Exception as exc:
            return self._send(*_html(ui.layout("操作失败", ui.empty("操作未完成", str(exc))), 500))
        return self._send(*_html(ui.layout("未找到", ui.empty("页面不存在", "检查网址或返回工作台。")), 404))

    def log_message(self, fmt: str, *args: object) -> None:
        return


def main(argv: list[str] | None = None) -> None:
    global STORE, USE_CASE
    parser = argparse.ArgumentParser(description=domain.TITLE)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=None)
    args = parser.parse_args(argv)
    STORE = Store(args.db)
    USE_CASE = MemoryUseCase(STORE)
    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    print(f"{domain.TITLE} {domain.VERSION} running at http://127.0.0.1:{args.port}")
    server.serve_forever()
