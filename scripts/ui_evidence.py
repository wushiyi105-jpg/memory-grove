"""CI-only browser evidence for Memory Grove.

Starts the real HTTP handler with a temporary SQLite database, seeds conflicts,
then drives a synthetic OpenAI-compatible model through all four capabilities.
Every byok review is explicitly adopted before conflict resolution; no real key
or model is used.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
import struct
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

from app import __version__, server
from app.store import Store
from app.use_cases import MemoryUseCase


class SyntheticModel(BaseHTTPRequestHandler):
    calls = 0

    def _json(self, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).calls += 1
        prompt = json.loads(body["messages"][1]["content"])
        task = prompt.get("task")
        context = prompt.get("context", {})
        memory = context.get("memory", {})
        record_id = context.get("memory_id", "")
        conflicts = memory.get("conflict_items", [])
        if task == "judge":
            content = {
                "verdict": "needs_tuning" if conflicts else "usable",
                "risk": "medium" if conflicts else "low",
                "confidence": 0.86,
                "findings": [
                    {"qid": item["id"], "finding": f"{item.get('subject')} 与 {item.get('conflict_ids')} 存在不同事实"}
                    for item in conflicts[:3]
                ],
                "missing": [],
                "next_action": "核对来源后逐条保留；不要一次清空所有冲突",
            }
        elif task == "explain":
            content = {
                "title": f"{context.get('subject', '当前记忆')}为什么出现冲突",
                "body": f"完整记忆集共 {memory.get('total', 0)} 条，当前 {len(conflicts)} 条冲突；冲突来自同主题不同事实，需要按来源逐条确认。",
                "citations": [item["id"] for item in conflicts[:3]],
                "uncertainties": ["来源文本未做外部验真"],
            }
        elif task == "generate":
            suggestions = [
                {"qid": item["id"], "suggestion": f"核对 {item.get('subject')} 的新旧来源，保留更可信的一条并逐条替代"}
                for item in conflicts[:3]
            ] or [{"qid": record_id or "*", "suggestion": "当前无冲突，继续补充来源和有效期"}]
            content = {
                "title": "记忆修订方案",
                "body": "先核对同主题新旧来源，再逐条处理冲突；保留新事实时仍需用户确认。",
                "suggestions": suggestions,
                "editable": True,
            }
        else:
            history = prompt.get("history", [])
            if not history:
                content = {"action": "list_conflicts", "args": {}, "reason": "先列同主题冲突"}
            elif history[-1]["tool"] == "list_conflicts":
                result = history[-1]["result"]
                if result["count"]:
                    content = {
                        "action": "fact_detail",
                        "args": {"id": result["conflicts"][0]["id"]},
                        "reason": "按 list_conflicts 的实际结果读取一条冲突",
                    }
                else:
                    content = {"action": "finish", "args": {}, "reason": "list_conflicts 显示没有冲突，直接结束"}
            else:
                content = {"action": "finish", "args": {}, "reason": "已核对工具结果"}
        self._json(
            {
                "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 6},
            }
        )

    def log_message(self, *args: object) -> None:
        return


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("not a PNG")
    return struct.unpack(">II", data[16:24])


def post(port: int, path: str, data: dict[str, str]) -> tuple[int, str, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    body = urllib.parse.urlencode(data)
    conn.request("POST", path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    response = conn.getresponse()
    text = response.read().decode("utf-8")
    result = (response.status, response.getheader("Location") or "", text)
    conn.close()
    return result


def get(port: int, path: str) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    conn.request("GET", path)
    response = conn.getresponse()
    data = response.read()
    status = response.status
    conn.close()
    return status, data


def capture(
    page,
    base: str,
    path: str,
    filename: str,
    out: Path,
    width: int,
    manifest: list[dict],
    *,
    check_overflow: bool = True,
) -> None:
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(base + path, wait_until="networkidle")
    if check_overflow:
        overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
        if overflow:
            raise AssertionError(f"horizontal overflow at {width}px: {path}")
    target = out / filename
    page.screenshot(path=str(target), full_page=True)
    data = target.read_bytes()
    pixel_width, pixel_height = png_size(data)
    manifest.append(
        {
            "file": filename,
            "path": path,
            "viewport": f"{width}x900",
            "pixels": f"{pixel_width}x{pixel_height}",
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    tmp = tempfile.TemporaryDirectory()
    synthetic = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticModel)
    synthetic_thread = threading.Thread(target=synthetic.serve_forever, daemon=True)
    synthetic_thread.start()
    SyntheticModel.calls = 0
    store = Store(Path(tmp.name) / "app.db")
    server.STORE = store
    server.USE_CASE = MemoryUseCase(store)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_port
    base = f"http://127.0.0.1:{port}"
    manifest: list[dict] = []
    try:
        def create(data: dict[str, str]) -> str:
            status, location, body = post(port, "/app/memories/create", data)
            if status != 303:
                raise AssertionError(f"create failed: {status} {body[:300]}")
            return location.rsplit("/", 1)[-1]

        old_a = create({"subject": "客户A的沟通偏好", "fact": "偏好电话沟通", "source": "2026-11-20 销售记录"})
        active_a = create(
            {
                "subject": "客户A的沟通偏好",
                "fact": "偏好邮件沟通",
                "source": "2026-12-05 客户会议纪要",
                "supersedes_id": old_a,
            }
        )
        old_b = create({"subject": "客户B的开票信息", "fact": "开增值税普通发票", "source": "2026-10 合同"})
        conflict_b = create(
            {
                "subject": "客户B的开票信息",
                "fact": "开增值税专用发票",
                "source": "2026-12-06 财务邮件",
            }
        )
        extra_b = create(
            {
                "subject": "客户B的开票信息",
                "fact": "开电子发票",
                "source": "2026-12-07 财务补充",
            }
        )
        clean_c = create({"subject": "客户C的结算周期", "fact": "每月 5 日结算", "source": "2026-12 合同"})
        if store.get(conflict_b)["result"]["status"] != "conflict":
            raise AssertionError("seed conflict was not detected")
        if set(store.get(conflict_b)["result"]["conflict_ids"]) != {old_b, extra_b}:
            raise AssertionError("multi-conflict ids were truncated")
        initial_conflict_ids = sorted(store.get(conflict_b)["result"]["conflict_ids"])

        store.save_settings(
            {
                "mode": "local",
                "base_url": "https://api.openai.com/v1",
                "model_name": "local-rules-disabled",
                "timeout_seconds": "5",
                "max_output_tokens": "256",
                "daily_limit": "20",
            }
        )
        status, _, body = post(port, f"/app/memories/{conflict_b}/ai/judge", {})
        if status != 400 or "模型未配置" not in body:
            raise AssertionError(f"local model was not blocked: {status} {body[:200]}")
        local_status = 400
        local_runs = store.run_counts()["total"]

        status, _, body = post(port, f"/app/memories/{conflict_b}/resolve", {"choice": "keep_new", "target_id": old_b})
        if status != 400:
            raise AssertionError(f"conflict resolved without adopted model review: {status}")
        no_review_resolve_status = status

        store.save_settings(
            {
                "mode": "byok",
                "base_url": f"http://127.0.0.1:{synthetic.server_port}/v1",
                "model_name": "synthetic-ui-model",
                "timeout_seconds": "5",
                "max_output_tokens": "256",
                "daily_limit": "20",
            },
            api_key="sk-synthetic-ui",
        )
        runs = {}

        def run_capability(capability: str) -> str:
            status, location, body = post(port, f"/app/memories/{conflict_b}/ai/{capability}", {})
            if status != 303:
                raise AssertionError(f"{capability} preview failed: {status} {body[:200]}")
            pending_id = location.rsplit("/", 1)[-1]
            status, location, body = post(port, f"/app/ai/pending/{pending_id}/confirm", {"record_id": conflict_b})
            if status != 303:
                raise AssertionError(f"{capability} confirm failed: {status} {body[:200]}")
            run_id = location.rsplit("/", 1)[-1]
            current = store.get(conflict_b)
            status, _, body = post(
                port,
                f"/app/ai/runs/{run_id}/adopt",
                {"record_id": conflict_b, "record_version": str(current["version"])},
            )
            if status != 303:
                raise AssertionError(f"{capability} adoption failed: {status} {body[:200]}")
            runs[capability] = run_id
            return run_id

        for capability in ("judge", "explain", "generate"):
            run_capability(capability)

        status, location, _ = post(port, f"/app/memories/{conflict_b}/ai/observe", {})
        if status != 303:
            raise AssertionError("observe preview failed")
        pending_one = location.rsplit("/", 1)[-1]
        status, location, body = post(port, f"/app/ai/pending/{pending_one}/confirm", {"record_id": conflict_b})
        if status != 303:
            raise AssertionError(f"observe first step failed: {status} {body[:200]}")
        pending_two = location.rsplit("/", 1)[-1]
        calls_after_first = SyntheticModel.calls
        status, location, _ = post(port, f"/app/ai/pending/{pending_one}/confirm", {"record_id": conflict_b})
        if status != 303 or location != f"/app/ai/pending/{pending_two}":
            raise AssertionError("completed step did not recover to the same next pending")
        if SyntheticModel.calls != calls_after_first:
            raise AssertionError("recovering a completed step sent another model request")
        recovery = {
            "from_pending": pending_one,
            "to_pending": pending_two,
            "model_calls_before": calls_after_first,
            "model_calls_after": SyntheticModel.calls,
        }
        status, location, body = post(port, f"/app/ai/pending/{pending_two}/confirm", {"record_id": conflict_b})
        if status != 303:
            raise AssertionError(f"observe second step failed: {status} {body[:200]}")
        pending_three = location.rsplit("/", 1)[-1]
        status, location, body = post(port, f"/app/ai/pending/{pending_three}/confirm", {"record_id": conflict_b})
        if status != 303:
            raise AssertionError(f"observe finish failed: {status} {body[:200]}")
        observe_run = location.rsplit("/", 1)[-1]
        current = store.get(conflict_b)
        status, _, body = post(
            port,
            f"/app/ai/runs/{observe_run}/adopt",
            {"record_id": conflict_b, "record_version": str(current["version"])},
        )
        if status != 303:
            raise AssertionError(f"observe adoption failed: {status} {body[:200]}")
        runs["observe"] = observe_run

        status, location, _ = post(port, f"/app/memories/{clean_c}/ai/observe", {})
        if status != 303:
            raise AssertionError("clean observe preview failed")
        clean_pending_one = location.rsplit("/", 1)[-1]
        status, location, body = post(port, f"/app/ai/pending/{clean_pending_one}/confirm", {"record_id": clean_c})
        if status != 303:
            raise AssertionError(f"clean observe first step failed: {status} {body[:200]}")
        clean_pending_two = location.rsplit("/", 1)[-1]
        status, location, body = post(port, f"/app/ai/pending/{clean_pending_two}/confirm", {"record_id": clean_c})
        if status != 303:
            raise AssertionError(f"clean observe finish failed: {status} {body[:200]}")
        runs["observe_clean"] = location.rsplit("/", 1)[-1]

        status, location, _ = post(port, f"/app/memories/{clean_c}/ai/judge", {})
        if status != 303:
            raise AssertionError("pending snapshot preview failed")
        pending_snapshot = location.rsplit("/", 1)[-1]
        status, _, _ = post(port, f"/app/ai/pending/{pending_snapshot}/cancel", {"record_id": clean_c})
        if status != 303:
            raise AssertionError("pending snapshot cancel failed")

        record_before_resolve = store.get(conflict_b)
        review_pack = record_before_resolve["result"].get("model_review") or {}
        entries = review_pack.get("entries") or {}
        if sorted(entries) != ["explain", "generate", "judge", "observe"]:
            raise AssertionError(f"formal review capability pack incomplete: {sorted(entries)}")
        ready, reason = store.model_review_status(conflict_b)
        if not ready:
            raise AssertionError(f"adopted review is not current: {reason}")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(device_scale_factor=1, locale="zh-CN")
            capture(page, base, "/", "01-landing-1280.png", out, 1280, manifest)
            capture(page, base, "/app", "02-workbench-1280.png", out, 1280, manifest)
            capture(page, base, "/app/memories/new", "03-new-memory-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/memories/{conflict_b}", "04-memory-detail-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/memories/{conflict_b}", "05-memory-detail-390.png", out, 390, manifest)
            capture(page, base, f"/app/memories/{conflict_b}", "06-memory-detail-360.png", out, 360, manifest)
            capture(page, base, f"/app/memories/{conflict_b}", "07-memory-detail-768.png", out, 768, manifest)
            capture(page, base, "/app/settings/ai", "08-settings-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/ai/pending/{pending_snapshot}", "09-pending-step-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/ai/pending/{pending_snapshot}", "10-pending-step-390.png", out, 390, manifest)
            conflict_steps = [step["tool"] for step in store.get_run(runs["observe"])["output"]["steps"]]
            clean_steps = [step["tool"] for step in store.get_run(runs["observe_clean"])["output"]["steps"]]
            if conflict_steps != ["list_conflicts", "fact_detail", "finish"]:
                raise AssertionError(f"unexpected conflict branch: {conflict_steps}")
            if clean_steps != ["list_conflicts", "finish"]:
                raise AssertionError(f"unexpected clean branch: {clean_steps}")

            capture(page, base, "/app/ai", "11-ai-audit-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/ai/runs/{runs['observe']}", "12-observe-run-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/ai/runs/{runs['judge']}", "13-judge-run-1280.png", out, 1280, manifest)
            capture(page, base, "/app/memories", "14-memories-list-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/ai/runs/{runs['observe_clean']}", "20-observe-clean-1280.png", out, 1280, manifest)
            capture(page, base, "/app", "15-workbench-390.png", out, 390, manifest)
            capture(page, base, "/app/memories/new", "16-new-memory-390.png", out, 390, manifest)

            capture(page, base, f"/app/memories/{conflict_b}/export", "19-export-390.png", out, 390, manifest, check_overflow=False)

            status, data = get(port, f"/app/memories/{conflict_b}/export")
            if status != 200:
                raise AssertionError("export failed")
            export = out / "memory-grove-export.json"
            export.write_bytes(data)
            exported = json.loads(data)
            if "sk-" in data.decode("utf-8", errors="ignore"):
                raise AssertionError("export leaked a key-like string")
            if not exported["boundary"]["model_reviewed"]:
                raise AssertionError("export did not mark the adopted model review")
            if sorted(exported["boundary"]["model_review_capabilities"]) != ["explain", "generate", "judge", "observe"]:
                raise AssertionError("export did not contain four adopted reviews")
            manifest.append(
                {
                    "file": export.name,
                    "path": f"/app/memories/{conflict_b}/export",
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "status": exported["record"]["result"]["status"],
                    "record_id": conflict_b,
                    "model_reviewed": True,
                    "model_review_capabilities": sorted(exported["boundary"]["model_review_capabilities"]),
                }
            )

            status, _, body = post(port, f"/app/memories/{conflict_b}/resolve", {"choice": "keep_new", "target_id": old_b})
            if status != 303:
                raise AssertionError(f"gated conflict resolve failed: {status} {body[:200]}")
            resolved_one = store.get(conflict_b)
            if resolved_one["result"]["status"] != "conflict" or resolved_one["result"]["conflict_ids"] != [extra_b]:
                raise AssertionError(f"one conflict should remain: {resolved_one['result']['status']} {resolved_one['result']['conflict_ids']}")
            status, _, body = post(port, f"/app/memories/{conflict_b}/resolve", {"choice": "keep_new", "target_id": extra_b})
            if status != 400 or "旧版本" not in body:
                raise AssertionError(f"stale review did not block the second resolve: {status} {body[:200]}")
            stale_resolve_status = status
            capture(page, base, f"/app/memories/{conflict_b}", "21-resolved-once-1280.png", out, 1280, manifest)

            page.set_viewport_size({"width": 1280, "height": 900})
            page.goto(base + "/app/memories/new", wait_until="networkidle")
            page.locator('input[name="subject"]').focus()
            page.keyboard.type("键盘录入的客户C")
            page.locator('input[name="fact"]').focus()
            page.keyboard.type("需要每月对账")
            page.locator('input[name="source"]').focus()
            page.keyboard.type("2026-12-07 键盘测试")
            page.locator('input[name="subject"]').focus()
            keyboard_target = out / "17-keyboard-form-1280.png"
            page.screenshot(path=str(keyboard_target), full_page=True)
            keyboard_data = keyboard_target.read_bytes()
            keyboard_width, keyboard_height = png_size(keyboard_data)
            manifest.append(
                {
                    "file": keyboard_target.name,
                    "path": "/app/memories/new",
                    "viewport": "1280x900",
                    "pixels": f"{keyboard_width}x{keyboard_height}",
                    "bytes": len(keyboard_data),
                    "sha256": hashlib.sha256(keyboard_data).hexdigest(),
                    "keyboard_focus": True,
                }
            )
            page.locator('button[type="submit"]').focus()
            page.keyboard.press("Enter")
            page.wait_for_url(re.compile(r"/app/memories/[a-f0-9]{12}$"), timeout=15000)
            keyboard_run = page.url.rsplit("/", 1)[-1]
            capture(page, base, f"/app/memories/{keyboard_run}", "18-keyboard-created-1280.png", out, 1280, manifest)
            browser.close()
        report = {
            "product": "Memory Grove",
            "version": __version__,
            "record_id": conflict_b,
            "active_record_id": active_a,
            "clean_record_id": clean_c,
            "multi_conflict_ids": initial_conflict_ids,
            "resolved_first_conflict_ids": [extra_b],
            "resolved_first_status": resolved_one["result"]["status"],
            "keyboard_record_id": keyboard_run,
            "runs": runs,
            "recovery": recovery,
            "observe_branches": {
                "conflicts": {"tools": conflict_steps, "run_id": runs["observe"]},
                "clean": {"tools": clean_steps, "run_id": runs["observe_clean"]},
            },
            "files": manifest,
            "context_scope": "all_memory_records",
            "ui_list_limit": 500,
            "local_ai_status": local_status,
            "local_run_count": local_runs,
            "no_review_resolve_status": no_review_resolve_status,
            "stale_review_resolve_status": stale_resolve_status,
            "model_review_capabilities": sorted(entries),
            "model_review_bound_version": record_before_resolve["version"],
            "model_reviewed_before_resolve": ready,
            "synthetic_model_sent": True,
            "synthetic_model_calls": SyntheticModel.calls,
            "synthetic_observe_branch": "conflicts",
            "real_model_sent": False,
            "identity_authenticated": False,
            "receipt_tamper_proof": False,
            "screen_reader_tested": False,
            "wcag_full_audit": False,
            "horizontal_overflow": False,
        }
        (out / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"files": len(manifest), "record_id": conflict_b}, ensure_ascii=False))
    finally:
        httpd.shutdown()
        httpd.server_close()
        synthetic.shutdown()
        synthetic.server_close()
        server.STORE = None
        server.USE_CASE = None
        tmp.cleanup()


if __name__ == "__main__":
    main()
