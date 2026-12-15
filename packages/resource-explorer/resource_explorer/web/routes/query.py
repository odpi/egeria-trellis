"""Query endpoint — POST a question, get a response."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from resource_explorer import decision_log

router = APIRouter()
log = logging.getLogger(__name__)

# ── session store ──────────────────────────────────────────────────────────────
# Maps session_id → (ConversationAgent, last_used_timestamp)
# Capped at 50 sessions; idle sessions expire after 30 minutes.
_SESSION_TTL = 1800  # seconds
_SESSION_MAX = 50
_sessions: dict[str, tuple] = {}


def _get_or_create_session(session_id: str, resource_slug: str | None,
                            resource_type: str | None = None):
    """Return a ConversationAgent for this session, creating one if needed."""
    from resource_explorer.agents.conversation_agent import ConversationAgent

    now = time.monotonic()

    # Evict expired sessions
    expired = [sid for sid, (_, ts) in _sessions.items() if now - ts > _SESSION_TTL]
    for sid in expired:
        del _sessions[sid]

    # Evict oldest when at capacity
    if len(_sessions) >= _SESSION_MAX and session_id not in _sessions:
        oldest = min(_sessions, key=lambda sid: _sessions[sid][1])
        del _sessions[oldest]

    if session_id not in _sessions:
        agent = ConversationAgent(resource_slug=resource_slug, resource_type=resource_type or "repo")
        # So the compile it runs can be recorded against this session.
        agent.session_id = session_id
        # Hydrate memory from persisted history so context survives restarts
        try:
            from resource_explorer.registry import ProjectRegistry
            turns = ProjectRegistry().load_turns(session_id)
            if turns:
                agent.load_history(turns)
        except Exception:
            pass
        _sessions[session_id] = (agent, now)
    else:
        agent, _ = _sessions[session_id]
        _sessions[session_id] = (agent, now)
        # The scope follows every request, "none" included: a question sent with no resource (a work list open, or
        # nothing selected) was compiled against the resource the session last had (header/chat PR 1).
        agent.resource_slug = resource_slug or None
        if resource_type:
            agent.resource_type = resource_type

    return agent


def _ephemeral_session(resource_slug: str | None, resource_type: str | None = None):
    """A one-request ConversationAgent for a caller that sent no session_id.

    It has every tool the stored sessions have. It is not put in `_sessions` and its turns are not
    persisted: with no session_id there is no conversation to resume, and writing history rows under
    an invented id would leave unreachable rows behind.
    """
    from resource_explorer.agents.conversation_agent import ConversationAgent

    return ConversationAgent(resource_slug=resource_slug, resource_type=resource_type or "repo")


def _persist_turn(
    session_id: str, query: str, response: str, resource_slug: str | None,
    compile_id: str | None = None,
) -> int | None:
    """Both turns of an exchange, each pointing at the compile that shaped the
    answer (None when nothing was compiled — see registry's column comment).
    Returns the assistant row's id, the exchange's identity (a journal entry is
    derived from the stored exchange by this id), or None when nothing was stored."""
    try:
        from resource_explorer.registry import ProjectRegistry
        registry = ProjectRegistry()
        registry.append_turn(session_id, "user", query, resource_slug, compile_id=compile_id)
        return registry.append_turn(session_id, "assistant", response, resource_slug, compile_id=compile_id)
    except Exception:
        return None


def _log_chat_query(turn_log: dict, query: str, intent: str, resource_slug: str | None, response: str,
                    started: float) -> None:
    """The query_log row for one chat turn: the row a vote on this answer scores (MetricsCollector.record_feedback
    finds it by the hash of `query`, the same hash the reply carries), with the chunks retrieval returned.

    Chat has answered through ConversationAgent since abd936f9 (2026-10-19), which, unlike RAGSystem, never wrote
    this row, so from then on a chat vote matched no row and moved no chunk score
    (docs/feedback-closed-loop-design.md §1, step 0). Skipped when the agent fell back to RAGSystem, which writes
    its own. Never fails the turn."""
    if turn_log.get("logged_by_rag"):
        return
    try:
        from resource_explorer.observability.metrics_collector import shared_collector

        shared_collector().record_query(
            query, intent, resource_slug, response or "",
            latency_ms=int((time.monotonic() - started) * 1000),
            chunk_refs=list(turn_log.get("refs") or []),
        )
    except Exception as exc:  # noqa: BLE001 -- a metrics outage must not lose the answer
        log.warning("chat turn not logged to query_log: %s: %s", type(exc).__name__,
                    str(exc).splitlines()[0] if str(exc) else "")


def _compile_id_of(agent) -> str | None:
    compiled = getattr(agent, "_last_compiled", None)
    return getattr(compiled, "compile_id", None) or None


class QueryRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    query: str
    # alias keeps the JSON wire key as `project_slug` while the Python
    # vocabulary moves to `resource_slug`. A Pydantic field name IS the
    # wire key, so this is the one place the identifier rename and the
    # API contract are the same edit. index.html still sends the old
    # key; drop the alias when the wire format moves too.
    resource_slug: str | None = Field(default=None, alias="project_slug")
    database_slug: str | None = None  # NEW: for database-scoped queries
    #: 'repo' | 'database' | 'filesystem' — which resource type `resource_slug`
    #: names. Defaults to "repo" for backward compatibility with callers
    #: (e.g. the classic UI) that don't pass it. Threaded into
    #: ConversationAgent -> compile_context() so a database/filesystem-scoped
    #: chat question pulls that type's own catalog and analyses instead of
    #: always compiling against repo's.
    entity_type: str = "repo"
    #: True when the person has already answered "this question names another
    #: resource": they chose to keep the scoped one. The stream then skips the
    #: names-another-resource check and answers on the scope as asked.
    skip_resource_check: bool = False
    #: Active Perspective chips. Empty means no perspective filter, which is a
    #: real state and not a missing value -- the compile still runs.
    perspectives: list[str] = []
    session_id: str | None = None  # browser-generated UUID for cross-turn memory
    #: The slug of the investigation open on the rail, if any. Only the chat's journal tool reads it ("save this to
    #: the journal" writes to THIS investigation); it never changes how a question is answered.
    investigation: str | None = None
    #: The work list open on the page, if any (header/chat PR 2): the question is answered about the list, and
    #: `project_slug` is ignored. Unknown slug: the route says so and answers nothing.
    work_list_slug: str | None = None


def _work_list_scope(slug: str | None):
    """(scope, error words) for the request's work list: (None, "") when there is none."""
    if not slug:
        return None, ""
    from resource_explorer import work_list_chat

    scope = work_list_chat.list_scope(slug)
    if scope is None:
        return None, f"The work list {slug} was not found, so nothing was asked. Reopen the list and ask again."
    return scope, ""


class QueryResponse(BaseModel):
    response: str
    intent: str
    query_hash: str
    cached: bool = False
    chart: dict | None = None  # Plotly figure JSON when intent warrants a chart
    #: The CompiledContext (text/manifest/derivation) that shaped this answer,
    #: when a session/slug went through ConversationAgent._compiled_evidence.
    #: Same shape as POST /api/context/compile's response body -- one caller
    #: fewer for the frontend to special-case. None when there was no
    #: resource in scope, or the compile itself produced nothing.
    compiled: dict | None = None
    disambiguation_chips: list[dict] | None = None
    #: What the answer was read from when no compile is behind it (BaseExplorerAgent._answered_from), e.g. the
    #: stored dependency list of the resource it is asked on. None otherwise.
    answered_from: dict | None = None
    #: Set when the answer is the journal tool's "Add this turn?" question: the turn it would add, for the pane
    #: to draw [Add] [Not now] against.
    journal_proposal: dict | None = None
    #: The stored exchange this answer is (the assistant row id), for the pane's per-turn journal control; None when
    #: the turn was not stored (no session). `journal_written`: earlier exchanges the chat's journal tool just added.
    exchange_id: int | None = None
    journal_written: list[int] = []
    #: For a question asked on a work list: which members' stored evidence was read and which were not (the answer
    #: is only as wide as what was read). None for a resource or unscoped question.
    work_list: dict | None = None


def _compiled_payload(agent) -> dict | None:
    """Read the CompiledContext ConversationAgent.handle() just computed.

    Fail-soft and narrow: an agent that never ran _compiled_evidence (the
    RAGSystem fallback path, or the EXAMPLES intent's early return) simply
    has no attribute here, same as one that ran it and got nothing back.
    """
    compiled = getattr(agent, "_last_compiled", None)
    if compiled is None:
        return None
    return {"text": compiled.text, "manifest": compiled.manifest, "derivation": compiled.derivation}


class FeedbackRequest(BaseModel):
    query_hash: str
    #: The compile behind the answer being rated, from the done event's
    #: "compile_id" (or compiled.manifest.compile_id). Optional: a rating
    #: without it still lands, it just cannot say whether the evidence or the
    #: model was at fault (context-compilation-design.md §13).
    compile_id: str | None = None
    # +1 positive, 0 neutral/"partially correct", -1 negative -- same
    # convention EA uses (advisor/web/app.py:131-135). record_feedback()
    # scores these as three explicit states, not a sign test -- see
    # metrics_collector.py's record_feedback docstring.
    vote: int
    # The answer being rated, so it can be kept as an `answer` feedback item an admin can read and triage
    # (docs/trellis-feedback-extraction.md §6 step 3, Q4/Q5). With `session_id` + `exchange_id` the question and
    # answer are read from the stored exchange, the caller's own; `question`/`answer` are used only for a turn
    # that was not stored. None of these is required: an older client's vote still reaches query_log.
    session_id: str = ""
    exchange_id: int | None = None
    question: str = ""
    answer: str = ""
    intent: str = ""
    resource_slug: str = ""
    entity_type: str = ""
    #: One per turn, minted by the client: a retried POST is the same vote, not a second one.
    idempotency_key: str = ""


def _pick_chart(query: str, intent: str, resource_slug: str) -> dict | None:
    """Return a Plotly figure as a JSON-serialisable dict, or None."""
    if not resource_slug:
        return None
    if intent not in ("statistical", "health", "comparison"):
        return None
    try:
        from resource_explorer.dashboard import graphs
        q = query.lower()

        if intent == "comparison":
            # Extract slugs from the query for a cross-project stats chart
            from resource_explorer.agents.compare_agent import CompareAgent
            slugs = CompareAgent()._infer_all_project_slugs(query)
            if len(slugs) >= 2:
                fig = graphs.compare_stats_plotly(slugs)
            else:
                return None

        elif intent == "health":
            fig = graphs.health_radar_plotly(resource_slug)

        elif any(w in q for w in ("committer", "contributor", "who commit", "who contribut", "top commit")):
            fig = graphs.top_committers_plotly(resource_slug)
            if fig is None:
                return None  # no data — don't show an empty chart

        elif any(w in q for w in ("star", "popular", "growth")):
            fig = graphs.stars_over_time_plotly(resource_slug)

        elif any(w in q for w in ("language", "breakdown", "written in", "code in")):
            fig = graphs.language_breakdown_plotly(resource_slug)

        elif any(w in q for w in ("week", "weekly", "per week", "week-by-week")):
            fig = graphs.weekly_commits_plotly(resource_slug)

        elif any(w in q for w in ("file", "files", "file type", "file count", "how many file")):
            fig = graphs.file_types_plotly(resource_slug)

        elif any(w in q for w in ("commit", "activity", "history", "how many commit")):
            fig = graphs.commits_over_time_plotly(resource_slug)

        else:
            return None

        return json.loads(fig.to_json())
    except Exception:
        return None


@router.post("/", response_model=QueryResponse)
async def ask(request: QueryRequest) -> QueryResponse:
    """POST a question, get a response.

    ConversationAgent.handle is synchronous, potentially-slow code (LLM calls
    and tool calls, including a Postgres vector_search) — it
    runs off the event loop via asyncio.to_thread, never awaited directly
    on it. Before 2026-09-13 they were called straight from this `async
    def`, which is exactly how a single stuck vector_search connect froze
    every request the :8810 process was serving: this coroutine runs on
    the one uvicorn event-loop thread, and a synchronous call on that
    thread blocks the whole loop, not just this request.
    """
    from resource_explorer.query_processor import QueryProcessor
    intent = QueryProcessor().classify(request.query)
    query_hash = hashlib.sha256(request.query.encode()).hexdigest()[:16]

    scope, scope_error = await asyncio.to_thread(_work_list_scope, request.work_list_slug)
    if scope_error:
        raise HTTPException(status_code=404, detail=scope_error)
    resource_slug = None if scope is not None else request.resource_slug
    if request.session_id:
        agent = _get_or_create_session(request.session_id, resource_slug, request.entity_type)
    else:
        agent = _ephemeral_session(resource_slug, request.entity_type)
    agent.investigation = request.investigation
    started, turn_log = time.monotonic(), {}
    response = await asyncio.to_thread(
        agent.handle, request.query, resource_slug=resource_slug,
        resource_type=request.entity_type, perspectives=request.perspectives, turn_log=turn_log,
        work_list=scope,
    )
    await asyncio.to_thread(_log_chat_query, turn_log, request.query, intent.value, resource_slug,
                            response, started)
    exchange_id = None
    if request.session_id:
        exchange_id = _persist_turn(request.session_id, request.query, response, resource_slug,
                                    compile_id=_compile_id_of(agent))
    compiled = _compiled_payload(agent)

    chart = _pick_chart(request.query, intent.value, resource_slug or "")
    chips = None
    answered_from = getattr(agent, "_answered_from", None)
    if intent.value in ("comparison", "integration") and not answered_from:
        chips = _disambiguation_chips(request.query, resource_slug or request.database_slug)

    return QueryResponse(
        response=response,
        intent=intent.value,
        query_hash=query_hash,
        chart=chart,
        compiled=compiled,
        disambiguation_chips=chips,
        answered_from=answered_from,
        journal_proposal=getattr(agent, "_journal_proposal", None),
        exchange_id=exchange_id,
        journal_written=getattr(agent, "_journal_written", None) or [],
        work_list=getattr(agent, "work_list_read", None),
    )


@router.post("/stream")
async def stream(request: QueryRequest) -> StreamingResponse:
    """
    SSE streaming variant of /api/query/.

    Yields newline-delimited JSON events:
      {"t":"chunk","v":"<text>"}   — one or more text chunks
      {"t":"done","intent":"...","hash":"...","chart":...,"compiled":...}  — terminal event
        "compiled" is the same {text, manifest, derivation} shape as
        POST /api/context/compile's response, sourced from the same compile
        ConversationAgent._compiled_evidence already did to shape this
        answer -- None when there was no resource in scope, or nothing
        compiled. A request with no session_id runs a fresh ConversationAgent whose turns are not stored.
    """
    def _sse(obj: dict) -> str:
        return f"data: {json.dumps(obj)}\n\n"

    async def _generate() -> AsyncIterator[str]:
        loop = asyncio.get_event_loop()

        # A scoped question that names a DIFFERENT resource is held, not answered:
        # an LLM answer about the scoped resource would be the wrong answer, and
        # switching silently would be a different wrong one. The person chooses.
        scope, scope_error = await asyncio.to_thread(_work_list_scope, request.work_list_slug)
        if scope_error:
            yield _sse({"t": "chunk", "v": scope_error})
            yield _sse({"t": "done", "intent": "", "hash": "", "cached": False, "chart": None, "compiled": None,
                        "compile_id": None, "work_list_error": scope_error})
            return
        # A list chat is about the list: no single resource to check the question's names against.
        resource_slug = None if scope is not None else request.resource_slug
        checked: dict | None = None
        if resource_slug and not request.skip_resource_check:
            checked = await asyncio.to_thread(
                _named_resource_check, request.query, resource_slug)
            if checked and ("resource_question" in checked or "alias_suggestion" in checked):
                if "resource_question" in checked:
                    rq = checked["resource_question"]
                    held_text = (f"This question names {rq['named_name']}, but this chat is on "
                                 f"{rq['scoped_slug']}. Choose which one to ask about.")
                else:
                    a = checked["alias_suggestion"]
                    held_text = (f"“{a['term']}” is not a known name. Did you mean {a['candidate_name']}? "
                                 f"This chat is on {a['scoped_slug']}.")
                yield _sse({"t": "chunk", "v": held_text})
                yield _sse({"t": "done", "intent": "", "hash": "", "cached": False, "chart": None,
                            "compiled": None, "compile_id": None, "held": True, **checked})
                return

        queue: asyncio.Queue = asyncio.Queue()

        def _producer() -> None:
            try:
                from resource_explorer.query_processor import QueryProcessor
                intent = QueryProcessor().classify(request.query).value
                if request.session_id:
                    agent = _get_or_create_session(request.session_id, resource_slug, request.entity_type)
                else:
                    agent = _ephemeral_session(resource_slug, request.entity_type)
                agent.investigation = request.investigation
                started, turn_log = time.monotonic(), {}
                text = agent.handle(request.query, resource_slug=resource_slug,
                                    resource_type=request.entity_type,
                                    perspectives=request.perspectives, turn_log=turn_log, work_list=scope)
                _log_chat_query(turn_log, request.query, intent, resource_slug, text, started)
                compiled = _compiled_payload(agent)
                exchange_id = None
                if request.session_id:
                    exchange_id = _persist_turn(request.session_id, request.query, text, resource_slug,
                                                compile_id=_compile_id_of(agent))
                loop.call_soon_threadsafe(queue.put_nowait, text)
                loop.call_soon_threadsafe(queue.put_nowait, {"_done": True, "intent": intent, "hash": hashlib.sha256(request.query.encode()).hexdigest()[:16], "cached": False, "compiled": compiled,
                                                                  "journal_proposal": getattr(agent, "_journal_proposal", None),
                                                                  "exchange_id": exchange_id,
                                                                  "journal_written": getattr(agent, "_journal_written", None) or [],
                                                                  "answered_from": getattr(agent, "_answered_from", None),
                                                                  "work_list": getattr(agent, "work_list_read", None)})
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)  # sentinel

        import contextvars
        import threading
        # Run the producer under a COPY of the request's context, not a bare
        # thread: the signed-in caller lives in a ContextVar, and a plain
        # Thread starts with an empty one — so every conversation turn and
        # every compile recorded from this path was attributed to '' (the
        # service bucket) while the response itself was correctly scoped.
        # Found 2026-09-08 by reading the rows back after a live chat turn.
        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(_producer,), daemon=True).start()

        while True:
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, dict) and item.get("_done"):
                # Build the done event, attach chart if relevant
                chart = _pick_chart(
                    request.query, item.get("intent", ""), resource_slug or ""
                )
                intent_val = item.get("intent", "")
                done: dict = {
                    "t": "done",
                    "intent": intent_val,
                    "hash": item.get("hash", ""),
                    "cached": item.get("cached", False),
                    "chart": chart,
                    "compiled": item.get("compiled"),
                    "compile_id": ((item.get("compiled") or {}).get("manifest") or {}).get("compile_id"),
                }
                # Structured symbol table for code_inventory queries
                if intent_val == "code_inventory" and resource_slug:
                    done["symbol_table"] = _code_inventory_table(request.query, resource_slug)
                # Side-by-side symbol comparison for comparison queries about API surface
                if intent_val == "comparison":
                    done["compare_symbols"] = _compare_symbols_table(request.query)
                if item.get("answered_from"):
                    done["answered_from"] = item["answered_from"]
                if item.get("work_list"):
                    done["work_list"] = item["work_list"]
                # Disambiguation chips for cross-resource queries with missing or ambiguous targets. Not when the
                # answer was read from the scoped resource's own dependency list: the second name was a dependency.
                if intent_val in ("comparison", "integration") and not item.get("answered_from") and scope is None:
                    chips = _disambiguation_chips(request.query, resource_slug or request.database_slug)
                    if chips:
                        done["disambiguation_chips"] = chips
                if item.get("journal_proposal"):
                    done["journal_proposal"] = item["journal_proposal"]
                if item.get("exchange_id") is not None:
                    done["exchange_id"] = item["exchange_id"]
                if item.get("journal_written"):
                    done["journal_written"] = item["journal_written"]
                if checked and "resource_check_error" in checked:
                    done["resource_check_error"] = checked["resource_check_error"]
                # Suggest an alias when no project was resolved but a fuzzy match exists (never in a list chat: the
                # scope is the list, not a resource to find)
                if not resource_slug and scope is None:
                    alias_hint = _fuzzy_alias_suggestion(request.query)
                    if alias_hint:
                        done["alias_suggestion"] = alias_hint
                yield _sse(done)
            else:
                yield _sse({"t": "chunk", "v": str(item)})

    return StreamingResponse(_generate(), media_type="text/event-stream")


