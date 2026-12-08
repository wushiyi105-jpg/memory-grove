import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlencode

from app import ai, domain
from app.model import ModelResult
from app.server import Handler
from app.store import Store
from app.use_cases import MemoryUseCase


class FakeGateway:
    def __init__(self, contents):
        self.contents = list(contents)

    def complete(self, *, base_url, api_key, model, messages, max_tokens, timeout):
        content = self.contents.pop(0)
        return ModelResult(content=content, input_tokens=10, output_tokens=5, latency_ms=7)


class TestServer(ThreadingHTTPServer):
    daemon_threads = True


class MemoryGroveWebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.store = Store(str(Path(cls.tmp.name) / "app.db"))
        import app.server as web

        cls.web = web
        web.STORE = cls.store
        web.USE_CASE = MemoryUseCase(cls.store)
        cls.httpd = TestServer(("127.0.0.1", 0), Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.web.STORE = None
        cls.web.USE_CASE = None
        cls.tmp.cleanup()

    def request(self, method, path, form=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = None
        headers = {}
        if form is not None:
            body = urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        text = response.read().decode("utf-8")
        result = (response.status, dict(response.getheaders()), text)
        conn.close()
        return result

    def create(self, subject, fact, source, valid_until="", supersedes_id=""):
        status, headers, _ = self.request(
            "POST",
            "/app/memories/create",
            {"subject": subject, "fact": fact, "source": source, "valid_until": valid_until, "supersedes_id": supersedes_id},
        )
        self.assertEqual(status, 303)
        return headers["Location"].rsplit("/", 1)[-1]

    def configure_byok(self):
        self.store.save_settings(
            {
                "mode": "byok",
                "base_url": "https://example.test/v1",
                "model_name": "gpt-test",
                "timeout_seconds": "10",
                "max_output_tokens": "200",
                "daily_limit": "20",
            },
            api_key="sk-test-secret",
        )

    def test_landing_workbench_and_health(self):
        status, _, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Memory Grove", body)
        status, _, body = self.request("GET", "/app")
        self.assertEqual(status, 200)
        self.assertIn("记忆不是库存", body)
        status, _, body = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["version"], "0.2.3")

    def test_create_list_and_detail(self):
        rid = self.create("客户B", "喜欢电话", "12 月访谈")
        status, _, body = self.request("GET", f"/app/memories/{rid}")
        self.assertEqual(status, 200)
        self.assertIn("客户B", body)
        self.assertIn("四项 AI 能力", body)
        status, _, body = self.request("GET", "/app/memories")
        self.assertIn("喜欢电话", body)
        self.assertEqual(self.store.get(rid)["result"]["status"], "active")

    def attach_review(self, rid):
        item = self.store.get(rid)
        version = int(item["version"])
        result = {
            **item["result"],
            "review_state": "model_reviewed",
            "model_review": {
                "bound_version": version + 1,
                "context_digest": domain.context_digest(self.store.context_records()),
                "updated_at": "2026-12-09T00:00:00+00:00",
                "entries": {
                    "judge": {"run_id": "j", "model": "synthetic", "created_at": "t", "output": {"verdict": "needs_tuning", "risk": "medium", "findings": [], "next_action": "处理"}},
                    "generate": {"run_id": "g", "model": "synthetic", "created_at": "t", "output": {"title": "方案", "body": "正文", "suggestions": [{"qid": rid, "suggestion": "核对"}]}},
                },
            },
        }
        return self.store.update_result(rid, result, expected_version=version)

    def test_conflict_and_keep_new_supersedes_old(self):
        old = self.create("客户C", "喜欢电话", "旧访谈")
        new = self.create("客户C", "喜欢邮件", "新访谈")
        self.assertEqual(self.store.get(new)["result"]["status"], "conflict")
        status, _, body = self.request("GET", f"/app/memories/{new}")
        self.assertIn("正式模型复核尚未满足", body)
        status, _, _ = self.request("POST", f"/app/memories/{new}/resolve", {"choice": "keep_new"})
        self.assertEqual(status, 400)
        self.attach_review(new)
        status, _, body = self.request("GET", f"/app/memories/{new}")
        self.assertIn("处理这条冲突", body)
        self.assertIn("正式模型复核：当前有效", body)
        status, _, _ = self.request("POST", f"/app/memories/{new}/resolve", {"choice": "keep_new"})
        self.assertEqual(status, 303)
        self.assertEqual(self.store.get(new)["result"]["status"], "active")
        self.assertEqual(self.store.get(old)["result"]["status"], "superseded")

    def test_create_validation_returns_400(self):
        status, _, body = self.request("POST", "/app/memories/create", {"subject": "x", "fact": "y", "source": ""})
        self.assertEqual(status, 400)
        self.assertIn("来源", body)

    def test_local_ai_judge_fails_without_fake_run(self):
        self.store.save_settings(
            {
                "mode": "local",
                "base_url": "https://example.test/v1",
                "model_name": "gpt-test",
                "timeout_seconds": "10",
                "max_output_tokens": "200",
                "daily_limit": "20",
            }
        )
        before_runs = self.store.run_counts()["total"]
        rid = self.create("客户D", "在 Groove 里", "测试")
        status, headers, body = self.request("POST", f"/app/memories/{rid}/ai/judge")
        self.assertEqual(status, 400)
        self.assertIn("模型未配置", body)
        self.assertEqual(self.store.run_counts()["total"], before_runs)

    def test_byok_run_web_adoption_updates_record_and_export(self):
        self.configure_byok()
        rid = self.create("客户F", "待模型复核", "测试")
        item = self.store.get(rid)
        pending = ai.preview(self.store, item, "judge")["pending"]
        run = ai.confirm(
            self.store,
            pending["id"],
            item,
            gateway=FakeGateway(['{"verdict":"usable","risk":"low","confidence":0.9,"findings":[],"missing":[],"next_action":"继续"}']),
        )["run"]
        status, headers, body = self.request(
            "POST",
            f"/app/ai/runs/{run['id']}/adopt",
            {"record_id": rid, "record_version": str(item["version"])},
        )
        self.assertEqual(status, 303, body)
        self.assertIn("模型复核已采纳", unquote(headers["Location"]))
        updated = self.store.get(rid)
        self.assertEqual(updated["result"]["model_review"]["entries"]["judge"]["run_id"], run["id"])
        pending = ai.preview(self.store, updated, "generate")["pending"]
        generated = ai.confirm(
            self.store,
            pending["id"],
            updated,
            gateway=FakeGateway(['{"title":"修订","body":"保留来源更可信的一条","suggestions":[{"qid":"' + rid + '","suggestion":"保留新事实"}]}']),
        )["run"]
        status, headers, body = self.request(
            "POST",
            f"/app/ai/runs/{generated['id']}/adopt",
            {"record_id": rid, "record_version": str(updated["version"])},
        )
        self.assertEqual(status, 303, body)
        status, _, body = self.request("GET", f"/app/memories/{rid}/export")
        data = json.loads(body)
        self.assertTrue(data["boundary"]["model_reviewed"])
        self.assertEqual(sorted(data["boundary"]["model_review_capabilities"]), ["generate", "judge"])

    def test_export_json_contains_boundary_and_context(self):
        rid = self.create("客户E", "在导出里", "测试")
        status, _, body = self.request("GET", f"/app/memories/{rid}/export")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["version"], "0.2.3")
        self.assertEqual(data["record"]["id"], rid)
        self.assertFalse(data["boundary"]["real_model_sent"])
        self.assertFalse(data["boundary"]["model_reviewed"])
        self.assertIn("judge", data["boundary"]["model_review_required_for_conflict"])
        self.assertIn("context", data)

    def test_settings_page_and_save(self):
        status, _, body = self.request("GET", "/app/settings/ai")
        self.assertEqual(status, 200)
        self.assertIn("模型设置", body)
        status, _, _ = self.request(
            "POST",
            "/app/settings/ai",
            {
                "mode": "byok",
                "base_url": "https://example.test/v1",
                "model_name": "gpt-test",
                "timeout_seconds": "10",
                "max_output_tokens": "200",
                "daily_limit": "5",
                "api_key": "sk-test-secret",
            },
        )
        self.assertEqual(status, 303)
        settings = self.store.get_settings()
        self.assertEqual(settings["mode"], "byok")
        self.assertTrue(settings["api_key_saved"])

    def test_missing_memory_and_unknown_path_are_404(self):
        status, _, _ = self.request("GET", "/app/memories/ffffffffffff")
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", "/nothing")
        self.assertEqual(status, 404)

    def test_help_page_states_boundary(self):
        status, _, body = self.request("GET", "/help")
        self.assertEqual(status, 200)
        self.assertIn("不做完整 WCAG 审计", body)


if __name__ == "__main__":
    unittest.main()
