"""Multi-turn conversation agent — persistent BeeAI agent with TokenMemory."""

from __future__ import annotations

import asyncio
import logging
import re

from resource_explorer.agents.base import BaseExplorerAgent

logger = logging.getLogger(__name__)


def _registry():
    from resource_explorer.registry import ProjectRegistry

    return ProjectRegistry()


#: A question about what a repo itself depends on or uses, as opposed to what depends on it.
_DEPENDS_ON = re.compile(
    r"\b(?:does|do|did)\b.{0,60}\bdepend(?:s)? on\b|\bwhat\b.{0,30}\b(?:dependenc(?:y|ies)|packages|libraries)\b",
    re.IGNORECASE,
)

#: A question about dependencies changing between ingests ("which dependencies changed since the last ingest").
_DEPENDENCY_DRIFT = re.compile(
    r"\bdependenc(?:y|ies)\b.{0,40}\b(?:chang\w*|drift\w*|added|removed|bumped|upgraded)\b"
    r"|\b(?:chang\w*|drift\w*)\b.{0,40}\bdependenc(?:y|ies)\b",
    re.IGNORECASE,
)

#: A question about what a resource is or how to use it: the answer is in its documentation, not its metrics.
#: Traced on 8813 2026-11-10 (query_log rows 1425, 1426): "What is the purpose of Amundsen" and "what is the
#: purpose of Egeria?" made no vector_search call and answered from profile metrics ("not explicitly stated").
_ABOUT_RESOURCE = re.compile(
    r"\bpurpose\b|\bwhat\s+(?:is|are|was)\b|\bwhat(?:'s| does| do)\b.{0,60}\bdo\b|\boverview\b"
    r"|\bgetting started\b|\bget started\b|\bhow (?:do|can|should) (?:i|we|you)\b|\bhow to\b"
    r"|\bexplain\b|\bdescribe\b|\bintroduc\w*\b",
    re.IGNORECASE,
)

#: A question about what changed: only then are release notes part of a resource's documentation evidence.
_ABOUT_CHANGES = re.compile(
    r"\b(?:chang\w*|release\w*|new in|what'?s new|version\w*|upgrad\w*)\b", re.IGNORECASE
)

#: Doc search in front of the model (_doc_evidence): passages asked for, the cap on each passage, and the cap on
#: the whole block, so the compiled evidence and the question still fit the model's context.
DOC_EVIDENCE_TOP_K = 5
DOC_EVIDENCE_PASSAGE_CHARS = 1200
DOC_EVIDENCE_BLOCK_CHARS = 4800


#: A question about the fleet rather than one resource: "which repos have no license classification".
_FLEET_QUESTION = re.compile(
    r"^\s*(?:which|what|list|show|name|how many)\b(?:\s+\w+){0,2}?\s+"
    r"(?:repos|repositories|projects|databases|file ?systems|resources)\b",
    re.IGNORECASE,
)

#: Words after which a following word is a common noun, not a name ("no license", "a license", "with docs").
_COMMON_NOUN_CUES = frozenset(
    "no without missing lacking any with has have having a an the which what per each every some".split()
)


def _bare_word_binding(query: str, slug: str) -> bool:
    """True when `slug` was bound only because a common word in a fleet question happens to equal it.

    Traced on 8816 2026-10-20: "Which repos have no license classification?" bound the registered
    repo `license` (opea-project/License), so the agent answered about that one repo. In a question
    about many resources, a single-word slug counts only when something other than a determiner or
    quantifier precedes it ("depend on marquez" binds; "no license" does not).
    """
    if not _FLEET_QUESTION.search(query) or any(c in slug for c in "_-"):
        return False
    words = re.findall(r"[\w'-]+", query.lower())
    hits = [i for i, w in enumerate(words) if w == slug.lower()]
    return bool(hits) and all(i > 0 and words[i - 1] in _COMMON_NOUN_CUES for i in hits)