@router.post("/feedback")
@decision_log.route("feedback", "give", entity_type=lambda kw: kw["request"].entity_type,
                    entity_slug=lambda kw: kw["request"].resource_slug, stage="understanding",
                    offer=lambda kw: {"answer_id": kw["request"].exchange_id, "query_hash": kw["request"].query_hash,
                                      "compile_id": kw["request"].compile_id},
                    choice=lambda kw, r: {"vote": kw["request"].vote})
async def feedback(request: FeedbackRequest) -> dict:
    """Record a chat vote twice, for two readers: query_log's hash row (chunk scoring; it keeps no text, Q5) and
    an `answer` feedback item with the question, the answer and the signed-in user, which Admin → Feedback lists.

    `stored` says whether the second happened, and `feedback_id` names the item. The pane says "not recorded"
    unless it did: a vote that reached only the hash row is invisible to whoever reads the feedback, which is
    the gap this closes (a vote that said "Marked helpful" and never reached Admin).
    """
    from resource_explorer.observability.metrics_collector import MetricsCollector
    if request.compile_id:
        MetricsCollector().record_feedback(request.query_hash, request.vote,
                                           compile_id=request.compile_id)
    else:
        MetricsCollector().record_feedback(request.query_hash, request.vote)
    out: dict = {"recorded": True}
    if request.compile_id:
        out["compile_id"] = request.compile_id
    out.update(await asyncio.to_thread(_store_answer_vote, request))
    return out


