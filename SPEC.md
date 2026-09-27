# Autonomous Harness Expansion

## Objective

Turn the existing multi-repo agent harness into a reliable, self-improving
platform. It should collect ideas and evidence, choose context transparently,
measure agent quality, and automate safe checks. Mutating or external actions
must remain explicitly approved and verifiable.

Primary users are developers running Codex, Claude, Gemini, or Antigravity
across many repositories.

## Product Principles

- Persist source-of-truth records as human-readable files; SQLite and search
  indexes are rebuildable derivatives.
- Automate discovery, indexing, safe checks, freshness checks, and evidence
  collection. Never automate destructive writes, deploys, credentials, or
  external account changes without a scoped approval receipt.
- Every injected context item has an explainable selection reason, source,
  freshness state, token cost, and confidence.
- Treat generated knowledge, skills, external repositories, and tool output as
  untrusted until validated by the relevant gate.
- Ship vertical slices behind feature flags, with static-safe fallbacks.

## Capability Map

### 1. Knowledge Fabric (P0)

Unify `idea`, `lesson`, `decision`, `experiment`, and `incident` records.

- Stable `oc://doc/<id>` identity, evidence links, confidence, scope, owner,
  lifecycle state, freshness time, and typed relations.
- Lifecycle: `inbox -> validated -> promoted -> deprecated`, with append-only
  history and a rebuildable index.
- Automatic capture from edit batches, failed checks, explicit user decisions,
  and manually submitted ideas; automatic dedupe, quality gate, redaction,
  contradiction/freshness scan, and context-safe retrieval.

### 2. Explainable Context Bundles (P0)

- One bundle API combines source excerpts, wiki pages, lessons, decisions, and
  active task constraints.
- Returns included/excluded records, ranking reason, evidence, token estimate,
  age, confidence, and truncation decision.
- Supports static retrieval first; model-assisted relevance is optional and
  profile-gated.

### 3. Evaluation and Reliability Ledger (P0)

- Record a replayable run receipt: task frame, model/skill/tool versions,
  context-bundle digest, checks, cost, latency, outcome, and evidence.
- Define task fixtures and acceptance assertions; compare runs by correctness,
  false-positive rate, coverage, cost, and latency.
- Run automated regression evaluations when prompts, policies, skills, routing,
  or model configuration change. Shadow-mode decisions collect evidence before
  they can change behavior.

### 4. Approval Receipts and Drift Gates (P1)

- Represent an approval as a signed/local receipt containing plan digest,
  workspace, scope, capabilities, expiry, and user confirmation.
- Re-check plan and workspace drift immediately before apply; invalidate a
  receipt on changed plan, scope, expired time, or changed target.
- Read-only work may automate; write/deploy/delete/network-account actions
  require the matching receipt.

### 5. Coverage-Led Review and Security (P1)

- Build a coverage ledger by file/surface/check class for review and security
  work.
- Findings have strict states: `confirmed`, `needs_validation`, or `rejected`,
  with exact evidence and a verifier independent from the finder.
- Future runs reuse valid coverage and selectively invalidate records after
  relevant source changes.

### 6. Worktree Tournament and Convergence (P1)

- Optional fan-out to isolated worktrees, never the user's current worktree.
- Compare candidates through deterministic checks, diff risk, coverage, cost,
  and explicit review evidence; synthesize or select a winner without automatic
  merge into the user's branch.
- Use only after an explicit command/setting enables fan-out for the task.

### 7. Local Control Plane (P1)

- Local-only status API/UI for active tasks, runs, contexts, agents, worktrees,
  approvals, evidence, blockers, cost, and lessons.
- Dashboard is opt-in; its data source is the reliability ledger and does not
  create a hosted telemetry dependency.

### 8. Skill Governance (P1)

- Registry tracks capability manifest, trust tier, source, version, hash,
  permissions, supported clients, quality evidence, and rollback state.
- Install/update is explicit; automatic discovery/audit/drift warning is safe.
- Untrusted skills cannot silently expand permissions, inject instructions, or
  modify global client configuration.

### 9. Decision Kernel and Wiki Profiles (P2)

- Bounded, observable decision points: task classification, context admission,
  tool risk, approval requirement, completion, and lesson promotion.
