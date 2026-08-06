# Backend Audit Handoff · DeepSeek via New PI

> **Date**: 2026-08-07  
> **Author**: Previous PI (chat-first refactor 实施者)  
> **Target PI**: New PI launched in new terminal with DeepSeek model  
> **Task**: Audit the Python backend (`console.py`) for the chat-first web refactor

---

## 0. Context (one paragraph)

We just finished a major frontend refactor: `console.js` (5671-line monolith) was split into 6 ES modules (`utils.js`, `sse.js`, `chat.js`, `timeline.js`, `popover.js`, `drawer.js`, `main.js`) and the 5-tab UI was replaced with a single chat view + right drawer (2 tabs). The frontend now uses SSE-driven message rendering, calling specific backend endpoints. **The backend (`console.py`) was not deeply audited during the refactor — your task is to do that now.**

## 1. Files to Focus On (in priority order)

| Priority | File | Why |
|----------|------|-----|
| **P0** | `src/advanced_trading_agent/web/console.py` | All FastAPI routes + business logic. **~5000+ lines.** |
| P1 | `src/advanced_trading_agent/roundtable/` (esp. `*_autogen.py`) | SSE event producers — frontend consumes these |
| P1 | `src/advanced_trading_agent/data_prep_agent.py` | New ReAct agent (ADR-0019) — was added recently |
| P2 | `src/advanced_trading_agent/web/static/main.js` | Frontend entry point — shows which endpoints are called + expected shapes |
| P2 | `src/advanced_trading_agent/web/static/timeline.js` | Renders SSE events into DOM — shows expected payload fields |
| P2 | `scripts/audit_frontend_backend_contract.py` | Existing audit script — shows which endpoints exist in Python vs called by JS |
| P3 | `src/advanced_trading_agent/agents/specs.py` | Agent specs — reference for expected event types |
| P3 | `src/advanced_trading_agent/risk/hard_risk.py` | Hard risk — DO NOT MODIFY (safety core per AGENTS.md §3.1) |

## 2. Specific Audit Tasks

### Task A: Verify SSE event schema

**Context**: `main.js` handles these SSE event types from `connectSSE()`:

```js
// from main.js — see onSSEEvent() function
case 'conversation_started':  // initial header
case 'agent_evidence':         // role node
case 'moderator_question':    // ❓ follow-up
case 'round_divider':         // ROUND 1/2 separator
case 'verdict':               // VERDICT climax card
case 'final_reply':            // 3-callout final
case 'error':                  // error callout
```

**Audit questions**:
1. For each of the 7 event types, what are the **exact** JSON fields?
2. Are these fields **documented** anywhere (Pydantic models, schema files)?
3. Do the **frontend renderer functions** (in `timeline.js`) access the same field names? (e.g., does `renderRoleNode` read `role`/`stance`/`summary`/`sources`/`conf`/`ts`?)
4. Are there any **mismatches** between backend emits and frontend reads?

**Files to look at**:
- `src/advanced_trading_agent/roundtable/*_autogen.py` (event producers)
- `src/advanced_trading_agent/web/static/timeline.js` (event consumers)
- `src/advanced_trading_agent/agents/specs.py` (agent contracts)

### Task B: Verify HTTP endpoint shapes

**Context**: `scripts/audit_frontend_backend_contract.py` showed 4 matched endpoints:

```
POST /api/v1/roundtable/run    ← sendMessage() in main.js
GET  /api/v1/roundtable/stream  ← connectSSE() in main.js
GET  /api/v1/data/health        ← loadDrawerContent() data pane
GET  /api/v1/system/llm-config  ← loadDrawerContent() LLM pane
```

**Audit questions**:
1. For each endpoint, what's the **request schema** (body for POST)?
2. For each, what's the **response schema** (full nested shape)?
3. Are there **Pydantic models** that document these? Or are responses raw `dict`/`json` returns?
4. Look for **response shape drift** — if the response is wrapped in `{ok, data, meta}` vs `{data: {...}}` vs raw object.

**Specific files**:
- `src/advanced_trading_agent/web/console.py` lines 3525-3540 (`/api/v1/system/status` and `/api/v1/system/llm-config`)
- The response wrapper code (search for `def response_wrapper` or similar)

### Task C: Find unsafe patterns

Look for these specific code-smell patterns in `console.py`:

1. **No type validation on user input** — search for endpoints that accept `request.json()` without Pydantic validation
2. **Direct dict access without `.get()`** — search for patterns like `data["field"]` instead of `data.get("field", default)`
3. **SSE without proper flush** — look for `StreamingResponse` usage, check if `await` is used correctly
4. **Missing rate limits** — check `/api/v1/roundtable/run` and other chat endpoints
5. **SSRF risk** — check if any endpoint accepts URLs to fetch (e.g., for news/ETF data)
6. **Hardcoded secrets** — grep for any API keys in source (the new `/api/v1/system/llm-config` should mask them)
7. **Path traversal** — check any file-serving endpoints
8. **CORS misconfiguration** — check the CORSMiddleware setup