def _store_answer_vote(request: FeedbackRequest) -> dict:
    """Keep one chat vote as an `answer` item. Returns {"stored", "feedback_id"} or {"stored": False, "reason"}."""
    from trellis_feedback import FeedbackError

    from resource_explorer.feedback_store import FeedbackStore
    from resource_explorer.registry import ProjectRegistry, current_user_id

    user_id = current_user_id()
    question, answer = request.question, request.answer
    compile_id, slug = request.compile_id or "", request.resource_slug
    text_from = "client"
    if request.session_id and request.exchange_id is not None:
        # The caller's own stored exchange (load_exchanges is owner-scoped), so the text kept is what was
        # actually asked and answered, not whatever a client sends.
        stored = next((e for e in ProjectRegistry().load_exchanges(request.session_id, limit=200, user_id=user_id)
                       if e["exchange_id"] == request.exchange_id), None)
        if stored is not None:
            question, answer = stored["question"], stored["answer"]
            compile_id = compile_id or stored.get("compile_id") or ""
            slug = slug or stored.get("resource_slug") or ""
            text_from = "stored exchange"
    if not (question or "").strip():
        return {"stored": False, "reason": "the vote carried no question and no stored exchange to read one from"}
    try:
        feedback_id, created = FeedbackStore().add_answer(
            vote=request.vote, question=question, answer=answer, user_id=user_id,
            session_id=request.session_id, compile_id=compile_id, intent=request.intent,
            entity_type=request.entity_type, slug=slug,
            extra={"query_hash": request.query_hash, "exchange_id": request.exchange_id,
                   "text_from": text_from, "origin": "chat"},
            idempotency_key=request.idempotency_key or None,
        )
    except FeedbackError as exc:
        return {"stored": False, "reason": str(exc)}
    vote = request.vote
    if not created:
        # A second request for a turn already voted on: the first vote stands, and the pane shows it.
        kept = FeedbackStore().get(feedback_id)
        vote = kept["vote"] if kept else vote
    return {"stored": True, "feedback_id": feedback_id, "created": created, "vote": vote}


