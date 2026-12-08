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

    def test_keeps_all_unresolved_conflicts_when_creating_with_target(self):
        a = record(rid="a1234567890", subject="a", fact="1")
        b = record(rid="b1234567890", subject="a", fact="2")
        c = record(rid="c1234567890", subject="a", fact="3")
        all_three = domain.create({"subject": "a", "fact": "4", "source": "s"}, existing=[a, b, c])
        self.assertEqual(all_three["status"], "conflict")
        self.assertEqual(all_three["conflict_ids"], ["a1234567890", "b1234567890", "c1234567890"])
        replaced_one = domain.create(
            {"subject": "a", "fact": "4", "source": "s", "supersedes_id": "a1234567890"},
            existing=[a, b, c],
        )
        self.assertEqual(replaced_one["status"], "conflict")
        self.assertEqual(replaced_one["conflict_ids"], ["b1234567890", "c1234567890"])
        self.assertNotEqual(replaced_one["conflict_with"], "")

    def test_act_keeps_remaining_conflicts_and_requires_target(self):
        current = {
            "id": "n1234567890",
            "result": domain.create(
                {"subject": "a", "fact": "4", "source": "s"},
                existing=[record(rid="a1234567890", subject="a", fact="1"), record(rid="b1234567890", subject="a", fact="2")],
            ),
        }
        with self.assertRaisesRegex(ValueError, "多个冲突对象"):
            domain.act(current, "resolve", {"choice": "keep_new"})
        result = domain.act(current, "resolve", {"choice": "keep_new", "target_id": "a1234567890"})
        self.assertEqual(result["status"], "conflict")
        self.assertEqual(result["conflict_ids"], ["b1234567890"])

    def test_expired_and_superseded_records_do_not_create_conflicts(self):
        expired = record(rid="a1234567890", subject="a", fact="1", status="expired", valid_until="2000-01-01")
        superseded = record(rid="b1234567890", subject="a", fact="2", status="superseded")
        result = domain.create({"subject": "a", "fact": "3", "source": "s"}, existing=[expired, superseded])
        self.assertEqual(result["status"], "active")
        self.assertEqual(result["conflict_ids"], [])

    def test_substantive_model_output_rejects_empty_and_invalid_evidence(self):
        self.assertTrue(domain.substantive_model_output("judge", {"verdict": "usable", "risk": "low", "findings": [], "next_action": "继续"}))
        self.assertFalse(domain.substantive_model_output("judge", {"verdict": "usable", "risk": "low", "findings": [], "next_action": ""}))
        self.assertFalse(domain.substantive_model_output("explain", {"title": "", "body": "有正文"}))
        self.assertFalse(domain.substantive_model_output("generate", {"title": "方案", "body": "正文", "suggestions": []}, valid_ids=["a1234567890"]))
        self.assertFalse(domain.substantive_model_output("generate", {"title": "方案", "body": "正文", "suggestions": [{"qid": "missing", "suggestion": "改"}]}, valid_ids=["a1234567890"]))
        self.assertFalse(domain.substantive_model_output("observe", {"summary": "", "steps": []}))

    def test_adopted_model_review_binds_version_and_required_capabilities(self):
        result = record(rid="a1234567890", subject="a", fact="1", status="conflict")
        result["model_review"] = {
            "bound_version": 1,
            "context_digest": "ctx",
            "entries": {
                "judge": {"run_id": "j", "model": "m", "created_at": "t", "output": {"verdict": "usable", "risk": "low", "next_action": "继续"}},
                "generate": {"run_id": "g", "model": "m", "created_at": "t", "output": {"title": "t", "body": "b", "suggestions": [{"qid": "a1234567890", "suggestion": "s"}]}},
            },
        }
        result["review_state"] = "model_reviewed"
        domain.assert_model_review_current(result, record_version=1, context_digest="ctx")
        with self.assertRaisesRegex(ValueError, "旧版本"):
            domain.assert_model_review_current(result, record_version=2, context_digest="ctx")
        with self.assertRaisesRegex(ValueError, "记忆集已变化"):
            domain.assert_model_review_current(result, record_version=1, context_digest="other")
        result["model_review"]["entries"].pop("generate")
        with self.assertRaisesRegex(ValueError, "判断与生成"):
            domain.assert_model_review_current(result, record_version=1, context_digest="ctx")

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