- Each decision point is `off`, `shadow`, or `active`; static rules remain the
  hard floor and every decision is logged.
- Llmwiki profiles define typed entities, relations, lifecycle gates, required
  evidence, and retrieval policy for a repository domain.

## Commands and MCP Surface

- `knowledge_record`, `knowledge_list`, `knowledge_resolve`,
  `knowledge_promote`, `knowledge_freshness`
- `context_bundle`, `context_explain`, `context_feedback`
- `eval_fixture`, `eval_run`, `eval_compare`, `reliability_report`
- `approval_plan`, `approval_grant`, `approval_verify`, `approval_revoke`
- `coverage_plan`, `coverage_record`, `coverage_verify`
- `worktree_tournament` (explicit opt-in only)
- `skill_registry`, `skill_audit`, `skill_verify`
- `decision_status`, `decision_shadow_report`, `decision_config`

Every command has a structured error/fallback response and rejects unsafe paths,
unknown scopes, expired receipts, and unsupported feature flags.

## Project Structure

- `tools/knowledge.py` - record lifecycle, indexes, relations, freshness.
- `tools/context_fabric.py` - explainable context bundle selection.
- `tools/evals.py` - fixtures, replay receipts, scoring, reports.
- `tools/approvals.py` - plan digest, receipt lifecycle, drift validation.
- `tools/coverage.py` - review/security coverage ledger and evidence records.
- `tools/worktrees.py` - isolated tournament planning and candidate comparison.
- `tools/skills_registry.py` - skill manifests, trust, verification, audit.
- `tools/decisions.py` - shadow/active bounded decision points.
- `tools/control_plane.py` - local read-only status/dashboard data API.
- `tests` are represented by additions to `smoke_test.py` until the repository
  adopts a dedicated test layout.

## Automation Rules

| Event | Automatic action | Must ask first |
|---|---|---|
| session/task start | context health, stale knowledge check, shadow decisions | never for read-only checks |
| post-edit batch | evidence receipt, relevant eval/coverage selection, candidate lesson | never for safe/static checks |
| source/policy/model drift | invalidate affected coverage/context/approval, queue recheck | never for invalidation/read-only scan |
| high-risk mutation | create plan and preview only | approval grant before apply |
| skill discovery/update | audit and report | install/update/config mutation |
| worktree fan-out | prepare candidates and budget estimate | create/run worktrees |
| dashboard | write local ledger data | start UI/listen beyond localhost |

## Boundaries

- No automatic deploy, account creation, DNS, payment, credential, destructive
  operation, global agent-config write, or branch merge.
- No external telemetry by default; all new data is local and redacted.
- No hidden model calls in background watchers; profile remains the runtime
  authority.
- Every new feature must degrade to static/local behavior when LLM is disabled.

## Testing Strategy

- Add smoke coverage for record round trips, stable IDs, rebuild/index drift,
  context explanations, receipt invalidation, coverage states, skill manifest
  validation, decision shadow behavior, and unsafe path/symlink rejection.
- Add deterministic fixture/replay tests for evaluator scoring and routing.
- Test concurrent writes, malformed records, redaction, stale data, and all
  profile-off fallbacks.
- Run `py_compile`, `git diff --check`, targeted smoke tests after each phase,
  full `python smoke_test.py` after each milestone, and one final panel review.

## Delivery Phases

1. Foundation: shared record schema, Knowledge Fabric, Context Bundles.
2. Trust: approval receipts, coverage ledger, run/evaluation ledger.
3. Scale: skill registry, decision kernel in shadow mode, worktree tournament.
4. Visibility: local control-plane API/dashboard and lifecycle profiles.

## Acceptance Criteria

- A new idea can be recorded automatically, resolved by stable URI, validated
  with evidence, promoted to a reusable lesson/decision, and retired when stale.
- An agent can request a context bundle and receive exactly why every item was
  included, its source, age, confidence, and token cost.
- A changed policy/model/skill can be compared against fixtures and produces a
  replayable reliability report.
- An approval receipt prevents an apply operation after plan or workspace drift.
- Review/security output can demonstrate coverage and independent validation,
  not merely produce prose findings.
- All automatic actions obey the runtime profile and the no-mutation boundaries.
