# Graph Engineering System — Implementation Specification

**Version:** 0.1 (Draft)
**Derived from:** "Graph Engineering: The Karpathy Loop, Improved 1000x by Itself — The Anthropic Playbook" (July 2026)
**Status:** For review

---

## 1. Purpose and Scope

### 1.1 Purpose

Build a staged multi-agent engineering platform that progresses from a single measured improvement loop to a graph-grounded agent swarm. The system externalizes memory and evaluation out of LLM context windows and into durable, typed, queryable structures: artifacts, a commit DAG, and a knowledge graph.

### 1.2 In Scope

- A reflective "ratchet" loop (generate → evaluate → keep/revert) for any verifiable task
- Tool integration with typed schemas and permissions
- JSON-plan-based task planning with dependency validation
- Multi-agent role decomposition (planner, implementer, tester, reviewer, synthesizer)
- Knowledge graph construction pipeline (extraction → resolution → assembly → querying)
- Commit-DAG-based experiment lineage tracking
- Parallel swarm workflows with fan-out/fan-in and budget enforcement
- Evaluation harness with metrics at every layer

### 1.3 Out of Scope (v1)

- Distributed/multi-region storage
- Cross-organization agent federation and trust
- Automated compute scheduling across clusters
- Recursive self-modification of the platform's own orchestration code

### 1.4 Guiding Invariant

> Every important output must be traceable to: an objective, a plan, an artifact, a source, a graph path, an evaluator decision, and a bounded execution record.

Any feature that breaks this traceability chain is rejected at design review.

---

## 2. Architecture Overview

The system separates five planes. No plane may absorb another's responsibility (specifically: a chat transcript must never become the database, workflow engine, or audit log).

| Plane | Responsibility | v1 Technology |
|---|---|---|
| Control | Receives objectives, creates plans, allocates budgets, starts/stops workflows | Python service (FastAPI) |
| Execution | Runs tools, tests, code changes, sub-agents in isolated environments | Containerized workers (Docker), git worktrees |
| Artifact | Immutable versioned storage of plans, drafts, diffs, reports, metrics, evaluations | Object store (S3-compatible) + relational index (Postgres) |
| Graph | Entities, claims, relations, provenance, experiment lineage, task dependencies | Postgres (v1) → NetworkX in-memory for traversal; Neo4j optional later |
| Evaluation | Deterministic checks, model evaluators, statistical scorers, human review queue | Python harness + rubric store |

### 2.1 The Two Graphs (Never Collapsed)

1. **Commit DAG** — work lineage. Nodes = commits/experiments; edges = parent links. Answers: what changed, which experiment descends from which, which lineages are active.
2. **Knowledge Graph** — domain knowledge. Nodes = entities/claims/sources; edges = typed relations with provenance. Answers: what exists, how it relates, what supports it, what conflicts.

They are connected via link edges only:

```
(agent_run) -PRODUCED-> (claim) -MODIFIED-> (commit) -EVALUATED_BY-> (evaluation)
(claim) -ABOUT-> (entity), -SUPPORTED_BY-> (source), -SUPERSEDES-> (claim)
```

---

## 3. Data Model

### 3.1 Node Types

`Entity, Claim, Source, Artifact, AgentRun, Evaluation, Task, Commit, Metric`

### 3.2 Edge Types

`MENTIONS, SUPPORTS, CONTRADICTS, DERIVED_FROM, PRODUCED, EVALUATES, REVISES, SUPERSEDES, DEPENDS_ON, PARENT_OF, RESOLVED_TO`

### 3.3 Core Schemas (Pydantic — these are the only "training data")

```python
class Entity(BaseModel):
    name: str
    type: EntityType          # enum defined per ontology
    description: str

class Relation(BaseModel):
    source: str
    predicate: str
    target: str
    confidence: float

class ExtractedGraph(BaseModel):
    entities: list[Entity]
    relations: list[Relation]

class Trial(BaseModel):
    commit: str
    change: str               # hypothesis / diff summary
    score: float | None
    status: Literal["kept", "reverted", "crash"]
    error: str

class GraphUpdate(BaseModel):
    nodes: list[dict]
    edges: list[dict]
    run_id: str
    agent_id: str
```

