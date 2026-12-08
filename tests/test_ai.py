import json
import tempfile
import unittest
from pathlib import Path

from app import ai, domain
from app.model import ModelResult
from app.store import Store


class FakeGateway:
    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = []

    def complete(self, *, base_url, api_key, model, messages, max_tokens, timeout):
        self.calls.append({"base_url": base_url, "api_key": api_key, "model": model, "messages": messages})
        content = self.contents.pop(0) if self.contents else '{"action":"finish","args":{},"reason":"done"}'
        return ModelResult(content=content, input_tokens=10, output_tokens=5, latency_ms=7)


class BranchingGateway:
    """Choose the next tool from the last tool result, not a scripted queue."""

    def __init__(self):
        self.calls = []

    def complete(self, *, base_url, api_key, model, messages, max_tokens, timeout):
        self.calls.append({"messages": messages})
        prompt = json.loads(messages[1]["content"])
        history = prompt.get("history", [])
        if not history:
            content = {"action": "list_conflicts", "args": {}, "reason": "scan conflicts"}
        elif history[-1]["tool"] == "list_conflicts":
            if history[-1]["result"]["count"]:
                first = history[-1]["result"]["conflicts"][0]["id"]
                content = {"action": "fact_detail", "args": {"id": first}, "reason": "read one conflict"}
            else:
                content = {"action": "finish", "args": {}, "reason": "no conflicts, finish"}
        else:
            content = {"action": "finish", "args": {}, "reason": "tool result read, finish"}
        return ModelResult(content=json.dumps(content), input_tokens=10, output_tokens=5, latency_ms=7)


class MutatingGateway(BranchingGateway):
    """Change the memory set after the model request but before tool execution."""

    def __init__(self, store, form):
        super().__init__()
        self.store = store
        self.form = form

    def complete(self, *, base_url, api_key, model, messages, max_tokens, timeout):
        result = super().complete(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            timeout=timeout,
        )
        if len(self.calls) == 1:
            self.store.create_memory(self.form)
        return result



class MemoryGroveAITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.tmp.name) / "app.db"))
        payload = {"subject": "客户A", "fact": "偏好邮件", "source": "会议纪要"}
        self.item = self.store.save(domain.KIND, payload, domain.create(payload))

    def tearDown(self):
        self.tmp.cleanup()

    def configure_byok(self, model="gpt-test"):
        self.store.save_settings(
            {
                "mode": "byok",
                "base_url": "https://example.test/v1",
                "model_name": model,
                "timeout_seconds": 10,
                "max_output_tokens": 200,
                "daily_limit": 20,
            },
            api_key="sk-test-secret",
        )

    def seed_filler(self, count, prefix):
        for index in range(count):
            payload = {"subject": f"{prefix}{index}", "fact": f"事实{index}", "source": "填充来源"}
            self.store.save(domain.KIND, payload, domain.create(payload))

    def test_local_preview_fails_without_fake_run(self):
        with self.assertRaisesRegex(ai.AIError, "模型未配置"):
            ai.preview(self.store, self.item, "judge")
        self.assertEqual(self.store.run_counts()["total"], 0)
        self.assertFalse(self.store.list_pending(self.item["id"]))

    def test_local_observe_also_fails_without_fake_run(self):
        with self.assertRaisesRegex(ai.AIError, "模型未配置"):
            ai.preview(self.store, self.item, "observe")
        self.assertEqual(self.store.run_counts()["total"], 0)

    def test_byok_preview_creates_pending_without_network(self):
        self.configure_byok()
        outcome = ai.preview(self.store, self.item, "explain")
        self.assertEqual(outcome["kind"], "pending")
        self.assertEqual(outcome["pending"]["status"], "pending")
        self.assertEqual(self.store.run_counts()["total"], 0)

    def test_confirm_judge_writes_run_and_does_not_require_real_network(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        fake = FakeGateway(['{"verdict":"usable","risk":"low","confidence":0.9,"findings":[],"missing":[],"next_action":"继续"}'])
        outcome = ai.confirm(self.store, pending["id"], self.item, gateway=fake)
        self.assertEqual(outcome["kind"], "run")
        self.assertEqual(outcome["run"]["output"]["verdict"], "usable")
        self.assertEqual(fake.calls[0]["api_key"], "sk-test-secret")
        self.assertEqual(self.store.run_counts(), {"local": 0, "byok": 1, "total": 1})

    def test_adopted_byok_judge_becomes_formal_review(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        fake = FakeGateway(['{"verdict":"usable","risk":"low","confidence":0.9,"findings":[],"missing":[],"next_action":"继续"}'])
        run = ai.confirm(self.store, pending["id"], self.item, gateway=fake)["run"]
        updated = self.store.adopt_model_run(self.item["id"], run["id"], expected_version=self.item["version"])
        pack = updated["result"]["model_review"]
        self.assertEqual(pack["bound_version"], updated["version"])
        self.assertEqual(pack["entries"]["judge"]["run_id"], run["id"])
        self.assertEqual(updated["result"]["review_state"], "model_reviewed")

    def test_adoption_rejects_legacy_local_run_and_stale_run(self):
        local_run = self.store.save_run(
            self.item["id"],
            "judge",
            {},
            {"verdict": "usable", "risk": "low", "findings": [], "next_action": "继续"},
            provider="local",
            model="local",
        )
        with self.assertRaisesRegex(ValueError, "本地规则"):
            self.store.adopt_model_run(self.item["id"], local_run["id"], expected_version=self.item["version"])

        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        run = ai.confirm(
            self.store,
            pending["id"],
            self.item,
            gateway=FakeGateway(['{"verdict":"usable","risk":"low","confidence":0.9,"findings":[],"missing":[],"next_action":"继续"}']),
        )["run"]
        self.store.create_memory({"subject": "客户Z", "fact": "新事实", "source": "新来源"})
        with self.assertRaisesRegex(ValueError, "旧版|不能采纳"):
            self.store.adopt_model_run(self.item["id"], run["id"], expected_version=self.item["version"])

    def test_observe_chain_uses_tool_results_and_atomic_next_pending(self):
        old_payload = {"subject": "客户A", "fact": "偏好电话", "source": "旧纪要"}
        old = self.store.create_memory(old_payload)
        conflict_payload = {"subject": "客户A", "fact": "偏好邮件", "source": "新纪要"}
        conflict = self.store.create_memory(conflict_payload)
        self.assertEqual(conflict["result"]["status"], "conflict")
        self.configure_byok()
        pending = ai.preview(self.store, conflict, "observe")["pending"]
        fake = FakeGateway(
            [
                '{"action":"list_conflicts","args":{},"reason":"scan"}',
                '{"action":"fact_detail","args":{"id":"' + old["id"] + '"},"reason":"detail"}',
                '{"action":"source_policy","args":{},"reason":"policy"}',
                '{"action":"finish","args":{},"reason":"done"}',
            ]
        )
        outcome = ai.confirm(self.store, pending["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "pending")
        self.assertEqual(outcome["step"], 1)
        outcome = ai.confirm(self.store, outcome["pending"]["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "pending")
        outcome = ai.confirm(self.store, outcome["pending"]["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "pending")
        outcome = ai.confirm(self.store, outcome["pending"]["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "run")
        steps = outcome["run"]["output"]["steps"]
        self.assertEqual([step["tool"] for step in steps], ["list_conflicts", "fact_detail", "source_policy", "finish"])
        self.assertEqual(steps[1]["args"]["id"], old["id"])

    def _run_observe(self, item, gateway):
        pending = ai.preview(self.store, item, "observe")["pending"]
        outcome = {"kind": "pending", "pending": pending}
        for _ in range(4):
            outcome = ai.confirm(self.store, outcome["pending"]["id"], item, gateway=gateway)
            if outcome["kind"] == "run":
                return outcome["run"]
        raise AssertionError("observe did not finish within four confirmations")

    def test_observe_branches_follow_actual_tool_results(self):
        self.configure_byok()
        old = self.store.create_memory({"subject": "分支客户A", "fact": "偏好电话", "source": "旧纪要"})
        conflict = self.store.create_memory({"subject": "分支客户A", "fact": "偏好邮件", "source": "新纪要"})
        clean = self.store.create_memory({"subject": "分支客户B", "fact": "偏好邮件", "source": "新纪要"})
        conflict_gateway = BranchingGateway()
        conflict_run = self._run_observe(conflict, conflict_gateway)
        clean_gateway = BranchingGateway()
        clean_run = self._run_observe(clean, clean_gateway)
        conflict_tools = [step["tool"] for step in conflict_run["output"]["steps"]]
        clean_tools = [step["tool"] for step in clean_run["output"]["steps"]]
        self.assertEqual(conflict_tools, ["list_conflicts", "fact_detail", "finish"])
        self.assertEqual(clean_tools, ["list_conflicts", "finish"])
        self.assertIn(conflict_run["output"]["steps"][1]["args"]["id"], {old["id"], conflict["id"]})
        self.assertEqual(len(conflict_gateway.calls), 3)
        self.assertEqual(len(clean_gateway.calls), 2)
        conflict_second = json.loads(conflict_gateway.calls[1]["messages"][1]["content"])
        conflict_third = json.loads(conflict_gateway.calls[2]["messages"][1]["content"])
        clean_second = json.loads(clean_gateway.calls[1]["messages"][1]["content"])
        self.assertEqual(conflict_second["history"][-1]["tool"], "list_conflicts")
        self.assertEqual(conflict_second["history"][-1]["result"]["count"], 2)
        self.assertEqual(conflict_third["history"][-1]["tool"], "fact_detail")
        self.assertEqual(clean_second["history"][-1]["result"]["count"], 0)

    def test_observe_pending_rejects_change_to_whole_memory_set(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "observe")["pending"]
        self.store.create_memory({"subject": "客户B", "fact": "新主题", "source": "新来源"})
        with self.assertRaisesRegex(ValueError, "作废"):
            ai.confirm(self.store, pending["id"], self.item, gateway=BranchingGateway())
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "stale")

    def test_context_preview_observation_and_claim_share_full_501_record_scope(self):
        self.configure_byok()
        self.seed_filler(498, "边界填充")  # setUp already inserted one memory
        old = self.store.create_memory({"subject": "边界客户", "fact": "旧事实", "source": "旧来源"})
        target = self.store.create_memory({"subject": "边界客户", "fact": "新事实", "source": "新来源"})
        self.assertEqual(len(self.store.context_records()), 501)
        self.assertEqual(len(self.store.list(domain.KIND, limit=500)), 500)
        self.assertEqual(target["result"]["conflict_ids"], [old["id"]])

        pending = ai.preview(self.store, target, "observe")["pending"]
        preview_prompt = json.loads(pending["messages"][1]["content"])
        self.assertEqual(preview_prompt["context"]["memory"]["total"], 501)
        self.assertEqual(pending["context_digest"], self.store.context_digest())

        outcome = ai.confirm(self.store, pending["id"], target, gateway=BranchingGateway())
        self.assertEqual(outcome["kind"], "pending")
        next_prompt = json.loads(outcome["pending"]["messages"][1]["content"])
        self.assertEqual(next_prompt["context"]["memory"]["total"], 501)
        self.assertEqual(next_prompt["history"][-1]["tool"], "list_conflicts")
        self.assertEqual(next_prompt["history"][-1]["result"]["count"], 2)

        ui_ids = {item["id"] for item in self.store.list(domain.KIND, limit=500)}
        overflow = next(item for item in self.store.context_records() if item["id"] not in ui_ids)
        self.store.update_result(
            overflow["id"],
            {**overflow["result"], "memo": "摘要范围外变更"},
            expected_version=int(overflow["version"]),
        )
        with self.assertRaisesRegex(ValueError, "作废"):
            ai.confirm(self.store, outcome["pending"]["id"], target, gateway=BranchingGateway())
        self.assertEqual(self.store.get_pending(outcome["pending"]["id"])["status"], "stale")

    def test_memory_change_during_model_call_blocks_tool_execution(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "observe")["pending"]
        gateway = MutatingGateway(
            self.store,
            {"subject": "并发客户", "fact": "并发事实", "source": "并发来源"},
        )
        with self.assertRaisesRegex(ValueError, "记忆集.*变化"):
            ai.confirm(self.store, pending["id"], self.item, gateway=gateway)
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "failed")
        self.assertEqual(self.store.run_counts()["total"], 0)
        self.assertEqual(len(gateway.calls), 1)

    def test_completed_pending_recover_does_not_call_model_again(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        fake = FakeGateway(['{"verdict":"usable","risk":"low","confidence":0.9,"findings":[],"missing":[],"next_action":"继续"}'])
        first = ai.confirm(self.store, pending["id"], self.item, gateway=fake)
        calls = len(fake.calls)
        recovered = ai.confirm(self.store, pending["id"], self.item, gateway=fake)
        self.assertEqual(recovered["kind"], "run")
        self.assertEqual(recovered["run"]["id"], first["run"]["id"])
        self.assertEqual(len(fake.calls), calls)

    def test_config_change_after_pending_prevents_send(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        self.configure_byok(model="gpt-changed")
        with self.assertRaisesRegex(ValueError, "作废"):
            ai.confirm(self.store, pending["id"], self.item, gateway=FakeGateway([]))
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "stale")

    def test_parse_output_rejects_unknown_observe_tool(self):
        with self.assertRaisesRegex(ai.AIError, "未登记工具"):
            ai.parse_output("observe", '{"action":"delete_all","args":{}}')
        with self.assertRaisesRegex(ai.AIError, "JSON"):
            ai.parse_output("judge", "not json")

    def test_parse_output_rejects_empty_formal_outputs(self):
        with self.assertRaisesRegex(ai.AIError, "不能为空"):
            ai.parse_output("generate", '{"title":"t","body":"b","suggestions":[]}')
        with self.assertRaisesRegex(ai.AIError, "缺少标题或正文"):
            ai.parse_output("explain", '{"title":"","body":""}')

    def test_preview_requires_memory_kind(self):
        with self.assertRaisesRegex(ValueError, "记忆不存在"):
            ai.preview(self.store, {"id": "x", "kind": "other"}, "judge")


if __name__ == "__main__":
    unittest.main()