def _code_inventory_table(query: str, resource_slug: str) -> dict | None:
    """
    Build a structured symbol table payload for code_inventory done events.
    Extracts kind hint from query, returns top 30 matching symbols.
    """
    import re
    try:
        from resource_explorer.registry import ProjectRegistry
        registry = ProjectRegistry()
        slug = registry._normalize_slug(resource_slug)

        q = query.lower()
        kind = "all"
        for k in ("class", "method", "function", "interface", "enum"):
            if k in q:
                kind = k
                break

        # Pattern hint: word after "named", "called", or after "show.*<kind>"
        pattern = ""
        m = re.search(r'(?:named?|called?)\s+(\w+)', q)
        if m:
            pattern = m.group(1)

        filters = ["project_slug = ?"]
        params: list = [slug]
        if kind != "all":
            filters.append("kind = ?")
            params.append(kind)
        if pattern:
            filters.append("LOWER(name) LIKE ?")
            params.append(f"%{pattern.lower()}%")
        where = " AND ".join(filters)
        with registry._conn() as conn:
            rows = conn.execute(
                f"SELECT kind, name, qualified_name, signature, docstring, file_path, start_line "  # noqa: S608
                f"FROM project_code_symbols WHERE {where} ORDER BY file_path, start_line LIMIT 30",
                params,
            ).fetchall()
            total = conn.execute(
                f"SELECT COUNT(*) FROM project_code_symbols WHERE {where}",  # noqa: S608
                params,
            ).fetchone()[0]

        if not rows:
            return None
        return {
            "kind": kind,
            "project": slug,
            "total": total,
            "items": [
                {
                    "kind": r["kind"],
                    "name": r["qualified_name"],
                    "signature": r["signature"] or "",
                    "doc": (r["docstring"] or "")[:80],
                    "file": r["file_path"],
                    "line": r["start_line"],
                }
                for r in rows
            ],
        }
    except Exception:
        return None


