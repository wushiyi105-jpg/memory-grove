"""CI-only browser evidence for Memory Grove.

Starts the real HTTP handler with a temporary SQLite database, creates seeded
memories, runs local judge/explain/generate, then drives a synthetic
OpenAI-compatible model through a conflict-aware observation. No real key or
model is used.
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

        store.save_settings(
            {
                "mode": "local",
                "base_url": "https://api.openai.com/v1",
                "model_name": "local-rules",
                "timeout_seconds": "5",
                "max_output_tokens": "256",
                "daily_limit": "20",
            }
        )
        runs = {}
        for capability in ("judge", "explain", "generate"):
            status, location, _ = post(port, f"/app/memories/{conflict_b}/ai/{capability}", {})
            if status != 303:
                raise AssertionError(f"{capability} failed: {status}")
            runs[capability] = location.rsplit("/", 1)[-1]
        generated = store.get_run(runs["generate"])
        if not generated:
            raise AssertionError("generate run missing")
        status, _, _ = post(port, f"/app/memories/{conflict_b}/memo", {"memo": generated["output"]["body"]})
        if status != 303:
            raise AssertionError("memo save failed")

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
            capture(page, base, f"/app/ai/pending/{pending_two}", "09-pending-step-1280.png", out, 1280, manifest)
            capture(page, base, f"/app/ai/pending/{pending_two}", "10-pending-step-390.png", out, 390, manifest)
            status, location, body = post(port, f"/app/ai/pending/{pending_two}/confirm", {"record_id": conflict_b})
            if status != 303:
                raise AssertionError(f"observe second step failed: {status} {body[:200]}")
            pending_three = location.rsplit("/", 1)[-1]
            status, location, body = post(port, f"/app/ai/pending/{pending_three}/confirm", {"record_id": conflict_b})
            if status != 303:
                raise AssertionError(f"observe finish failed: {status} {body[:200]}")
            runs["observe"] = location.rsplit("/", 1)[-1]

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
            capture(page, base, f"/app/memories/{conflict_b}/export", "19-export-390.png", out, 390, manifest, check_overflow=False)
            browser.close()

        status, data = get(port, f"/app/memories/{conflict_b}/export")
        if status != 200:
            raise AssertionError("export failed")
        export = out / "memory-grove-export.json"
        export.write_bytes(data)
        exported = json.loads(data)
        if "sk-" in data.decode("utf-8", errors="ignore"):
            raise AssertionError("export leaked a key-like string")
        manifest.append(
            {
                "file": export.name,
                "path": f"/app/memories/{conflict_b}/export",
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "status": exported["record"]["result"]["status"],
                "record_id": conflict_b,
            }
        )
        report = {
            "product": "Memory Grove",
            "version": __version__,
            "record_id": conflict_b,
            "active_record_id": active_a,
            "clean_record_id": clean_c,
            "multi_conflict_ids": store.get(conflict_b)["result"]["conflict_ids"],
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