### 3.4 Write Invariants (enforced at the graph-write validator, hard-fail)

1. Every claim has a source edge or is explicitly marked `inference`.
2. Every artifact has an authoring run and a version.
3. Every evaluation identifies a rubric.
4. Every superseded object remains addressable (soft-delete only; no destructive updates).

### 3.5 Canonical Entity Record (resolution is additive and reversible)

Each canonical entity retains: `aliases[], source_docs[], resolution_rationale, confidence, merge_run_id`. A merge can be reversed without re-running the pipeline.

---

## 4. Component Specifications

### 4.1 Ratchet Loop Engine (Phase 1)

Generic implementation of the keep-or-revert loop:

```
LOOP:
  1. inspect()   – read current artifact + trial history
  2. propose()   – one motivated change (guided by program.md)
  3. apply()     – commit candidate
  4. evaluate()  – bounded run, produce score
  5. crash → revert (fix only mechanical errors, else discard)
  6. improved → keep; else → revert to last retained commit
  7. record Trial; continue without human input
```

**Requirements:**
- R-1.1: Every trial persisted as a `Trial` record before the next iteration starts.
- R-1.2: `evaluate()` runs under a wall-clock timeout (default 5 min) and a memory cap.
- R-1.3: Revert is implemented via `git reset` to the last retained commit — never manual undo.
- R-1.4: The loop terminates on: budget exhaustion, N consecutive non-improvements (default 20), or explicit stop signal.
- R-1.5: A `program.md` control file defines: mutable vs protected files, metric and direction, budget, run command, output parsing, crash policy, commit/revert rules, logging, human escalation policy, exhaustion criteria. The loop refuses to start without one.

**Preconditions checklist (all four must hold before enabling autonomy):**
verifiable output · reversible action · short horizon · bounded environment.

### 4.2 Tool Layer (Phase 2)