def _compare_symbols_table(query: str) -> dict | None:
    """
    Build a side-by-side symbol comparison payload when the comparison query
    is about API surface, classes, or methods. Returns None if fewer than two
    projects have symbol data or the query isn't about code structure.
    """
    import re

    _SYMBOL_KEYWORDS = ("class", "method", "function", "interface", "api surface", "symbol", "public")
    q = query.lower()
    if not any(w in q for w in _SYMBOL_KEYWORDS):
        return None

    kind = "all"
    for k in ("class", "method", "function", "interface"):
        if k in q:
            kind = k
            break

    try:
        from resource_explorer.registry import ProjectRegistry
        from resource_explorer.agents.compare_agent import CompareAgent

        registry = ProjectRegistry()
        slugs = CompareAgent()._infer_all_project_slugs(query)
        if len(slugs) < 2:
            return None

        sides = []
        with registry._conn() as conn:
            for slug in slugs[:2]:
                filters = ["project_slug = ?"]
                params: list = [slug]
                if kind != "all":
                    filters.append("kind = ?")
                    params.append(kind)
                where = " AND ".join(filters)

                counts_rows = conn.execute(
                    f"SELECT kind, COUNT(*) as cnt FROM project_code_symbols WHERE {where} GROUP BY kind",  # noqa: S608
                    params,
                ).fetchall()
                counts = {r["kind"]: r["cnt"] for r in counts_rows}

                items_rows = conn.execute(
                    f"SELECT kind, qualified_name, signature, docstring, file_path, start_line "  # noqa: S608
                    f"FROM project_code_symbols WHERE {where} ORDER BY kind, file_path, start_line LIMIT 20",
                    params,
                ).fetchall()
                total = conn.execute(
                    f"SELECT COUNT(*) FROM project_code_symbols WHERE {where}",  # noqa: S608
                    params,
                ).fetchone()[0]

                sides.append({
                    "slug": slug,
                    "total": total,
                    "counts": counts,
                    "items": [
                        {
                            "kind": r["kind"],
                            "name": r["qualified_name"],
                            "signature": r["signature"] or "",
                            "doc": (r["docstring"] or "")[:80],
                            "file": r["file_path"],
                            "line": r["start_line"],
                        }
                        for r in items_rows
                    ],
                })

        if not any(s["total"] > 0 for s in sides):
            return None

        return {"kind": kind, "sides": sides}
    except Exception:
        return None