def _wants_doc_evidence(query: str, intent) -> bool:
    """A conceptual question, or one about what a resource is or how to use it, and not a code, examples, numbers,
    health or dependency question (those have their own evidence)."""
    from resource_explorer.query_processor import QueryIntent

    if intent in (
        QueryIntent.CODE_SEARCH, QueryIntent.EXAMPLES, QueryIntent.STATISTICAL, QueryIntent.HEALTH,
        QueryIntent.DEPENDENCY,
    ):
        return False
    return intent == QueryIntent.CONCEPTUAL or bool(_ABOUT_RESOURCE.search(query))


class ConversationAgent(BaseExplorerAgent):
    """
    Multi-turn chat agent that maintains conversation context across calls.

    Uses a single persistent BeeAI RequirementAgent instance with TokenMemory so
    that prior turns are available to the LLM without manual history injection.
    All explorer tools are wired in: the agent decides which to call based on the
    question, rather than routing through RAGSystem.

    Falls back to RAGSystem.query() if BeeAI is unavailable.
    """

    def __init__(
        self,
        resource_slug: str | None = None,
        resource_type: str = "repo",
        rag_system=None,
        compiled_evidence: bool = True,
        instructions_variant: str = "default",
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.resource_slug = resource_slug
        #: 'repo' | 'database' | 'filesystem' — which resource type
        #: `resource_slug` names, passed through to compile_context() so a
        #: database/filesystem-scoped chat pulls that type's own question
        #: catalog and analyses instead of always defaulting to repo's.
        #: Defaults to "repo" for backward compatibility with callers that
        #: don't pass it.
        self.resource_type = resource_type
        #: Which wording of the compiler's instructions this agent asks for
        #: (context_compile.INSTRUCTION_VARIANTS). Experiments only, like
        #: `compiled_evidence`: the within-run A/B answers the same question
        #: under two variants back-to-back. Production leaves it "default".
        self.instructions_variant = instructions_variant
        #: False turns _compiled_evidence() off for this instance and nothing
        #: else — same tools, same prompt shape, same fallback. It exists for
        #: the compiled-versus-RAG experiment (scripts/experiment_compiled_vs_rag.py),
        #: where the compile must be the only variable between two conditions.
        #: Not an operational switch; production always compiles.
        self.compiled_evidence = compiled_evidence
        self._rag = rag_system  # optional pre-warmed fallback; created lazily if None
        self._agent = None  # lazy-init; kept alive across turns
        #: The CompiledContext behind the most recent handle() call, or None.
        #: _compiled_evidence() computes this on every turn and previously
        #: discarded it once the prompt lines were built -- the caller (the
        #: HTTP route) had no way to show a user the same manifest/gaps/
        #: pointers that shaped the answer without a second, separate compile
        #: call. Read-after-handle() by the route, same pattern _sessions
        #: already uses to treat this agent as a stateful, reused object.
        self._last_compiled = None
        #: The work list this turn is about (a ListScope), or None. Set by handle() every turn; read by this agent's
        #: own RFA tool (_write_tools).
        self._turn_work_list = None
        #: What a list turn's answer rests on (work_list_chat.outcome), for the route's `work_list`; None otherwise.
        self.work_list_read = None

    def _write_tools(self) -> list:
        """The write tools, with the RFA tool bound to THIS agent: it refuses an RFA that names the open work list or a
        resource off it, reading the list from the agent. Never from a ContextVar: a tool BeeAI runs on another thread
        would not see one, and the guard would fail open (review of header/chat PR 2)."""
        tools = super()._write_tools()
        if not tools:
            return tools
        from beeai_framework.tools import tool

        from resource_explorer.agents import rfa_tools

        agent = self

        @tool(description=rfa_tools.RFA_TOOL_DESCRIPTION)
        def create_rfa_from_finding(
            resource_slug: str,
            summary: str,
            detail: str = "",
            analysis_name: str = "",
            confirm: bool = False,
        ) -> str:
            return rfa_tools.create_rfa_from_finding_raw(
                resource_slug, summary, detail, analysis_name, confirm=confirm,
                work_list=getattr(agent, "_turn_work_list", None))

        return [create_rfa_from_finding if t is rfa_tools.create_rfa_from_finding else t for t in tools]

    def system_prompt(self) -> str:
        scope = f" for the {self.resource_slug} project/resource" if self.resource_slug else ""
        return (
            f"You are a knowledgeable assistant{scope} for exploring resources in the metadata catalog, including Git projects, databases, and filesystems. "
            "Use your available tools to answer questions about source code, documentation, "
            "repository health, database schemas, tables, columns, file structures, and data quality check results. "
            "Maintain context from the conversation — refer back to earlier questions "
            "and answers when relevant. "
            "When a question names a resource (project, database, or filesystem) explicitly, pass that slug/name to the tools. "
            "When it doesn't, infer it from context or ask the user. "
            "\n\n"
            # Added 2026-08-31 after a measured failure: asked about this
            # repository's documentation survey results, the model instead
            # called vector_search and answered from Egeria's OWN
            # documentation about its unrelated Survey Framework feature — a
            # keyword match ("survey"), not an answer about this resource.
            # An "Evidence" block was present and DID address the question by
            # the time this was diagnosed; nothing told the model to prefer
            # it over a general-corpus tool call it was equally free to make.
            "When a message includes an 'Evidence (compiled from stored analysis results)' "
            "block, that block is the authoritative material for THIS resource — prefer it "
            "over vector_search, whose corpus is general documentation and can return content "
            "that matches a keyword in the question while being about something else entirely "
            "(a different feature, a different project) rather than about this resource. If the "
            "evidence does not cover what was asked, say so plainly and either ask a clarifying "
            "question or name what analysis would need to run — do not fall back to a broader "
            "search and present its results as though they answered the question. A confident "
            "answer built from the wrong source is a worse outcome than admitting the evidence "
            "doesn't cover it."
            "\n\nWhen you report a tool result, keep its exact labels and counts: use the status "
            "word the tool printed (open, deferred, ...), report every group a coverage result lists "
            "(including 'not yet run' and 'cannot be established'), and give a survey date only as the "
            "tool labels it ('Latest survey' is the newer date). A result of 'not found' or an error "
            "is not 'no data': say the lookup failed."
            # Restored 2026-09-09 after experiment run 3: pointing this at a
            # one-shape refusal template in context_compile._INSTRUCTIONS made
            # the 8B model refuse 107 of 156 questions, most with the answering
            # analysis packed. See docs/experiments/compiled-vs-rag.md, run 3.
        )

    def tools(self) -> list:
        from resource_explorer.agents.tools import (
            vector_search,
            query_project_stats,
            query_top_committers,
            query_commit_activity,
            query_contributor_profile,
            query_code_symbols,
            get_symbol_detail,
            query_databases,
            query_database_schema,
            compare_database_schemas,
            query_cross_asset_links,
            database_schema_changes,
            dependency_changes,
            coverage_sweep,
            find_repos_by_dependency,
            rank_databases,
            list_rfas,
            delegate_to_compare_agent,
            delegate_to_integration_agent,
            query_filesystems,
        )

        return [
            vector_search,
            query_project_stats,
            query_top_committers,
            query_commit_activity,
            query_contributor_profile,
            query_code_symbols,
            get_symbol_detail,
            query_databases,
            query_database_schema,
            compare_database_schemas,
            query_cross_asset_links,
            database_schema_changes,
            dependency_changes,
            coverage_sweep,
            find_repos_by_dependency,
            rank_databases,
            list_rfas,
            delegate_to_compare_agent,
            delegate_to_integration_agent,
            query_filesystems,
            *self._write_tools(),
        ]

    def _get_agent(self):
        """Return the persistent agent, creating it once on first use."""
        if self._agent is None:
            from beeai_framework.agents.requirement import RequirementAgent
            from beeai_framework.memory.token_memory import TokenMemory

            self._agent = RequirementAgent(
                llm=self._build_llm(),
                tools=self.tools(),
                instructions=self.system_prompt(),
                memory=TokenMemory(max_tokens=8000),
            )
        return self._agent

    def load_history(self, turns: list[dict]) -> None:
        """Pre-populate the agent's TokenMemory from a list of saved turns.

        Each dict must have 'role' ('user'|'assistant') and 'content' keys.
        Silently skips if BeeAI is unavailable or memory injection fails.
        """
        if not turns:
            return
        try:
            from beeai_framework.backend.message import AssistantMessage, UserMessage

            async def _inject() -> None:
                agent = self._get_agent()
                for turn in turns:
                    if turn["role"] == "user":
                        await agent.memory.add(UserMessage(turn["content"]))
                    else:
                        await agent.memory.add(AssistantMessage(turn["content"]))

            try:
                asyncio.get_running_loop()
                from resource_explorer.concurrency import run_sync

                run_sync(lambda: asyncio.run(_inject()), timeout=10)  # the pool carries the caller
            except RuntimeError:
                asyncio.run(_inject())
        except Exception:
            pass

    def handle(
        self,
        query: str,
        resource_slug: str | None = None,
        resource_type: str | None = None,
        **kwargs,
    ) -> str:
        from resource_explorer.agents.tools import set_current_question, use_turn_log

        set_current_question(query)
        # The caller's own record of this turn (the chat route's), so what is logged is THIS turn's, never another
        # concurrent turn's on the same session agent (read-back P3).
        turn_log = kwargs.get("turn_log")
        if turn_log is not None:
            use_turn_log(turn_log)
        # The journal tool resolves the session and the open investigation from here, never from model arguments.
        from resource_explorer.agents import journal_tool

        journal_tool.set_journal_context(getattr(self, "session_id", None), getattr(self, "investigation", None))
        self._journal_proposal = None
        self._journal_written = []
        self._answered_from = None
        # A work list open on the page: the turn is about the list (header/chat PR 2). Set on THIS agent for every
        # turn, cleared when there is none, so one turn's list never reaches the next turn's tools. The agent's own
        # RFA tool reads it from here (_write_tools), not from ambient state a tool thread might not see.
        work_list = kwargs.get("work_list")
        self._turn_work_list = work_list
        self.work_list_read = None
        if self.allow_writes and journal_tool.is_journal_request(query):
            # A verb the pane has a control for goes to the tool, not to the model: a small model answered "I don't
            # know" to "save this to the journal". Confirm stays with the person.
            words = journal_tool.write_journal_raw(confirm=False)
            self._journal_proposal = journal_tool.turn_proposal()
            self._last_compiled = None
            return words
        if work_list is not None:
            return self._handle_work_list(query, work_list, kwargs.get("perspectives"), turn_log)
        slug = resource_slug or self.resource_slug or self._infer_project_slug(query)
        if slug and not (resource_slug or self.resource_slug) and _bare_word_binding(query, slug):
            slug = None
        entity_type = resource_type or self.resource_type

        # Delegate example generation to the specialist — BeeAI + small models produce
        # incomplete responses for this intent without the dedicated context/fallback loop.
        from resource_explorer.query_processor import QueryProcessor, QueryIntent

        classified_intent = QueryProcessor().classify(query)
        if classified_intent == QueryIntent.EXAMPLES:
            from resource_explorer.agents.examples_agent import ExamplesAgent

            return ExamplesAgent().handle(query, resource_slug=slug)

        # The specialists compile evidence across every resource the question names; the
        # route reads the manifest off THIS agent, so carry it back after delegating.
        self._last_compiled = None
        for intent, module, cls in (
            (QueryIntent.COMPARISON, "compare_agent", "CompareAgent"),
            (QueryIntent.INTEGRATION, "integration_agent", "IntegrationAgent"),
        ):
            if classified_intent == intent:
                import importlib

                specialist = getattr(
                    importlib.import_module(f"resource_explorer.agents.{module}"), cls
                )()
                answer = specialist.handle(
                    query, resource_slug=slug, perspectives=kwargs.get("perspectives")
                )
                self._last_compiled = specialist._last_compiled
                self._answered_from = getattr(specialist, "_answered_from", None)
                return answer

        # Reset per turn, not just on failure -- a question with no resource
        # in scope must not show the previous turn's compiled evidence as if
        # it belonged to this answer.
        self._last_compiled = None

        lines: list[str] = []
        if slug:
            lines.append(f"Project: {slug}")
            # Tell the agent which collection names exist so it can call vector_search correctly
            from resource_explorer.collection_router import CollectionRouter

            collections = CollectionRouter().select(query, slug)
            if collections:
                lines.append(f"Available collections: {', '.join(collections)}")
            lines.extend(
                self._compiled_evidence(
                    query, slug, kwargs.get("perspectives"), resource_type=entity_type
                )
            )
            # Not only the DEPENDENCY label: "what does egeria_python_git depend on" classified as
            # survey_meta (the slug contains "egeria"; narrowed 2026-11-10) and "what does it depend on" as general.
            if classified_intent == QueryIntent.DEPENDENCY or _DEPENDS_ON.search(query):
                lines.extend(self._dependency_evidence(slug))
            if _DEPENDENCY_DRIFT.search(query):
                lines.extend(self._dependency_drift_evidence(slug))
            if entity_type == "repo" and _wants_doc_evidence(query, classified_intent):
                lines.extend(self._doc_evidence(query, slug))
        lines.append(f"Question: {query}")
        prompt = "\n".join(lines)

        try:
            answer = self._run_persistent(prompt)
            # Turns the model's write_journal call put in the journal (the list is shared with the tool's tasks).
            self._journal_written = journal_tool.turn_written()
        except Exception:
            if self._rag is None:
                from resource_explorer.rag_system import RAGSystem

                self._rag = RAGSystem()
            if turn_log is not None:
                turn_log["logged_by_rag"] = True    # RAGSystem.query writes its own query_log row
            return self._rag.query(query, resource_slug=slug)
        from resource_explorer.agents.tools import turn_fact_lead

        lead = turn_fact_lead()
        return f"{lead}\n\n{answer}" if lead else answer

    def _handle_work_list(self, query: str, scope, perspectives, turn_log) -> str:
        """A question asked while a work list is open: answered about the list. The prompt names its members (up to
        50, the rest counted) and carries the stored evidence of the first 8 compilable ones. What was read is worked
        out AFTER the compile from what actually went in (work_list_chat.outcome), and said in the prompt and the
        answer: a member with nothing packed is "no stored results", never "read". No resource is inferred from the
        question's words: the scope is the list. A compile that fails is said, never dropped."""
        from resource_explorer import work_list_chat

        self._last_compiled = None
        lines = work_list_chat.prompt_lines(scope)
        compiled, compile_failed = None, ""
        if self.compiled_evidence:
            try:
                from resource_explorer.config import get_llm_tier_config

                compiled = work_list_chat.compile_evidence(
                    self.registry if hasattr(self, "registry") else _registry(), scope, query,
                    perspectives=perspectives, budget=get_llm_tier_config().compile_evidence_budget_chars,
                    session_id=getattr(self, "session_id", None), instructions_variant=self.instructions_variant)
            except Exception as exc:
                logger.warning("work-list evidence for %s could not be compiled", scope.slug, exc_info=True)
                compiled, compile_failed = None, f"{type(exc).__name__}: {exc}"
        self.work_list_read = work_list_chat.outcome(scope, compiled, compile_failed=compile_failed,
                                                     evidence_off=not self.compiled_evidence)
        lines += [work_list_chat.read_sentence(self.work_list_read), work_list_chat.READ_RULE]
        if compiled is not None and str(compiled.text or "").strip():
            self._last_compiled = compiled
            lines += ["Evidence (compiled from the stored results named above):", compiled.text]
        if compile_failed:
            lines.append("Say that the members' stored results could not be read, and answer only from the names above.")
        lines.append(f"Question: {query}")
        try:
            answer = self._run_persistent("\n".join(lines))
            from resource_explorer.agents import journal_tool

            self._journal_written = journal_tool.turn_written()
        except Exception as exc:
            # The agent failed: the answer comes from document search, which did NOT read the members' evidence, so
            # the turn must not say it did.
            logger.warning("work-list chat for %s fell back to document search", scope.slug, exc_info=True)
            o = self.work_list_read
            o["not_read"] = [*o["read"], *o["no_results"], *o["not_read"]]
            o["read"], o["no_results"] = [], []
            o["compile_failed"] = (
                f"the chat agent failed ({type(exc).__name__}); answered from document search without them")
            if self._rag is None:
                from resource_explorer.rag_system import RAGSystem

                self._rag = RAGSystem()
            if turn_log is not None:
                turn_log["logged_by_rag"] = True
            return self._rag.query(query, resource_slug=None)
        return answer

    @staticmethod
    def _doc_evidence(query: str, slug: str) -> list[str]:
        """The resource's own documentation, searched before the model runs, for a "what is / how to" question.

        Traced on 8813 2026-11-10: "What is the purpose of Amundsen" and "what is the purpose of Egeria?" made no
        vector_search call; the model answered from the compiled profile metrics that the purpose was "not
        explicitly stated". Those turns retrieved no chunk, so a vote on them moved no chunk score (#1015). Same
        remedy as _dependency_evidence: a model that skips the tool still has the passages in front of it. The
        vector_search tool stays; this is a first look, not a replacement.

        Collections come from the registry (the slug's doc-type collections that exist), not from
        CollectionRouter.select(query, ...): that routes by the query's own intent, which was survey_meta for any
        "what ... Egeria" question until 2026-11-10 and can still be general, either of which adds code collections.

        Three absences, three sentences (never one generic "not stated"): no doc collection at all, collections
        searched with nothing above the threshold, and a read that failed.
        """
        from resource_explorer.configdata.collection_config import AGENT_COLLECTION_MAP

        try:
            registry = _registry()
            project = registry.get(slug)
            existing = set(project.collections or []) if project is not None else set()
            name = registry._normalize_slug(slug)
        except Exception as exc:
            return [f"Documentation for {slug}: could not be read ({type(exc).__name__})."]
        doc_types = list(AGENT_COLLECTION_MAP["doc"])
        if _ABOUT_CHANGES.search(query):
            doc_types.append("release_notes")
        cols = [f"{name}_{t}" for t in doc_types if f"{name}_{t}" in existing]
        if not cols:
            return [
                f"Documentation for {slug}: none ingested (no doc collection), so the purpose cannot be read "
                "from its docs; say so rather than inferring it from metrics."
            ]
        try:
            from resource_explorer.config import get_config
            from resource_explorer.vector_store_pg import MultiCollectionStore

            floor = get_config().rag.min_score
            results = MultiCollectionStore().search(query, cols, top_k=DOC_EVIDENCE_TOP_K)
            results = [r for r in results if r.score >= floor]
        except Exception as exc:
            return [f"Documentation for {slug}: could not be read ({type(exc).__name__}); searched {', '.join(cols)}."]
        if not results:
            return [
                f"Documentation for {slug}: searched {len(cols)} doc collection(s) ({', '.join(cols)}); nothing "
                "matched the question above the relevance threshold. Say so rather than inferring it from metrics."
            ]
        shown, parts, used = [], [], 0
        for r in results:
            text = (r.text or "").strip()
            if len(text) > DOC_EVIDENCE_PASSAGE_CHARS:
                text = text[: DOC_EVIDENCE_PASSAGE_CHARS - 3].rstrip() + "..."
            entry = f"[{r.collection} | score={r.score:.2f}]\n{text}"
            if shown and used + len(entry) > DOC_EVIDENCE_BLOCK_CHARS:
                break
            if not shown and len(entry) > DOC_EVIDENCE_BLOCK_CHARS:
                entry = entry[: DOC_EVIDENCE_BLOCK_CHARS - 3].rstrip() + "..."
            shown.append(r)
            parts.append(entry)
            used += len(entry)
        from resource_explorer.agents.tools import note_retrieved

        note_retrieved(shown)
        return [
            # Not "answer from these first": "what is the health score of X" classifies as conceptual, and a header
            # that ranks README prose above the measurements would steer a numbers question away from them.
            f"Documentation for {slug} ({len(shown)} passages): use these for what it is, what it is for and how to "
            "use it; for measurements, use the evidence above. Cite the collection.",
            "\n\n".join(parts),
        ]

    @staticmethod
    def _dependency_drift_evidence(slug: str) -> list[str]:
        """The dependency drift between the two latest ingests, in the prompt.

        Traced on 8816 2026-10-20 (qwen3.6:35b): "Which dependencies changed in egeria since the last
        ingest?" made no tool call and answered from the current snapshot that dependencies are not
        tracked over time; llama3.1:8b and qwen2.5:32b called dependency_changes. Same remedy as
        _dependency_evidence: a model that skips the tool still has the answer in front of it.
        """
        try:
            from resource_explorer.history_diff import dependency_changes
            from resource_explorer.registry import ProjectRegistry

            text = dependency_changes(ProjectRegistry(), slug)
        except Exception as exc:
            return [f"Dependency changes for {slug}: could not be read ({type(exc).__name__}: {exc})."]
        return [f"{text}", "(Above: the stored comparison of the two latest ingests; answer from it.)"]

    @staticmethod
    def _dependency_evidence(slug: str, limit: int = 60) -> list[str]:
        """The stored dependency list, in the prompt, for a question about what a repo depends on.

        Traced on 8813 2026-10-19: "What does it depend on?" on egeria_python_git made no tool call
        and answered with three packages the model supplied itself (32 are stored). A model that
        skips the tool must still have the list in front of it.
        """
        try:
            from resource_explorer.registry import ProjectRegistry

            rows = ProjectRegistry().query_dependencies(slug)
        except Exception as exc:
            return [f"Stored dependencies for {slug}: could not be read ({type(exc).__name__}: {exc})."]
        if not rows:
            return [f"Stored dependencies for {slug}: none recorded (no dependency analysis result)."]
        groups: dict[tuple[str, str], list[str]] = {}
        for r in rows:
            name = f"{r['dep_name']} {r['dep_version']}".strip()
            groups.setdefault((r["source_file"] or "manifest", r["dep_type"] or "runtime"), []).append(name)
        lines = [f"Stored dependencies for {slug} ({len(rows)} entries; list every group when answering):"]
        shown = 0
        for (src, dtype), names in sorted(groups.items()):
            take = names[: max(0, limit - shown)]
            shown += len(take)
            more = f" (+{len(names) - len(take)} more)" if len(take) < len(names) else ""
            lines.append(f"- {src} [{dtype}] ({len(names)}): {', '.join(take)}{more}")
        return lines

    def _compiled_evidence(
        self, query: str, slug: str, perspectives, resource_type: str = "repo"
    ) -> list[str]:
        """Packed evidence for the prompt, plus the names of what is missing.

        This is the difference between naming collections and supplying evidence.
        Previously the agent was told which collections exist and left to search
        them; now the analyses that the question catalog says answer this
        question are resolved from stored results, packed to a budget, and put
        in the prompt directly -- deterministic, and carrying which analysis
        produced each part.

        **Naming the gaps is the point, not a footnote.** An analysis with no
        stored result looks, from inside a prompt, exactly like one that ran and
        found nothing. Saying which analyses are missing is what stops the model
        answering "no CVEs" when the truth is that nothing was checked.

        **"No stored result", NOT "has not run".** An earlier version said the
        latter and was false for two of egeria_git's three gaps: repo_dependency
        and repo_cve_scan both RUN, cleanly, and each emits an annotation saying
        why it found nothing -- "1 manifest(s) are present" and "no dependencies
        are recorded, so nothing could be checked". project_dependencies is
        written only by IngestionPipeline and by no survey step, so re-running
        cannot change either. The old wording would have sent a reader to run
        something that had already run and could not help.

        The distinction that WOULD be actionable -- could-not-run versus
        ran-and-found-nothing -- already exists as step_outcome.py's UNVERIFIED,
        and DependencySurveyor already computes it correctly. It is embedded in
        an annotation and never persisted, so query time cannot see it. Surface
        that rather than inventing a second vocabulary for the same idea; a
        second vocabulary is how four RE perspectives ended up beside Egeria's
        twelve. Until it is retrievable, this sentence claims nothing about why.

        Fail-soft: any problem here returns nothing and the agent proceeds as it
        did before, searching collections itself. A compiler that cannot compile
        must not cost you the answer.
        """
        if not self.compiled_evidence:
            return []
        try:
            from resource_explorer.config import get_llm_tier_config
            from resource_explorer.context_compile import compile_context

            compiled = compile_context(
                self.registry if hasattr(self, "registry") else _registry(),
                slug,
                query,
                resource_type=resource_type,
                perspectives=list(perspectives or []),
                # Deliberately a fraction of the model window: this is evidence
                # to reason over, not the whole prompt, and the agent still has
                # tools for anything the compile could not reach.
                budget=get_llm_tier_config().compile_evidence_budget_chars,
                session_id=getattr(self, "session_id", None),
                instructions_variant=self.instructions_variant,
            )
        except Exception:
            logger.debug("compiled evidence unavailable for %s", slug, exc_info=True)
            return []

        self._last_compiled = compiled

        out: list[str] = []
        if compiled.text.strip():
            out.append("Evidence (compiled from stored analysis results):")
            out.append(compiled.text)
        # Grouped by what the fact layer judged, because these are opposite
        # answers to the same question and a single sentence cannot carry both.
        # "ran and found nothing" is a result; "has not run" is an absence.
        by_state: dict[str, list[str]] = {}
        for gap in compiled.manifest.get("gaps", []):
            by_state.setdefault(gap.get("reason", "no stored result"), []).append(gap["key"])
        for reason, keys in sorted(by_state.items()):
            out.append(f"Analyses that {reason}: " + ", ".join(sorted(keys)) + ".")
        if by_state:
            out.append(
                "Say so if the question depends on one of them. An analysis that "
                "ran and found nothing has answered; one that has not run has not. "
                "Do not read the first as the second."
            )
        return out

    def _run_persistent(self, prompt: str) -> str:
        """Run the persistent agent, reusing the same instance so TokenMemory
        accumulates.

        Bounded by config.agents.chat_timeout_seconds regardless of which
        branch below runs: 2026-09-13's :8810 incident was a tool
        (vector_search's Postgres connect()) that never returned and never
        raised, with nothing here bounding the wait — the event-loop thread
        that called this (the old synchronous `ask` route) froze for good.
        `asyncio.wait_for` around `_inner()` is what actually times out the
        stuck tool call itself, on either branch; the `run_sync` timeout
        below is defense in depth (a little slack past it) for the case
        `_inner()`'s own cancellation somehow doesn't land.
        """
        from resource_explorer.config import get_config

        timeout = get_config().agents.chat_timeout_seconds

        async def _inner() -> str:
            agent = self._get_agent()
            result = await agent.run(prompt)
            if hasattr(result, "output") and result.output:
                first = result.output[0]
                return first.text if hasattr(first, "text") else str(first)
            return str(result)

        async def _bounded() -> str:
            try:
                return await asyncio.wait_for(_inner(), timeout=timeout)
            except asyncio.TimeoutError as exc:
                raise TimeoutError(
                    f"chat agent did not respond within {timeout}s " "(a tool call is likely stuck)"
                ) from exc

        try:
            asyncio.get_running_loop()
            from resource_explorer.concurrency import run_sync

            # The shared pool carries the caller into its thread (see BaseAgent._run_agent).
            return run_sync(lambda: asyncio.run(_bounded()), timeout=timeout + 5)
        except RuntimeError:
            return asyncio.run(_bounded())
