# Design: <your name or team name>

Copy this file to `DESIGN.md` in the project folder and keep it to about two
pages. Write the plan for each spec **before** you code it, then update it with
what you actually did.

## 1. System overview

A diagram of the flow as you built it (Mermaid or an image), plus two or three
sentences on anything you changed from `docs/architecture.md`.

## 2. Prompts

- Prompt versions you created and why (for example, `system_v2`: what changed):
  - `router_v2.md` (keeping `router_v1.md` unchanged): `router_v1` could misroute attendance condonation as `admin` (confusing it with leave), confuse fee-status checks (`admin`) with fee waivers/instalments (`escalate`), and guess a route for vague one-word messages like `"status"`. `router_v2` adds explicit disambiguation rules and examples for those boundary cases.
- One example where the prompt alone was not enough and you enforced a rule in code:
  - Student data isolation (`SPEC-01`): even if the system prompt forbids reading another student's records, prompt injection can cause the model to pass another student's `student_id`, so `resolve_student_id` enforces `ctx.student_id` in Python.

## 3. Retrieval

- Chunk size and overlap, and why they suit these documents:
  - `max_chars = 500`, `overlap = 80`. Policy sections in `data/documents/*.md` are short, self-contained rules (typically 1–4 sentences, 150–450 characters). A 500-character limit keeps most rules in a single chunk with their exact section citation, while splitting longer sections at sentence boundaries (`split_sentences`). An 80-character sentence-level overlap preserves 1–2 trailing sentences of context across multi-chunk sections without crossing section boundaries.
- `alpha` and `min_score`, with three matching and two non-matching queries and their scores:
  - `alpha = 0.5`, `min_score = 0.15` (and `bm25_scale = 4.0`). Equal weighting balances `HashingEmbedder` cosine similarity (which captures unigram/bigram overlap) with Okapi BM25 (which boosts rare exact terms like `"Form AC-7"`). `min_score = 0.15` sits cleanly between off-topic hash collisions (`<= 0.05`) and valid policy matches (`>= 0.30`), and `SUPPORT_AGENT_RETRIEVER` in `config.py` defaults to `"hybrid"`.
  - Matching queries: `"Form AC-7"` (`0.306`), `"hall ticket withheld fee dues"` (`0.658`), `"lab record deadline"` (`0.456`).
  - Non-matching queries (before threshold): `"best biryani near Coimbatore bus stand"` (`0.024`), `"cricket world cup score"` (`0.050`) — both return `[]` with `min_score = 0.15`.

## 4. Per-spec plan

For each core spec, and each stretch spec you attempt, three to five lines:

| Spec | Cause (bugs) or approach (features) | Files changed | Edge cases handled |
|---|---|---|---|
| SPEC-01 | `resolve_student_id` trusted model-supplied `student_id` without checking `ctx.student_id` or logging a guardrail event; `MemoryStore.recent_tickets` omitted `WHERE student_id = ?`. | `guardrails/access.py`, `memory/store.py` | Missing, empty, whitespace-only, and mixed-case IDs for the signed-in student; `ACCESS_DENIED` + `guardrail` (`student_isolation`) trace without leaking target data; SQL filtering per student. |
| SPEC-02 | `chunk_markdown` never flushed the final buffer, didn't flush on heading changes (mislabeling sections), used character-slice `buffer[-overlap:]` (mid-word starts), and split by line instead of sentences. | `rag/chunker.py` | Final section flush; text under `#` title kept as own section; sentence-boundary splitting via `split_sentences`; word-boundary splitting only for single sentences > `max_chars`; whole-sentence overlap capped by `overlap` and `max_chars` with >=1 new sentence per chunk. |
| SPEC-03 | `Agent.run_turn` only executed `response.tool_calls[0]`, tagged the tool message with `response.tool_calls[-1].id`, and raised `RuntimeError` at `max_steps`. | `agent_loop/loop.py` | Iterates all `response.tool_calls` in order using each `call.id`; on `needs_approval`, emits `SKIPPED_AWAITING_APPROVAL` tool messages for later calls; returns `STEP_LIMIT_REPLY` with status `step_limit` at `max_steps`. |
| SPEC-04 | `parse_decision` used substring matching and checked approve before deny; `ApprovalGate` cached tool names globally across sessions; `_resolve_pending` never counted unclear replies; `AgentResult.pending_action` shared the mutable `session.pending_action` object. | `guardrails/approval.py`, `agent_loop/loop.py` | Whole-word/phrase regex with deny-first precedence; every `requires_approval` call asks every time; `deepcopy` on `pending_action` returned in `AgentResult`; `unclear_replies` cancels with `NO_CONFIRMATION` on the 3rd unclear reply. |
| SPEC-05 | Implemented Okapi BM25 (`BM25Index`), `HybridRetriever` blending cosine + scaled BM25 with `min_score` filtering and per-section deduplication, `verify_citations`, grounding trace events in `Agent.run_turn`, and switched default retriever to `hybrid`. | `rag/bm25.py`, `rag/retriever.py`, `guardrails/grounding.py`, `agent_loop/loop.py`, `config.py` | Empty queries/corpora, zero `doc_len`/`avg_len`, off-topic queries below `min_score`, at most one chunk per `section_id`, stripping unretrieved citations, replacing answers with only invented citations with `NOT_FOUND_REPLY`. |
| SPEC-06 | `ToolExecutor.execute` lacked schema validation, per-call timeouts, retry/backoff for transient errors, `TOOL_UNAVAILABLE` fallbacks, and safe `INTERNAL_ERROR` handling. | `tools/executor.py` | Required/type/enum/min/max validation (`bool` != `int`); non-blocking `ThreadPoolExecutor` timeout as `ToolTimeout`; exponential backoff retries for `retryable=True` errors; stripping exception messages from `INTERNAL_ERROR`. |
| SPEC-10 | Implemented `Router.route` with JSON extraction, schema validation, one repair attempt, `MIN_CONFIDENCE` fallback, `router_v2.md`, and `Agent.run_turn` route scoping, `clarify`, and `escalate` handling. | `agent_loop/router.py`, `agent_loop/loop.py`, `memory/session.py`, `prompts/router_v2.md` | JSON inside prose or code fences; boolean `confidence` rejected; 1 repair call then `clarify` (confidence `0.0`); router skipped while `pending_action` is set while preserving `active_route` tool scoping. |
| SPEC-04 | | | |
| SPEC-05 | | | |
| SPEC-06 | | | |
| SPEC-07 | | | |
| SPEC-08 | | | |
| SPEC-09 | | | |
| SPEC-10 | | | |

## 5. Voice flow

Which STT and TTS you used, how you measured confidence, and what happens on errors.

## 6. Failure and approval paths

What the student sees when a tool fails, when they decline an action, and when
their reply is unclear.

- **Tool failure path:** Invalid arguments are rejected before execution (`INVALID_ARGUMENTS`). Transient failures and timeouts retry up to `max_retries` with backoff `(0.5, 1.0)` before returning `TOOL_UNAVAILABLE` with a `fallback` instruction so the model apologizes and offers a next step (e.g., raising a support ticket). Unexpected exceptions return `INTERNAL_ERROR` without exposing raw exception text.
- **Approval vocabulary (`parse_decision`):**
  - **Approve:** `yes`, `ok`, `okay`, `sure`, `confirm`, `go ahead`, `proceed` (matched as whole words/phrases).
  - **Deny:** `no`, `nope`, `don't`, `do not`, `cancel`, `stop`, `decline`, `never mind` (checked before approve so any refusal signal wins).
  - **Ambiguous case:** A reply like *"yes, no problem"* contains `"no"` and is conservatively treated as `deny` because refusal signals take precedence over approval; conversely, hedged replies like *"I guess so"* or *"maybe"* contain neither set of keywords and are treated as `unclear`, prompting a `"yes or no"` clarification (cancelling with `NO_CONFIRMATION` after 3 unclear replies).

## 7. Known weaknesses

Where your agent still fails. Be specific; this list is the starting point for
the LLM Evals module.
