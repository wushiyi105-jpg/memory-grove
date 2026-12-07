import unittest

from app import domain


def record(rid="old123456789", subject="客户A的偏好", fact="偏好电话沟通", status="active", valid_until=""):
    return {
        "id": rid,
        "kind": domain.KIND,
        "payload": {"subject": subject, "fact": fact, "source": "旧来源"},
        "result": {
            "subject": subject,
            "fact": fact,
            "source": "旧来源",
            "status": status,
            "valid_until": valid_until,
            "conflict_with": "",
        },
    }


class MemoryGroveDomainTest(unittest.TestCase):
    def test_creates_active_memory_with_source_and_expiry(self):
        result = domain.create({"subject": "客户A的偏好", "fact": "偏好邮件", "source": "会议纪要", "valid_until": "2999-12-31"})
        self.assertEqual(result["status"], "active")
        self.assertEqual(result["active_fact"], "偏好邮件")
        self.assertTrue(all(check["ok"] for check in result["checks"]))

    def test_detects_conflict(self):
        result = domain.create({"subject": "客户A的偏好", "fact": "偏好邮件", "source": "新来源"}, existing=[record()])
        self.assertEqual(result["status"], "conflict")
        self.assertEqual(result["conflict_with"], "old123456789")
        self.assertFalse(next(check for check in result["checks"] if check["key"] == "conflict")["ok"])

    def test_supersedes_resolves_conflict(self):
        result = domain.create(
            {"subject": "客户A的偏好", "fact": "偏好邮件", "source": "新来源", "supersedes_id": "old123456789"},
            existing=[record()],
        )
        self.assertEqual(result["status"], "active")
        self.assertEqual(result["supersedes_id"], "old123456789")
        self.assertEqual(result["conflict_with"], "")

    def test_expired_memory_is_not_active(self):
        result = domain.create({"subject": "旧地址", "fact": "A 地址", "source": "档案", "valid_until": "2000-01-01"})
        self.assertEqual(result["status"], "expired")
        self.assertEqual(result["active_fact"], "")

    def test_act_keep_old_marks_current_superseded(self):
        current = {"id": "new123456789", "result": domain.create({"subject": "s", "fact": "new", "source": "src"}, existing=[record(subject="s", fact="old")])}
        result = domain.act(current, "resolve", {"choice": "keep_old"})
        self.assertEqual(result["status"], "superseded")
        self.assertEqual(result["active_fact"], "")
        self.assertTrue(next(check for check in result["checks"] if check["key"] == "conflict")["ok"])

    def test_act_keep_new_clears_conflict(self):
        current = {"id": "new123456789", "result": domain.create({"subject": "s", "fact": "new", "source": "src"}, existing=[record(subject="s", fact="old")])}
        result = domain.act(current, "resolve", {"choice": "keep_new"})
        self.assertEqual(result["status"], "active")
        self.assertEqual(result["conflict_with"], "")

    def test_act_retract_marks_superseded(self):
        current = {"id": "new123456789", "result": domain.create({"subject": "s", "fact": "new", "source": "src"}, existing=[record(subject="s", fact="old")])}
        result = domain.act(current, "resolve", {"choice": "retract"})
        self.assertEqual(result["status"], "superseded")

    def test_rejects_missing_source_and_bad_date(self):
        with self.assertRaisesRegex(ValueError, "来源"):
            domain.create({"subject": "s", "fact": "f", "source": ""})
        with self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
            domain.create({"subject": "s", "fact": "f", "source": "src", "valid_until": "2026/01/01"})

    def test_rejects_unknown_or_cross_subject_supersede(self):
        with self.assertRaisesRegex(ValueError, "不存在"):
            domain.create({"subject": "s", "fact": "f", "source": "src", "supersedes_id": "missing"}, existing=[])
        with self.assertRaisesRegex(ValueError, "同一记忆主题"):
            domain.create(
                {"subject": "s", "fact": "f", "source": "src", "supersedes_id": "old123456789"},
                existing=[record(subject="other")],
            )

    def test_context_counts_conflicts_and_expired(self):
        records = [
            record(rid="a1234567890", subject="a", fact="1"),
            record(rid="b1234567890", subject="a", fact="2", status="conflict"),
            record(rid="c1234567890", subject="c", fact="3", status="expired"),
            record(rid="d1234567890", subject="d", fact="4", status="superseded"),
        ]
        context = domain.memory_context(records)
        self.assertEqual(context["total"], 4)
        self.assertEqual(context["active"], 1)
        self.assertEqual(context["conflicts"], 1)
        self.assertEqual(context["expired"], 1)
        self.assertEqual(context["superseded"], 1)

    def test_local_judge_generate_and_explain(self):
        records = [record(rid="a1234567890", subject="a"), record(rid="b1234567890", subject="a", fact="2", status="conflict")]
        judge = domain.local_output("judge", records[0], records)
        self.assertEqual(judge["verdict"], "needs_tuning")
        self.assertEqual(judge["risk"], "medium")
        self.assertTrue(judge["findings"])
        explain = domain.local_output("explain", records[0], records)
        self.assertIn("冲突", explain["body"])
        self.assertIn("b1234567890", explain["citations"])
        generate = domain.local_output("generate", records[0], records)
        self.assertTrue(generate["editable"])
        self.assertTrue(generate["suggestions"])

    def test_local_observe_has_real_tool_steps(self):
        records = [record(rid="a1234567890", subject="a"), record(rid="b1234567890", subject="a", fact="2", status="conflict")]
        output = domain.local_observe(records)
        self.assertEqual(output["branch"], "conflicts")
        self.assertEqual([step["tool"] for step in output["steps"]], ["list_conflicts", "fact_detail", "source_policy", "finish"])
        self.assertEqual(output["steps"][1]["args"]["id"], "b1234567890")

    def test_tool_errors_and_snapshot_digest(self):
        records = [record()]
        with self.assertRaisesRegex(ValueError, "需要记忆 ID"):
            domain.run_tool(records, "fact_detail", {})
        with self.assertRaisesRegex(ValueError, "未登记"):
            domain.run_tool(records, "delete_all", {})
        self.assertEqual(domain.digest(domain.snapshot(records[0]["result"])), domain.digest(domain.snapshot(records[0]["result"])))

    def test_demo_returns_created_and_action(self):
        result = domain.demo()
        self.assertEqual(result["created"]["status"], "active")
        self.assertEqual(result["action"]["status"], "active")


if __name__ == "__main__":
    unittest.main()