- Each tool declares: typed JSON schema for arguments, permission scope, result contract.
- Tools are added only in response to a *measured* failure class (log the failure class ID in the tool's registration record).
- Invalid arguments are rejected before execution; silent coercion is forbidden.
- v1 tools: code execution (sandboxed), file operations (scoped to worktree), web search, database read.

### 4.3 Planner (Phase 3)

- Plans are JSON documents: `{objective, steps[{id, action, input, depends_on, success}]}`.
- Validator rejects plans with: dangling dependencies, cycles, steps without success criteria.
- Replanning preserves completed steps' artifacts; retries capped per step (default 3) and per plan (cost cap).
- Planning is invoked **only** when the task path varies; fixed sequences use a static chain.

### 4.4 Multi-Agent Roles (Phase 4)

Roles for the software configuration: planner, implementer, test author, reviewer, security reviewer, synthesizer.

- Every handoff is an **artifact contract** (typed schema), never free prose.
- Reviewers must return criterion-level defects (`{criterion_id, location, defect, severity}`); "looks good" is schema-invalid.
- Concurrent coding agents on one repo use git worktree isolation.
- Start with the minimum split (generator + critic); add roles only when specialization measurably beats the single agent (see exit criteria, §6).

### 4.5 Knowledge Graph Pipeline (Phase 5)

Four stages, each independently testable:

1. **Extraction** — cheap model (Haiku-class), schema-constrained (`ExtractedGraph`), one structured-output call per document.
2. **Resolution** — stronger model (Sonnet-class). Cheap blocking (type + string signals) narrows candidates → model proposes canonical clusters using descriptions as evidence. Output is additive: aliases, rationale, confidence, run ID retained.
3. **Assembly** — `MultiDiGraph`. Nodes carry type/description/source_docs/aliases; edges carry predicate/source_doc/confidence. All writes pass the §3.4 validator inside a transaction.
4. **Querying** — resolve question entities → traverse bounded neighborhood (1–2 hops, filtered by edge type/date) → serialize triples within a token budget → answer with edge-ID citations. Whole-graph dumps into context are forbidden.

**Context builder contract** (used by every graph-grounded worker):
(1) resolve task entities; (2) expand ≤2 hops over allowed edge types; (3) include current artifact versions; (4) prioritize recent verified claims; (5) include conflicts/uncertainty explicitly; (6) serialize within token budget; (7) attach stable edge IDs.

### 4.6 Commit DAG Service (Phase 5, parallel)

Minimal AgentHub-style service: bare Git repo + SQLite/Postgres index + HTTP API + thin CLI.

```
push                – push HEAD to hub
fetch <hash>        – fetch any commit
log [--agent X]     – recent commits
children <hash>     – what was tried on top of this
leaves              – unexplored frontier
lineage <hash>      – ancestry to root
diff <a> <b>        – compare any two commits
```

Commit node metadata: parent, agent, hypothesis, diff, metric, runtime, memory, environment, keep/discard status, links to discussion posts and related experiments. No required main branch; no merge queue. Per-agent API keys, rate limits, bundle-size limits.

**Message board:** append-only posts (hypothesis, failure, summary, coordination) linkable to commits and claims — the mechanism for learning from discarded work without transcript copying.

### 4.7 Swarm Workflow Engine (Phase 6)

Generated orchestration scripts (dynamic-workflow style) with primitives `spawn(role, payload)` and `gather(tasks, {concurrency})`.

- Fresh context per sub-agent; intermediate state lives in script variables and artifacts, never in a shared transcript.
- Defaults: concurrency 16; hard cap 1,000 workers per workflow; per-worker timeout; retry policy; dedup policy.
- **A reducer must be defined before fan-out** — the engine refuses to launch a swarm without a declared synthesis step and evidence contract.
- Verification waves must use a different prompt, evidence set, or role than generation waves (correlated-error mitigation).
- First target workloads: per-file defect audits, bulk entity extraction, per-module test generation, config comparisons, independent hypothesis investigation.

---

## 5. Budgets and Safety Rails

Every run declares before starting (all hard limits):

max model calls · max sub-agents · max concurrent workers · max tool calls · max wall-clock · max tokens · max cost · max retries · max graph writes · minimum evidence required for finalization.

On exhaustion, the run returns: best current artifact, completed work, unresolved issues, and stop reason. Fluent answers that hide partial failure are a defect class tracked in evaluation.

Additional rails:
- Protected files/paths are enforced by the execution plane, not by prompt instructions alone.
- All destructive graph operations are soft-deletes (`SUPERSEDES` edges).
- Human escalation policy is mandatory in every `program.md`.
- Metric-gaming guards: ratchet loops for model training also track memory, throughput, stability constraints; KG loops track resolution precision and query latency alongside extraction F1.

---

## 6. Delivery Phases and Exit Criteria

| Phase | Deliverable | Target | Exit Criterion |
|---|---|---|---|
| 1 | Ratchet loop engine + `program.md` + artifact store | Day 1–3 | Measured quality improvement on one task vs single-pass baseline |
| 2 | Tool layer (1 tool) | Day 3–5 | Tool reduces one measured error class |
| 3 | Planner + validator | Week 1–2 | Variable-path tasks complete; invalid plans rejected pre-execution |
| 4 | Multi-agent roles + artifact contracts | Week 2–4 | Role split beats single agent on the eval set |
| 5 | Knowledge graph pipeline + commit DAG service | Month 1–2 | Cross-session queries answered with cited edges; lineage queries work |
| 6 | Swarm engine + budgets | Month 2–3 | Wall-clock gain on a parallel workload with no quality loss |

Each phase ships only after its exit criterion is demonstrated on the evaluation harness — the progression is directional, not mandatory; stop at the level the workload justifies (see §8).

---

## 7. Evaluation Harness

### 7.1 Meta-Loop

The harness itself is a ratchet loop over the pipeline's own artifacts (extraction prompt, ontology, resolution policy, query serializer): propose one change → run against gold set → compute metrics → keep or revert.

### 7.2 Gold Sets

- Extraction gold set: ≥100 documents with hand-labeled entities/relations.
- Resolution gold set: alias clusters including adversarial cases (zero-overlap aliases like "Edwin Aldrin"/"Buzz Aldrin"; same-name distinct people).
- Query gold set: multi-hop questions with expected answers *and* expected edge paths; adversarial cases with misleading aliases, contradictory dates, disconnected paths.

### 7.3 Metrics by Layer (with known misreadings)

| Layer | Metrics | Guard Against |
|---|---|---|
| Extraction | entity/relation P, R, F1; schema-valid rate; cost; latency | High precision hiding missing entities |
| Resolution | pairwise P/R; compression ratio; false-merge rate; missed-merge rate; manual-review rate | Compression alone rewards over-merging |
| Graph | connected components; density; isolated-node trend | One component is not automatically good |
| Query | answer accuracy; cited-path validity; subgraph size | Fluent answers citing irrelevant edges |
| Workflow | task success; cost per success; wall-clock | More agents = more activity ≠ more value |
| Operations | recovery rate; correction rate; retry rates | Averages hiding catastrophic cases |

### 7.4 Production Monitoring (trends, not point scores)

Extraction rate by doc type · schema failure rate · compression trend · component-count changes (spike in isolated nodes → resolution regression; sudden drop → over-merging) · query latency · cited-edge validity · token cost · stale-entity count · graph-write failures · agent retry rates.

---

## 8. Decision Framework (When to Use What)

Answer six questions before selecting an architecture level:

1. **Can success be verified?** No → no autonomy; define a test/rubric/human gate first.
2. **Are steps stable?** Yes → chain. No → planner/orchestrator.
3. **Are subtasks independent?** Yes → parallelize. No → model dependencies, limit concurrent writes.
4. **Must alternative lineages stay alive?** Yes → commit DAG.
5. **Must facts survive the run?** Yes → persist artifacts + graph; never rely on transcript summaries.
6. **Is the cost/latency affordable?** Set budgets before adding workers.

**Do NOT build the knowledge graph when:** tasks are independent, no cross-session state is needed, answers come from one document, relations are fixed/simple, a relational table answers every query, provenance isn't needed, or extraction error would exceed traversal value.

---

## 9. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Metric gaming by ratchet loops | Multi-constraint evaluation (memory/throughput/stability); held-out sets |
| False entity merges contaminating traversals | Additive resolution, retained evidence, reversible merges, false-merge-rate metric |
| Correlated errors in parallel workers | Verification waves with different prompts/evidence/roles |
| Fragmentation degrading coherent tasks (architecture, narrative, coupled refactors) | Keep such tasks single-context; swarm only embarrassingly parallel work |
| Unbounded DAG growth | Pruning, archiving, summarization jobs (Phase 6+) |
| Biased/missing corpus → biased/missing graph | Provenance on every edge; corpus coverage reporting; graph preserves claims, never asserts truth |
| Swarm cost blowout (1,000-agent runs cost tens of dollars) | Hard budget declaration pre-launch; refuse launch without reducer |
| Amplified builder error (wrong objective/ontology at scale) | Human ownership of specs, quality bars, correction mechanisms; design review against §1.4 invariant |

---

## 10. Acceptance Test (System-Level)

The system passes v1 acceptance when, for a randomly sampled important output, an auditor can retrieve within the platform: the originating objective, the plan step, the artifact version, the supporting source(s), the graph path with edge IDs, the evaluator decision with rubric, and the bounded execution record (cost, latency, retries) — with zero reliance on any chat transcript.
