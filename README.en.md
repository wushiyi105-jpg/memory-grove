# Memory Grove

Long-term memory with sources, expiry and conflict-aware revisions.

Current 0.2.2 slice: multi-record conflict state, atomic create/replace/resolve/retract in one transaction, subject-scoped observation tools, four AI capabilities (judge, explain, generate, observe), local rules or user-supplied OpenAI-compatible BYOK with preview and per-request confirmation, encrypted key storage, whole-memory-set confirmation binding without the UI 500-row truncation, SQLite v1→v5 migrations, multi-page UI, responsive layouts and keyboard flow.

Run `python -m app.cli serve --port 8080` after `python -m pip install -e ".[dev]"`. Tests: `python -m pytest tests -q`.

Boundary: no multi-user auth, no source authenticity verification, no full WCAG audit, and no real model/key in automated tests. 0.2.2 self-check is not Codex approval.

Author: Shiyi · GitHub @wushiyi105-jpg · 18384198104
