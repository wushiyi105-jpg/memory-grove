# Memory Grove

Long-term memory with sources, expiry and conflict-aware revisions.

Current 0.2.3 slice: multi-record conflict state, atomic create/replace/resolve/retract in one transaction, subject-scoped observation tools, four AI capabilities (judge, explain, generate, observe), explicit adopted model review bound to record version and the whole-memory digest, conflict resolution gated by current judge and generate reviews, user-supplied OpenAI-compatible BYOK with preview and per-request confirmation, encrypted key storage, whole-memory-set confirmation binding without the UI 500-row truncation, SQLite v1→v5 migrations, multi-page UI, responsive layouts and keyboard flow. Default local mode no longer produces formal AI output and reports model-unavailable instead.

Run `python -m app.cli serve --port 8080` after `python -m pip install -e ".[dev]"`. Tests: `python -m pytest tests -q`.

Boundary: no multi-user auth, no source authenticity verification, no full WCAG audit, and no real model/key in automated tests. 0.2.3 self-check is not Codex approval.

Author: Shiyi · GitHub @wushiyi105-jpg · 18384198104