class _NameProbe:
    """Built lazily: BaseExplorerAgent pulls in the agent stack, and the
    detection reuses its matcher (`_infer_all_project_slugs`) rather than a
    second one. That matcher already covers repos, databases and file systems,
    then falls back to the alias table."""

    @staticmethod
    def make():
        from resource_explorer.agents.base import BaseExplorerAgent

        class _Probe(BaseExplorerAgent):
            def system_prompt(self): return ""
            def tools(self): return []
            def handle(self, *a, **kw): return ""
        return _Probe()


def _resource_identity(registry, slug: str) -> tuple[str, str]:
    """(display_name, type) for a slug in any of the three resource tables."""
    p = registry.get(slug)
    if p:
        return (p.display_name or slug), "repo"
    d = registry.get_database(slug, allow_unreadable=True)
    if d:
        return (d.display_name or slug), "database"
    f = registry.get_filesystem(slug)
    if f:
        return (f.display_name or slug), "filesystem"
    return slug, "repo"


def _named_resource_check(query: str, scoped_slug: str) -> dict | None:
    """For a question asked ON a resource: does it name a different one?

    Returns one of
      {"resource_question": {kind: "other_resource", named_slug, named_name, named_type, scoped_slug}}
        -- the question exactly names a known resource (slug, alias or display name)
           that is not the scoped one;
      {"alias_suggestion": {term, candidate_slug, candidate_name, candidate_type, scoped_slug}}
        -- it names nothing known but a phrase fuzzy-matches a resource that is not the scoped one;
      {"resource_check_error": "<why>"}
        -- the check itself failed (logged, and surfaced to the person rather than read as "names nothing");
      None -- it names nothing, or names the scoped resource.
    """
    try:
        from resource_explorer.registry import ProjectRegistry

        registry = ProjectRegistry()
        scoped = registry._normalize_slug(scoped_slug)
        named = _NameProbe.make()._infer_all_project_slugs(query)
        if named:
            if scoped in named:
                return None
            name, kind = _resource_identity(registry, named[0])
            return {"resource_question": {
                "kind": "other_resource", "named_slug": named[0], "named_name": name,
                "named_type": kind, "scoped_slug": scoped,
            }}
        # Short words match too loosely against a name once every question is scoped.
        result = registry.fuzzy_candidate(query, exclude_slug=scoped, min_term_len=5)
        if not result:
            return None
        term, slug = result
        name, kind = _resource_identity(registry, slug)
        return {"alias_suggestion": {
            "term": term, "candidate_slug": slug, "candidate_name": name,
            "candidate_type": kind, "scoped_slug": scoped,
        }}
    except Exception as exc:
        log.warning("resource-name check failed for scope %r: %s", scoped_slug, exc, exc_info=True)
        return {"resource_check_error": f"{type(exc).__name__}: {exc}"}


