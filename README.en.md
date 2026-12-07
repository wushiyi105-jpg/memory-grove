# Memory Grove

Long-term memory with sources, expiry and conflict-aware revisions.

Current 0.2.0 slice: memory states, source/expiry/lineage checks, four AI capabilities (judge, explain, generate, observe), local rules or user-supplied OpenAI-compatible BYOK with preview and per-request confirmation, encrypted key storage, SQLite migrations, multi-page UI, responsive layouts and keyboard flow.

Run `python -m app.cli serve --port 8080` after `python -m pip install -e ".[dev]"`. Tests: `python -m pytest tests -q`.

Boundary: no multi-user auth, no source authenticity verification, no full WCAG audit, and no real model/key in automated tests. 0.2.0 self-check is not Codex approval.

Author: Shiyi · GitHub @wushiyi105-jpg · 18384198104