### Task D: Test coverage gaps

1. How many `console.py` endpoints have a corresponding test in `tests/`?
2. Are there integration tests for the full chat → SSE → render flow?
3. Are Pydantic models tested (if they exist)?
4. What's the current pytest coverage %? Run: `.venv/Scripts/python.exe -m pytest --cov=src/advanced_trading_agent/web/console --cov-report=term-missing`

### Task E: Performance check

1. The SSE stream from `/api/v1/roundtable/stream` — is it a generator or bufferred? Search for `async def` with `yield` vs `return`.
2. Are there any N+1 queries in the evidence-stream logic?
3. The data prep agent uses 4 tools — are they cached or re-fetched on every request?
4. Check the cost of LLM calls per SSE event — how many tokens per message?

## 3. Commands to Run

```bash
# 1. Run existing test suite + coverage
cd "C:/Users/Administrator/Desktop/trading agent/advanced_trading_agent"
.venv/Scripts/python.exe -m pytest tests/ -m "not live and not network" --cov=src/advanced_trading_agent/web/console --cov-report=term-missing

# 2. Run the existing frontend↔backend contract audit
.venv/Scripts/python.exe scripts/audit_frontend_backend_contract.py

# 3. Check for common security issues
grep -nE "request\.json|json\.loads" src/advanced_trading_agent/web/console.py | head -20
grep -nE "StreamingResponse|EventSourceResponse" src/advanced_trading_agent/web/console.py | head

# 4. List all endpoints with their decorators
grep -nE "@app\.(get|post|put|delete)" src/advanced_trading_agent/web/console.py | head -30

# 5. Check for type annotations
grep -c "def " src/advanced_trading_agent/web/console.py
grep -c " -> " src/advanced_trading_agent/web/console.py  # count type hints
```

## 4. Expected Output Format

Produce a Markdown report at `docs/handoff/2026-08-07-deepseek-audit-report.md` with these sections:

```markdown
# Backend Audit Report · 2026-08-07

> Auditor: DeepSeek via PI  
> Scope: console.py + roundtable + data_prep_agent

## 1. Executive Summary
- N critical issues
- N warnings
- N suggestions
- Test coverage: X%

## 2. Critical Issues (must fix)
- [P0-N] Description, file:line, suggested fix, code snippet

## 3. SSE Event Schema Findings
- [event-type] field-drift between backend and frontend

## 4. Endpoint Contract Findings
- [endpoint] field mismatch

## 5. Security Findings
- [category] description, file:line, fix

## 6. Performance Findings
- [issue] description, fix

## 7. Test Coverage Gaps
- [area] missing tests, what to add

## 8. Recommendations (priority order)
1. [P0] action
2. [P1] action
...

## Appendix A: Full endpoint table
| Method | Path | Auth | Rate limit | Test coverage | Notes |
|--------|------|------|------------|---------------|-------|
```

## 5. Boundaries (DO NOT touch)

- ❌ **`src/advanced_trading_agent/risk/hard_risk.py`** — hard risk is safety core, see AGENTS.md §3.1
- ❌ Don't change API paths (`/api/v1/*` is part of the contract)
- ❌ Don't remove or rename existing tests (add new ones if needed)
- ❌ Don't commit `console.legacy.js` or `base.legacy.html` changes (those are archived)

## 6. Reference Docs

- `docs/superpowers/specs/2026-08-06-ui-redesign-chat-first.md` — what the frontend expects
- `docs/superpowers/plans/2026-08-06-ui-redesign-chat-first.md` — frontend refactor plan
- `docs/issues/2026-08-06-chat-first-regression.md` — what was fixed during refactor
- `harness/AGENT_CONTEXT.md` — project context (5 min read)
- `AGENTS.md` — contribution rules

## 7. Quick Start

```bash
# Read context (15 min)
cat harness/AGENT_CONTEXT.md | head -50
cat docs/superpowers/specs/2026-08-06-ui-redesign-chat-first.md
cat docs/issues/2026-08-06-chat-first-regression.md

# Read the main file (don't need to read all 5000+ lines, use grep)
wc -l src/advanced_trading_agent/web/console.py
grep -nE "^@app\." src/advanced_trading_agent/web/console.py | head -30

# Look at how SSE events are produced (find streaming responses)
grep -nE "StreamingResponse|EventSourceResponse|yield" src/advanced_trading_agent/web/console.py

# Look at frontend consumer expectations
grep -nE "case '.*':" src/advanced_trading_agent/web/static/main.js | head -20
```

---

**Total estimated time**: 45-90 minutes for a thorough audit  
**Deliverable**: `docs/handoff/2026-08-07-deepseek-audit-report.md`