def _fuzzy_alias_suggestion(query: str) -> dict | None:
    """
    Return {term, candidate_slug, candidate_name} if a fuzzy match exists for the query
    but is not already an exact slug/alias match. Returns None otherwise.
    """
    try:
        from resource_explorer.registry import ProjectRegistry
        from resource_explorer.agents.base import BaseExplorerAgent

        registry = ProjectRegistry()
        # Skip if query already resolves exactly
        class _Probe(BaseExplorerAgent):
            def system_prompt(self): return ""
            def tools(self): return []
            def handle(self, *a, **kw): return ""
        if _Probe()._infer_project_slug(query):
            return None
        result = registry.fuzzy_candidate(query)
        if not result:
            return None
        term, slug = result
        project = registry.get(slug)
        return {
            "term": term,
            "candidate_slug": slug,
            "candidate_name": project.display_name if project else slug,
        }
    except Exception as exc:
        # Observable, not swallowed: a registry error here used to read as "nothing to suggest".
        log.warning("alias suggestion failed: %s", exc, exc_info=True)
        return None


def _disambiguation_chips(query: str, scope_slug: str | None = None) -> list[dict] | None:
    """Candidate resource chips when a cross-resource question names fewer than 2 resources.

    The agents infer their targets from the question text alone, so the resource open in the UI
    does not count as named -- it is only ranked first.
    """
    try:
        from resource_explorer.resource_chips import candidate_chips

        named = _NameProbe.make()._infer_all_project_slugs(query)
        if len(named) >= 2:
            return None
        return candidate_chips(query, named, scope_slug) or None
    except Exception as exc:
        log.warning("disambiguation chips lookup failed: %s", exc, exc_info=True)
        return None
