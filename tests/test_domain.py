import unittest
from app import domain


class MemoryGroveTest(unittest.TestCase):
    def test_detects_conflict(self):
        old = {"id": "old", "payload": {"subject": "s", "fact": "old"}, "result": {"status": "active"}}
        result = domain.create({"subject": "s", "fact": "new", "source": "src"}, existing=[old])
        self.assertEqual(result["status"], "conflict")
        self.assertEqual(result["conflict_with"], "old")

    def test_supersedes_resolves_conflict(self):
        old = {"id": "old", "payload": {"subject": "s", "fact": "old"}, "result": {"status": "active"}}
        result = domain.create({"subject": "s", "fact": "new", "source": "src", "supersedes_id": "old"}, existing=[old])
        self.assertEqual(result["status"], "active")
