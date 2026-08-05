# LazyAgent Branch Tournament Frontier Plan

**Status:** Draft for implementation  
**Target repo:** LazyAgent / Agent Harness  
**Goal:** Turn LazyAgent from a normal multi-agent review harness into a branch-tournament control plane that can explore multiple engineering directions, preserve lineage and evidence, synthesize useful loser ideas, and only claim "breakthrough" when it beats measurable baselines.

---

## 1. Executive Summary

The current LazyAgent stack already has strong foundations: runtime profiles, preflight lifecycle, `goal_runner`, `auto_trigger`, `panel_review`, cross-session coordination, run ledger, lesson memory, worktree helpers, FinOps, stale MCP janitor, and profile-gated agent policies.

This plan adds a new manager layer on top of those tools:

```text
User goal
-> preflight + run contract
-> business / market / technology discovery
-> candidate solution radar
-> POC branch shortlist
-> exploration brief
-> branch portfolio
-> worktree-isolated branch agents
-> artifact ledger + commit lineage
-> review/evaluation
-> frontier archive + Pareto selection
-> synthesis branch from loser ideas
-> council decision
-> selected patch + rollback manifest
-> knowledge claim / lesson promotion
```

The important shift is this: LazyAgent should not merely run Code A vs Code B. It should maintain a frontier of diverse high-quality engineering directions and learn reusable patterns from both winners and losers.

The second shift is equally important: LazyAgent should not only optimize around the codebase's current assumptions. For feature, architecture, UI/UX, product-flow, integration, performance, security, and platform decisions, it should first search for better solution classes and current technology patterns, then prove them with bounded POCs before allowing them to compete in the branch tournament.

---

## 2. What This Adds Beyond Code A/B

Traditional Code A/B:

```text
same prompt -> two implementations -> choose one
```

Branch Tournament Frontier:

```text
same goal
-> multiple hypotheses
-> different axes of exploration
-> scored by correctness, safety, simplicity, novelty, cost, reversibility
-> loser ideas archived
-> synthesis branch combines useful evidence
-> final winner must be traceable and reversible
```

Key difference:

- Code A/B finds the better answer among two nearby attempts.
- Branch Tournament Frontier searches a wider engineering space while staying bounded by profile, budget, safety, and rollback rules.

---

## 3. Design Principles

1. **Local-first:** P0/P1 use SQLite/JSONL/worktrees. Docker, Postgres, object store, and Neo4j are optional scale-out only.
2. **Profile always wins:** No branch, model, watcher, or frontier process may exceed the active LazyAgent profile.
3. **No hidden autonomy:** Every auto decision writes a decision artifact.
4. **No transcript as database:** Chat history is never the source of truth.
5. **Reducer before fan-out:** No branch fan-out without a reducer, scoring rubric, evidence contract, and budget.
6. **Exploration is controlled randomness:** Randomness must be seeded, scoped, reproducible, and recorded.
7. **Winner is not just highest score:** Winner must be on the Pareto frontier and pass hard gates.
8. **Loser wisdom is quarantined:** Loser ideas do not become global lessons unless used by a final passing winner.
9. **Main workspace is protected:** `git reset` is forbidden in main workspace; reset is allowed only inside isolated branch worktrees.
10. **Breakthrough requires proof:** No public claim without baseline comparison, reproducible seed, benchmark, ablation/counterfactual, and cost/latency report.
11. **Boring can win:** Existing, older, or current-stack technology wins whenever it is safer, cheaper, simpler, easier to operate, or equally effective with less migration risk.
12. **Git remote is the team source of truth:** Local LazyAgent ledgers protect one machine. Multi-user collaboration is decided against remote refs, base SHAs, PR/CI status, and revalidated diffs.
13. **Shared loser wisdom is curated, not ambient:** Other users may reuse loser ideas only through sanitized repo-shared or PR-shared idea cards. Local loser pools are never silently treated as team memory.

---

## 4. Architecture

### 4.1 Runtime Layers

```text
01 Run Contract
02 Worktree Engine
03 Agent Runner
04 Artifact Ledger
05 Commit Lineage DAG
06 Exploration Engine
07 Frontier Archive
08 Review Pipeline
09 Decision Council
10 Git Collaboration Guard
11 Knowledge Graph
12 Finalizer
```

### 4.2 Layer Responsibilities

| Layer | Responsibility | Reuse Existing LazyAgent? |
|---|---|---|
| Run Contract | Normalize goal, budget, protected files, reducer, stop policy | New manager layer over `preflight_trigger` |
| Solution Discovery | Find market patterns, technology candidates, and adoption risks | New manager layer over BA/market research |
| Worktree Engine | Isolate branch attempts | Reuse existing worktree helpers/tests |
| Agent Runner | Run strategy-specific sub-agents | Reuse `goal_runner` and agent CLI adapters |
| Artifact Ledger | Version plans, diffs, reviews, metrics, decisions | Extend `run_ledger` / local DB |
| Commit Lineage DAG | Track parent/child branch experiments | New local table/manifest |
| Exploration Engine | Generate diverse branch portfolio | New |
| Frontier Archive | Keep high-quality diverse elites by niche | New |
| Review Pipeline | Test, `auto_trigger`, `panel_review`, conflict check | Reuse existing tools |
| Decision Council | Vote, veto, synthesize, select winner | New manager layer over review/eval |
| Git Collaboration Guard | Detect remote drift, mixed LazyAgent/non-LazyAgent edits, PR/CI gates | New manager layer over git remote/branch/CI state |
| Knowledge Graph | Claims, provenance, contradictions, supersedes | Extend lessons/llmwiki |
| Finalizer | Apply selected patch, rollback, cleanup | New manager layer over git/checks |

---

## 5. Merge Compatibility With Current LazyAgent

### 5.1 Reuse Immediately

These existing capabilities can be used as-is or with small adapters:

- `preflight_trigger`
- `workflow_router`
- `goal_runner`
- `auto_trigger`
- `panel_review`
- `conflict_check`
- `coordination_*`
- `run_ledger`
- `lesson_curator`
- `mcp_process_janitor`
- `context_budget`
- `ask_codebase`
- isolated worktree helpers in test/sandbox code

### 5.2 New Manager Tools

Add new MCP tools rather than stuffing tournament logic into old tools:

```text
branch_tournament_plan
branch_tournament_start
branch_tournament_status
branch_tournament_continue
branch_tournament_finalize
branch_tournament_cleanup
branch_select_winner
branch_extract_patches
branch_artifact_record
branch_lineage_query
branch_knowledge_claim
branch_context_pack
branch_solution_radar
branch_technology_discovery
branch_candidate_poc
branch_adoption_score
branch_frontier_archive
branch_pareto_status
branch_meta_controller
branch_git_collaboration_guard
branch_remote_drift_check
branch_pr_gate
```

### 5.3 Conflict Guards

| Existing Feature | Conflict Risk | Guard |
|---|---|---|
| Auto-watch | Watcher may review tournament runtime/worktree files | Main auto-watch only post-checks normal repo files; ignore `.harness_tournament/**`, `.harness_worktrees/**`, DB/log/heartbeat. Tournament diff collectors scan branch worktrees explicitly by `run_id + branch_id` |
| Lessons | Loser ideas could pollute global memory | Loser ideas stay quarantined until final passing winner uses them |
| FinOps | Costs may be counted per repo only, not branch/run | Aggregate by `run_id`, `generation`, `branch_id` |
| Coordinator | Parallel branch sessions may block each other | Lock by `worktree_root + branch_id`; final merge locks main workspace |
| Panel review | Single-flight may collapse branch reviews | Include `run_id + branch_id + diff_hash` in single-flight key |
| Janitor | May kill active branch worker | Heartbeat includes `run_id`, `branch_id`, `parent_pid`, `worktree_root` |
| Goal state | Old goal may leak into new branch | Branch prompt carries explicit `run_contract_id` and `branch_id`; stale goals ignored |
| Market research | Research may turn into unbounded browsing or generic trend chasing | Research is profile-gated, source-capped, domain-scoped, and must output candidate solution cards |
| New technology adoption | New dependency may create lock-in, migration cost, security exposure, or unsupported runtime | Candidate cannot enter tournament without adoption score, POC scope, rollback path, and dependency risk check |
| Git remote drift | Another human or agent pushes while tournament is running | Record `base_remote_ref` + `base_sha` at start; fetch before review/finalize; stale base forces rebase/merge and full re-evaluation |
| Non-LazyAgent user edits | A teammate can push or merge without LazyAgent artifacts | Treat as `external_actor`; infer only from git diff/commit metadata/PR/CI, never from missing harness state |
| Multi-machine LazyAgent | Local coordinator DB cannot see another machine | Use git remote/PR checks as cross-machine truth; optional shared artifacts are additive, not required for correctness |
| Direct main merge | Harness cannot block someone bypassing it | Require branch protection/CI checks for team repos; LazyAgent must refuse direct finalize when target branch policy cannot be verified |
| Shared artifacts | Local `.harness_*` data may be mixed with repo-owned docs | Classify artifacts as local-only, repo-shared, or remote-shared; never require non-LazyAgent users to maintain harness local DB |
| Shared loser wisdom | Useful loser ideas may be invisible across machines, or unsafe ideas may poison future runs | Share only sanitized `loser_idea_card` artifacts through repo/PR channels; require source commit, author/run metadata, risk label, expiry, and curator gate before injection |

---

## 6. Run Contract

LazyAgent should not require the user to write `program.md`. Instead, the harness generates a run contract from preflight/profile/task.

```yaml
tournament_run_contract:
  generated_by: preflight_trigger
  user_written_program_md_required: false
  objective: normalized_user_goal
  mutable_files: from_preflight_or_empty
  mutable_files_empty_semantics:
    empty_list_never_means_unbounded_repo: true
    if_preflight_cannot_derive_scope: blocked_needs_clarification
    repo_except_protected_allowed_only_with_decision_artifact: true
  protected_files:
    - .env*
    - migrations/**
    - infra/**
    - user_dirty_files
  git_collaboration:
    enabled_if_git_repo: true
    remote_mode:
      none: local_git_repo_without_usable_remote_ref
      remote_backed: repo_has_target_remote_and_tracking_branch
      remote_available_non_tracking: detached_or_non_tracking_branch_with_explicit_or_discoverable_target_remote_ref
    target_remote: origin
    target_branch: current_tracking_branch_or_default_branch
    base_remote_ref: refs/remotes/origin/main_or_tracking
    base_sha: git_rev_parse_base_remote_ref_at_run_start
    local_head_at_start: git_rev_parse_HEAD_at_run_start
    remote_available_modes:
      - remote_backed
      - remote_available_non_tracking
    remote_fetch_required_when_remote_available:
      - run_start
      - before_branch_review
      - before_council_decision
      - before_finalize
      - before_local_patch_conflict_check
      - before_local_patch_apply
    remote_fetch_skipped_when_remote_mode_none: true
    remote_mode_none_record:
      - local_head
      - dirty_tree_hash
      - user_dirty_files
      - records_not_finalized_against_remote
    remote_moved_policy:
      branch_review_before_move_is_stale: true
      require_rebase_or_merge_latest_target: true
      require_rerun_tests_auto_trigger_panel_or_profile_fallback: true
      stale_result_cannot_finalize: true
    external_actor_policy:
      missing_lazyagent_artifacts_is_not_an_error: true
      infer_changes_from_git_diff_commit_pr_ci_only: true
      non_lazyagent_user_is_recorded_as_external_actor: true
    finalize_target:
      prefer_pr_for_team_repo: true
      direct_apply_allowed_only_if:
        - target_branch_policy_verified
        - remote_not_moved_since_last_fetch
        - main_workspace_clean_or_dirty_files_excluded
        - final_checks_passed_after_latest_remote_sync
      local_patch_apply_without_finalize_allowed_only_if:
        - record_not_finalized_against_remote
        - one_of:
            - remote_mode_remote_available_and_fetched_latest_remote_and_conflict_check_against_latest_remote_passed
            - remote_mode_none_and_conflict_check_against_local_head_and_dirty_files_passed
        - one_of:
            - single_user_repo_and_remote_drift_resolved
            - user_explicitly_requests_local_only_patch_application_and_detached_or_non_tracking_branch
  protected_files_override_policy:
    migrations:
      default: protected
      may_enter_mutable_files_only_if:
        - explicit_user_approval_in_current_prompt
        - migration_safety_artifact_exists
        - rollback_or_forward_fix_plan_exists
      otherwise: reject_tournament_branch
    env_and_secrets:
      override_allowed: false
  metric:
    primary: score_contract
    direction: maximize
  reducer:
    required_before_spawn: true
    winner_selection_contract: council_contract
    evidence_contract: evaluation_record
  budget:
    source: runtime_profile_caps
    hard_limits_required: true
  escalation:
    policy: sensitive_or_insufficient_goal
  stop:
    - budget_exhausted
    - no_score_gain
    - winner_stable
    - explicit_user_stop
```

### Preconditions For Autonomy

All must hold before spawning branches:

- Success can be verified by test, rubric, static check, review, or explicit human gate.
- Action is reversible in isolated worktree or rollback manifest.
- Run has short horizon, timeout, and hard budget.
- Environment is bounded: protected files, scoped tools, no secret/env leakage.
- Reducer contract exists.

---

## 6A. Solution Discovery And Technology Radar

This layer is what turns Branch Tournament Frontier from "try several implementations" into "find the best solution class first".

It runs before branch portfolio generation only when the active profile allows the required depth. For `off`, `light`, and `standard`, it returns a deterministic static checklist only: no web, no LLM, no candidate artifacts, no POC artifacts, and no branch workers. From `balanced` upward, it can produce research-backed candidates and tournament branches within profile caps.

It is considered when the task might benefit from outside knowledge:

- New feature, product workflow, module, API, data model, integration, or platform decision.
- UI/UX change where market patterns, competitor flows, or accessibility conventions matter.
- Performance, security, observability, scaling, or reliability work where mature tools may exist.
- User explicitly asks for "best way", "new technology", "market", "competitor", "modern", "enterprise", "production", or "architecture".

It does not run for tiny bugfixes, typo changes, local refactors, formatting-only work, or prompts like `check`, `ok`, `push git`.

### 6A.1 Discovery Lifecycle

```text
user_goal
-> ba_discovery
-> technology_and_market_research
-> candidate_solution_cards
-> adoption_score
-> bounded_poc_plan
-> branch_tournament_portfolio
```

The output must be small enough to guide the coding agent, not a research essay.

### 6A.2 BA Discovery Gate

```yaml
ba_discovery_gate:
  required_before_research_when:
    - domain_or_acronym_is_ambiguous
    - target_user_unknown
    - company_type_unknown
    - success_metric_unknown
    - regulated_or_sensitive_domain_possible
  blocking_questions_max: 3
  block_if_missing:
    - business_goal
    - primary_actor
    - success_metric_or_acceptance_signal
  examples:
    ambiguous_prompt: "I want a catalog system for EMS"
    action: ask_clarification_before_market_research
  output:
    - ba_brief
    - actors
    - core_jobs_to_be_done
    - acceptance_criteria
    - assumptions
    - out_of_scope
```

This prevents the harness from researching the wrong market just because an acronym has several meanings.

### 6A.3 Technology And Market Research Contract

```yaml
technology_market_research_contract:
  profile_gated: true
  active_profile_off:
    branch_tournament_plan_behavior: static_checklist_only
    branch_tournament_start_continue_finalize_behavior: blocked_profile_off
    no_web_or_llm: true
    candidate_solution_cards: 0
    branch_workers: 0
  profile_mode:
    off: static_checklist_only
    light: static_current_stack_only
    standard: static_baseline_and_smallest_safe_change_only
    balanced: bounded_research
    review: bounded_research
    heavy: bounded_research_plus_poc
    max: bounded_research_plus_poc
  source_policy:
    prefer:
      - official_docs
      - vendor_architecture_guides
      - mature_open_source_repositories
      - recent_release_notes
      - benchmark_or_case_study_with_methodology
    avoid:
      - unsourced_blog_claims
      - copied_competitor_ui
      - hype_without_adoption_signal
      - abandoned_projects
  source_caps_by_profile:
    light: 0
    standard: 0
    balanced: 3
    review: 5
    heavy: 8
    max: 12
  recency_rule:
    unstable_technology_claims_must_be_checked_currently: true
    stale_claim_requires_timestamp_label: true
  output_must_include:
    - market_scan_summary
    - candidate_solution_cards
    - reject_list
    - open_risks
    - benchmark_or_poc_plan
  profile_zero_source_semantics:
    off: static_checklist_only_no_candidate_artifacts
    light: static_checklist_only_no_candidate_artifacts
    standard: static_checklist_only_no_candidate_artifacts
  research_backed_candidate_artifacts_allowed_from_profile: balanced
```

Research is allowed, and sometimes expected, to say "stay with the current stack" when that is the best choice. Novelty is a bonus only when it reduces risk, cost, complexity, latency, or user friction. Older technology is not penalized for being old; it is penalized only when it is insecure, unsupported, incompatible, too costly, or blocking the user goal.

### 6A.3.1 Boring Technology Can Win

The discovery layer must treat older/current technology as a first-class candidate, not as a fallback after new technology fails.

```yaml
boring_technology_can_win:
  principle: old_or_current_stack_wins_when_evidence_is_better
  current_stack_candidate_required: true
  new_technology_bias_forbidden: true
  old_technology_can_win_if:
    - equal_correctness_with_lower_migration_risk
    - better_security_or_compliance_fit
    - lower_operational_complexity
    - lower_cost_or_latency
    - better_team_or_repo_fit
    - easier_debugging_and_rollback
    - mature_ecosystem_beats_unproven_novelty
  tie_breaker_order:
    - fewer_new_dependencies
    - lower_lock_in
    - simpler_runtime
    - clearer_test_surface
    - easier_user_recovery
  decision_artifact_must_state:
    - why_current_stack_won_or_lost
    - what_new_options_were_considered
    - what_evidence_changed_or_confirmed_the_decision
```

### 6A.4 Candidate Solution Card

Every candidate technology, architecture, or product pattern becomes a compact card.

```yaml
candidate_solution_card:
  candidate_id: stable_hash
  candidate_type:
    - current_stack_baseline
    - mature_library
    - new_framework_or_service
    - architecture_change
    - product_flow_pattern
    - hybrid_solution
    - no_new_dependency
  problem_fit: required
  hypothesis: required
  sources:
    min_when_research_enabled: 1
    cite_artifact_ids: true
  adoption_requirements:
    runtime_support: required
    license: required
    security_posture: required
    maintenance_signal: required
    migration_effort: required
    rollback_path: required
  proof_plan:
    poc_scope: small_vertical_slice
    benchmark_metric: required_if_performance_or_cost_claim
    user_flow_metric: required_if_ui_or_product_claim
    compatibility_check: required
  forbidden:
    - choose_because_new_or_popular_only
    - introduce_unbounded_platform_rewrite
    - require_secret_or_prod_access_for_poc
```

### 6A.5 Candidate Radar Mix

```yaml
candidate_radar_mix:
  baseline_candidates_by_profile:
    off: []
    light: []
    standard: []
    balanced_plus:
      - current_stack_baseline
      - smallest_safe_change
  include_when_relevant:
    - mature_library_or_tool
    - divergent_architecture
    - no_new_dependency_simplification
    - product_or_ux_pattern
    - security_or_reliability_pattern
  max_candidates_by_profile:
    off: 0
    light: 0
    standard: 0
    balanced: 3
    review: 4
    heavy: 5
    max: 7
  candidates_above_profile_cap: reject_preflight
  duplicate_candidate_semantics:
    same_tool_same_architecture_same_files: duplicate_rejected
    same_tool_different_adoption_strategy: allowed_if_hypothesis_differs
```

For `balanced` and above, when research-backed candidate generation runs, the baseline current-stack candidate is mandatory before any non-baseline candidate. A shiny new technology must beat the boring path, not merely look more interesting. For `off`, `light`, and `standard`, this requirement is represented only as static checklist text, not as candidate artifacts.

### 6A.6 Adoption Score

```yaml
adoption_score:
  correctness_fit: 20
  user_or_business_fit: 15
  maintainability: 15
  security_and_compliance: 15
  migration_effort_inverse: 10
  runtime_compatibility: 10
  cost_and_latency: 10
  ecosystem_maturity: 5
  hard_fail:
    - incompatible_license
    - abandoned_or_unmaintained_for_production
    - no_rollback_path
    - requires_production_secret_for_poc
    - breaks_profile_budget
    - fails_security_baseline
  new_technology_bonus_cap: 10
  new_technology_bonus_requires:
    - measurable_win_over_current_stack
    - smaller_or_safer_long_term_design
    - clear_migration_path
```

### 6A.7 POC Branch Gate

```yaml
poc_branch_gate:
  required_for:
    - new_dependency
    - new_architecture_boundary
    - new_external_service
    - claims_of_performance_or_cost_improvement
  isolated_worktree_only: true
  default_scope:
    - one_vertical_slice
    - one_integration_point
    - one_test_or_benchmark
  cannot_touch:
    - .env*
    - production_config
    - global_agent_profile
  migrations_policy:
    default: forbidden
    allowed_only_with:
      - explicit_user_approval_in_current_prompt
      - migration_safety_artifact
      - rollback_or_forward_fix_plan
  exit_status:
    pass: candidate_enters_tournament
    fail: candidate_becomes_loser_idea_card
    blocked: ask_user_if_sensitive_business_decision_or_insufficient_goal
```

### 6A.8 Research To Tournament Bridge

```yaml
research_to_tournament_bridge:
  branch_axes_generated_from:
    - candidate_solution_cards
    - uncertainty_axes
    - baseline_solution_path
  required_branch_types_when_research_ran:
    balanced:
      - baseline_current_stack
      - best_non_baseline_candidate
    review:
      - baseline_current_stack
      - best_adoption_score_candidate
      - lowest_migration_candidate
    heavy:
      - baseline_current_stack
      - best_adoption_score_candidate
      - lowest_migration_candidate
      - highest_novelty_candidate
    max:
      - baseline_current_stack
      - best_adoption_score_candidate
      - lowest_migration_candidate
      - highest_novelty_candidate
      - product_or_security_candidate
  required_branch_type_dedupe:
    baseline_current_stack_satisfies: current_stack_baseline
    lowest_migration_candidate_may_satisfy: smallest_safe_change
    best_adoption_score_candidate_may_equal_baseline: true
    if_required_mix_exceeds_profile_cap: defer_lowest_priority_branch_to_next_generation_or_reject_preflight
    defer_requires_decision_artifact: true
  branch_slot_reconciliation:
    branch_type_and_exploration_axis_share_same_slot: true
    branch_metadata_must_record:
      - branch_type
      - exploration_axis
      - candidate_id_or_baseline_marker
      - why_this_slot_satisfies_required_type_and_axis
    balanced_example:
      slot_1:
        branch_type: baseline_current_stack
        exploration_axis: conservative
      slot_2:
        branch_type: best_valid_non_baseline_or_smallest_safe_change
        exploration_axis: test_repro
    if_combined_required_set_exceeds_profile_cap:
      - merge_compatible_type_axis_pairs_first
      - defer_lowest_priority_remaining_branch_with_decision_artifact
      - reject_preflight_if_required_coverage_cannot_be_represented_safely
  no_valid_non_baseline_candidate:
    never_choose_failed_candidate: true
    balanced_fallback:
      slot_1: baseline_current_stack
      slot_2: smallest_safe_change_or_test_repro_inside_current_stack
      decision_artifact: all_non_baseline_candidates_failed_adoption_gate
    review_heavy_max_fallback:
      prefer_current_stack_variants_over_failed_new_technology: true
      may_stop_after_baseline_if_no_safe_second_branch: true
      status_if_no_safe_branch_possible: blocked_no_valid_non_baseline_candidate
  research_branch_cap_by_profile:
    off: 0
    light: 0
    standard: 0
    balanced: 2
    review: 4
    heavy: 5
    max: 7
  scheduling_when_research_branch_count_exceeds_default:
    allowed_only_up_to_research_branch_cap: true
    keep_max_parallel_branches: true
    run_extra_branches_sequentially: true
  optional_branch_types:
    - highest_novelty_candidate
    - security_adversarial_candidate
    - product_flow_candidate
  branch_prompt_must_include:
    - candidate_id
    - hypothesis
    - adoption_score
    - proof_plan
    - explicit_non_goals
    - rollback_path
  branch_prompt_must_not_include:
    - raw_secret_values
    - whole_research_transcript
    - unverified_hype_claims
```

### 6A.9 Decision Rule For New Technology

```yaml
new_technology_decision_rule:
  default_bias: current_stack_until_proven_better
  old_or_current_technology_can_win: true
  age_is_not_a_negative_signal_by_itself: true
  can_win_only_if:
    - passes_all_hard_gates
    - beats_baseline_on_relevant_metric
    - migration_effort_is_acceptable
    - rollback_path_is_tested_or_trivial
    - long_term_maintenance_risk_is_recorded
  if_scores_close:
    prefer:
      - fewer_dependencies
      - less lock_in
      - simpler_operational_model
      - clearer_test_surface
      - existing_team_familiarity
      - current_stack_compatibility
  keep_old_technology_when:
    - it_beats_new_candidate_on_score_contract
    - it_has_lower_operational_risk
    - it_has_better_team_fit
    - migration_cost_exceeds_measured_benefit
    - new_candidate_only_wins_on_novelty
  reject_new_technology_when:
    - no_clear_user_or_business_win
    - no_clear_engineering_win
    - maintenance_or_security_risk_is_higher
    - benchmark_is_equal_or_worse_than_baseline
    - adoption_score_delta_is_within_noise
  final_decision_artifact_required: true
```

The council should phrase this as: "best proven solution wins", not "newest solution wins".

---

## 7. Exploration Engine

Exploration is the core improvement over Code A/B.

### 7.1 Exploration Brief

```yaml
exploration_brief:
  generated_before_spawn: true
  objective: normalized_user_goal
  current_assumption: baseline_solution_path
  uncertainty:
    - root_cause_location
    - best_module_boundary
    - best_api_or_ui_shape
    - cheapest_safe_fix
  exploration_axes:
    - conservative
    - architecture
    - deletion_simplification
    - test_repro
    - ux_product_flow
    - performance_cost
    - adversarial_security
  forbidden:
    - secret_or_env_change
    - production_side_effect
    - unbounded_rewrite
    - profile_budget_override
```

### 7.2 Branch Portfolio

```yaml
branch_portfolio:
  required_mix_by_profile:
    off: {}
    light: {}
    standard: {}
    balanced:
      conservative: 1
      test_repro: 1
    review:
      conservative: 1
      divergent_architecture: 1
      deletion_simplification: 1
    heavy:
      conservative: 1
      divergent_architecture: 1
      adversarial_security: 1
      deletion_simplification: 1
    max:
      conservative: 1
      divergent_architecture: 1
      divergent_product_flow: 1
      adversarial_security: 1
      deletion_simplification: 1
  post_generation_synthesis:
    review: optional_when_top_loser_ideas_exist
    heavy: required_when_top_loser_ideas_exist
    max: required_after_each_generation_review
  no_duplicate_axis_in_same_generation: true
  require_hypothesis_before_code: true
```

### 7.2.1 Branch Diversity Contract

Branch fan-out is valuable only when branches represent genuinely different solution paths. The portfolio builder must reject sibling branches that merely rephrase the same approach.

```yaml
branch_diversity_contract:
  branch_must_differ_on_at_least_two:
    - solution_class
    - technology_or_dependency_choice
    - architecture_boundary
    - data_model_or_api_shape
    - ui_or_product_flow
    - test_or_repro_strategy
    - performance_or_cost_strategy
    - security_failure_model
    - migration_or_rollback_strategy
  required_named_branch_archetypes:
    baseline_current_stack:
      purpose: prove_the_boring_path
      can_win_final: true
    smallest_safe_change:
      purpose: minimize_blast_radius
      can_win_final: true
    divergent_architecture:
      purpose: challenge_current_module_boundary
      can_win_final: true
    alternate_technology:
      purpose: test_a_different_library_service_or_runtime_pattern
      can_win_final: true
      requires_candidate_solution_card: true
      requires_poc_when_new_dependency: true
    product_or_ux_flow:
      purpose: test_a_different_user_journey_or_interaction_model
      can_win_final: true
    adversarial_security_or_failure:
      purpose: solve_the_same_goal_from_failure_and_abuse_cases
      can_win_final: true
  reject_as_duplicate_if:
    - same_solution_class_same_files_same_test_strategy
    - only_prompt_wording_changed
    - same_dependency_same_architecture_same_migration_path
    - no_unique_hypothesis
  allow_same_file_overlap_only_if:
    - hypothesis_differs
    - patch_shape_differs
    - reviewer_can_compare_tradeoffs
  council_must_compare:
    - why_each_branch_exists
    - what_it_proves
    - why_it_won_or_lost
    - whether_loser_ideas_should_be_synthesized
```

### 7.3 Controlled Randomness

```yaml
controlled_randomness:
  seed_formula: hash(run_id, generation, branch_index, axis)
  recorded_in_artifact_ledger: true
  same_tuple_reproduces_same_strategy: true
  different_branch_index_produces_different_seed: true
```

### 7.4 Diversity Gate

Reject branch before spawn if:

- Missing hypothesis.
- Duplicate sibling axis.
- Same files + same plan as sibling.
- Only prompt wording changed.
- Protected files touched.
- Budget over profile cap.

At least two must differ:

- Files/modules.
- Architecture assumption.
- Solution class or technology choice.
- Test strategy.
- User/API/UI flow.
- Failure model.

### 7.5 Novelty Score

```yaml
novelty_score:
  weight_in_total_score: 15
  raw_score_max: 22
  total_score_contribution: min(15, max(0, raw_signal_sum + penalty_sum))
  hard_fail_penalties_override_clamp: true
  hard_fail_order:
    evaluate_hard_fail_penalties_before_numeric_sum: true
    if_hard_fail_present:
      verdict: hard_fail
      novelty_contribution: 0
  signals:
    new_root_cause_found: 5
    different_file_path_coverage: 3
    simpler_solution_surface: 3
    new_test_or_repro_angle: 3
    better_product_or_api_shape: 4
    useful_loser_extractable_idea: 4
  penalties:
    random_without_hypothesis: -8
    large_rewrite_without_evidence: -10
    duplicates_sibling_strategy: -6
    touches_protected_surface: hard_fail
  loser_can_win_memory_even_if_patch_loses: true
```

---

## 8. Frontier Search Layer

Exploration alone still tends to pick one winner too early. The frontier layer keeps a map of diverse high-quality attempts.

### 8.1 Quality-Diversity Archive

Inspired by MAP-Elites-style quality diversity.

```yaml
quality_diversity_archive:
  algorithm_family: map_elites_style
  niche_dimensions:
    - axis
    - files_or_modules
    - risk_profile
    - solution_shape
    - test_strategy
    - cost_band
  keep_per_niche:
    best_correctness: 1
    best_simplicity: 1
    best_novelty: 1
  update_rule:
    replace_only_if_pareto_better_or_more_novel: true
  archive_not_context_dump: true
  retrieval:
    max_elites_per_generation: 6
    require_artifact_ids: true
```

### 8.2 Pareto Frontier

```yaml
pareto_frontier:
  objectives:
    - correctness
    - safety
    - simplicity
    - novelty
    - cost
    - latency
    - reversibility
  dominance:
    hard_fail_never_dominates: true
    lower_cost_can_tie_break: true
    simpler_patch_can_beat_higher_score: true
  council_selection:
    choose_from_frontier_only: true
    off_frontier_branch_can_only_contribute_idea_card: true
  final_winner_requires:
    - hard_gates_clean
    - traceability_complete
    - rollback_manifest_ready
```

### 8.3 Frontier Archive Record

```yaml
frontier_archive_record:
  elite_id: stable_hash
  elite_version: monotonic_required
  niche_key:
    axis: required
    module: required
    risk_band: required
    solution_shape: required
    test_strategy: required
    cost_band: required
  branch_id: required
  artifact_ids: required
  pareto_vector:
    correctness: 0_to_100
    safety: 0_to_100
    simplicity: 0_to_100
    novelty: 0_to_100
    cost: lower_is_better
    latency: lower_is_better
    reversibility: 0_to_100
  atomic_upsert:
    key: niche_key
    empty_niche_expected_version: null
    insert_if_absent_requires_expected_null: true
    expected_current_elite_version_required: true
    storage_requirements:
      canonical_serialized_niche_key: true
      unique_index_on_niche_key: true
      sqlite_transaction_mode: BEGIN_IMMEDIATE
      update_requires_expected_version_match: true
      concurrent_empty_insert_allows_exactly_one_winner: true
    deterministic_tie_breakers:
      - dominates_pareto_vector
      - lower_risk
      - lower_cost
      - earlier_artifact_sequence
    artifact_sequence:
      assigned_transactionally_by_artifact_ledger: true
      monotonic_per_run: true
      hash_id_must_not_be_used_as_time_order: true
    stale_writer_records_rejected_edge: true
    append_only_replacement_history: true
  archived_loser_allowed: true
  inject_as_context_only_by_id: true
```

### 8.4 Meta-Controller

```yaml
meta_controller_policy:
  inputs:
    - pareto_frontier_delta
    - novelty_trend
    - repeated_failure_classes
    - cost_per_success
    - branch_timeout_rate
  cold_start:
    if_no_prior_frontier_or_evaluation:
      choose: bounded_explore
      only_if:
        - reducer_contract_valid
        - branch_portfolio_valid
        - budget_valid
      otherwise: blocked
  choose_next_mode:
    exploit_if:
      winner_stable_for: 2
      novelty_trend: flat
    explore_if:
      correctness_stuck: true
      frontier_has_empty_niches: true
    simplify_if:
      cost_per_success_high: true
      diff_size_rising: true
    stop_if:
      budget_low_or_no_frontier_gain: true
  writes_decision_artifact: true
```

---

## 9. Synthesis Branch

The system should not only pick the current best branch. After each generation, it should synthesize top evidence from losers.

```yaml
synthesis_branch_contract:
  created_after: generation_review
  input_artifacts:
    - winner_diff
    - top_loser_idea_cards
    - rejected_risks
    - novelty_findings
    - unresolved_issues
  max_loser_ideas: 8
  max_patch_candidates: 3
  output_artifacts:
    - combined_patch_candidate
    - extracted_tests
    - kept_design_decisions
    - discarded_reasoning
  must_rerun:
    - tests
    - auto_trigger
    - panel_review_if_profile_allows
  cannot_auto_finalize_if:
    - split_vote
    - unresolved_medium_plus_finding
    - conflict_with_user_dirty_files
```

---

## 9A. Decision Council

The council is the reducer. It decides which branch wins, which loser ideas are worth extracting, and whether another generation is justified.

```yaml
council_contract:
  input_artifacts:
    - run_contract
    - branch_diversity_contract
    - candidate_solution_cards_when_any
    - branch_plans
    - branch_diffs
    - evaluation_records
    - panel_reviews
    - test_results
    - rollback_manifests
    - loser_idea_cards
  voters:
    - correctness_reviewer
    - security_reviewer
    - maintainability_reviewer
    - product_or_ba_reviewer_when_relevant
    - cost_latency_reviewer_when_relevant
  hard_vetoes:
    - failing_required_tests
    - high_or_critical_security_finding
    - missing_rollback_path
    - new_dependency_without_poc
    - protected_file_violation
    - branch_duplicate_disguised_as_exploration
    - traceability_incomplete
  winner_selection:
    choose_from_pareto_frontier_only: true
    highest_total_score_is_not_sufficient: true
    current_or_old_technology_can_win: true
    new_technology_can_win_only_with_evidence: true
    if_scores_close_prefer:
      - fewer_dependencies
      - lower_lock_in
      - simpler_runtime
      - lower_migration_effort
      - stronger_rollback_story
  loser_wisdom:
    extract_useful_ideas_even_from_losing_branches: true
    synthesis_branch_required_when_top_loser_ideas_change_winner_quality:
      review: optional
      heavy: required
      max: required
  ask_user_only_when:
    - sensitive_business_decision
    - insufficient_goal_or_domain_context
    - destructive_or_irreversible_change
    - explicit_user_preference_needed_between_valid_tradeoffs
  decision_artifact_required:
    must_state:
      - winning_branch_id
      - winning_solution_class
      - winning_technology_choice
      - remote_mode
      - local_head_verified
      - dirty_tree_hash
      - records_not_finalized_against_remote_when_remote_mode_none
      - why_each_major_branch_lost
      - loser_ideas_kept
      - benchmark_or_evidence_summary
      - rollback_path
      - whether_more_generations_were_skipped_and_why
    required_when_remote_backed:
      - council_verified_remote_ref
      - council_verified_remote_head_sha
      - remote_fetch_artifact_id
      - remote_fetch_timestamp
    required_when_remote_mode_none:
      - remote_mode_none
      - local_head_verified
      - dirty_tree_hash
      - records_not_finalized_against_remote
```

---

## 10. Artifact Ledger

### 10.1 Artifact Record

```yaml
artifact_record:
  artifact_id: stable_hash
  artifact_id_hash_domain:
    formula: sha256(canonical_json({domain: "lazyagent-artifact-v1", run_id: run_id, branch_id: branch_id_or_null, type: type, artifact_sequence: artifact_sequence, payload: payload_without_artifact_id_version_timestamps}))
    content_hash_for_dedupe: sha256(canonical_json(payload_without_run_branch_artifact_sequence_version_timestamps))
    identical_content_across_runs_gets_different_artifact_id: true
    identical_content_same_run_new_version_gets_different_artifact_id: true
    content_hash_remains_same_for_identical_payload: true
  run_id: tournament_run_id
  branch_id: optional
  type:
    - run_contract
    - ba_brief
    - market_scan
    - technology_radar
    - candidate_solution_card
    - adoption_score
    - poc_result
    - plan
    - diff
    - review
    - metric
    - decision
    - patch_candidate
    - rollback_manifest
    - knowledge_claim
  version: monotonic
  artifact_sequence: monotonic_per_run_transactional
  source:
    tool: tool_name
    agent: agent_id
    commit: git_hash
  immutable_after_write: true
  supersedes: optional_artifact_id
  append_only_edges:
    - SUPERSEDES
  secret_redaction_before_write_and_prompt_pack:
    required: true
    redact_patterns:
      - api_key_token_secret_password_authorization
      - bearer_tokens
      - private_keys
      - connection_strings
      - url_userinfo_credentials
      - sensitive_url_query_params_token_key_secret_code_password_sig
      - basic_auth_urls
      - postgres_redis_mysql_mongo_connection_urls
    write_security_metadata:
      secret_redacted: boolean
      redaction_pattern_ids: []
    block_finalization_if_candidate_introduces_secret: true
```

### 10.2 Traceability Invariant

```yaml
traceability_invariant:
  every_important_output_links_to:
    - objective
    - run_contract
    - ba_brief_when_required
    - candidate_solution_when_research_ran
    - plan_step
    - artifact_version
    - source_or_inference_marker
    - evaluator_decision
    - execution_record
  reject_if:
    - output_only_exists_in_chat
    - no_rubric_for_evaluation
    - no_source_for_claim
    - no_budget_record_for_run
```

---

## 11. Commit Lineage DAG

```yaml
commit_lineage_node:
  branch_id: required
  parent_branch_id: optional
  commit_hash: required_after_candidate_commit
  hypothesis: required
  strategy: required
  diff_hash: required
  metric_score: optional
  status:
    - active
    - kept
    - discarded
    - crashed
    - extracted
  links:
    artifacts: []
    evaluations: []
    message_posts: []
  reset_allowed_only_inside_isolated_worktree: true
```

---

## 12. Knowledge Claims And Lessons

### 12.1 Knowledge Claim

```yaml
knowledge_claim_contract:
  claim_id: stable_hash
  text: required
  source_edge_required: true
  inference_allowed_if_marked: true
  confidence: 0_to_1
  provenance:
    run_id: required
    artifact_id: required
    branch_id: optional
  edges:
    - SUPPORTED_BY
    - CONTRADICTS
    - SUPERSEDES
  promotion:
    loser_claim: quarantine
    winner_used_claim: eligible_after_final_pass
    global_lesson: curator_gate_required
```

### 12.2 Graph Context Builder

```yaml
graph_context_builder:
  resolve_task_entities: true
  max_hops: 2
  allowed_edges:
    - PRODUCED
    - EVALUATED_BY
    - SUPPORTED_BY
    - SUPERSEDES
    - CONTRADICTS
  include:
    - current_artifact_versions
    - recent_verified_claims
    - conflicts_and_uncertainty
    - stable_edge_ids
  forbidden:
    - whole_graph_dump
    - full_loser_diff_dump
    - transcript_as_source_of_truth
```

---

## 13. Evaluation

### 13.1 Score Contract

```yaml
score_contract:
  tests:
    all_pass: 30
    relevant_pass_but_optional_fail: 18
    no_tests_found_static_ok: 12
    fail: hard_fail
  panel_review:
    approve_zero_findings: 20
    low_only: 14
    medium_fixable: 8
    high_or_critical: hard_fail
  security:
    no_findings: 15
    low_only: 9
    medium_unresolved: 3
    high_or_critical: hard_fail
  simplicity:
    diff_under_300_lines: 10
    diff_300_to_900_lines: 6
    diff_over_900_lines: 2
  maintainability:
    no_new_shared_complexity: 10
    small_local_abstraction: 6
    hard_to_reverse_abstraction: 2
  goal_alignment:
    council_static_match: 10
    product_judge_approve: 5
  adoption_fit:
    candidate_beats_baseline_with_evidence: 10
    candidate_matches_baseline_but_adds_complexity: 2
    new_technology_without_poc: hard_fail
  novelty:
    max_bonus: 15
```

### 13.2 Evaluation Record

```yaml
evaluation_record:
  evaluation_id: stable_hash
  branch_id: required
  rubric_id: required
  metrics:
    correctness: 0_to_100
    regressions: count
    cost_per_success: numeric
    latency_ms: numeric
    retry_count: numeric
    extraction_usefulness: 0_to_100
    false_winner_risk: 0_to_100
    adoption_score: 0_to_100
    baseline_delta: numeric
    migration_effort: 0_to_100
  guardrails:
    more_agents_is_not_value: true
    fluent_partial_failure_is_defect: true
    new_technology_is_not_value_without_evidence: true
  verdict:
    - pass
    - fail
    - blocked
    - degraded
```

### 13.3 Reviewer Result

```yaml
reviewer_result_contract:
  verdict: approve_or_request_changes_or_blocked
  findings:
    - criterion_id: required
      location: file_line_or_artifact_id
      defect: required
      severity: low_medium_high_critical
      suggested_fix: required
  blind_spots: []
  evidence_artifacts: []
  looks_good_without_schema: invalid
  approve_allowed_with_empty_findings: true
```

---

## 14. Budget Policy

```yaml
local_budget_remaining:
  source: local_tournament_budget
  router_quota: not_required
  percent_scale: 0_to_100
  input_validation:
    required_dimensions_must_exist: true
    missing_or_nan_required_dimension: invalid_budget_blocked
    null_required_dimension: invalid_budget_blocked
    reject_boolean_required_dimension: true
    require_finite_number_before_clamp: true
    reject_positive_or_negative_infinity: true
    clamp_numeric_inputs_to_0_100: true
    reject_strings_and_objects: true
  formula_percent_0_to_100: min(
    runtime_remaining_percent_0_to_100,
    branch_attempt_remaining_percent_0_to_100,
    panel_review_remaining_percent_0_to_100,
    llm_subcall_remaining_percent_0_to_100,
    diff_size_remaining_percent_0_to_100
  )
  extend_generation_only_if:
    local_budget_remaining_at_least: 35
```

### 14.1 Profile Caps

```yaml
generation_policy:
  default_max_generations:
    off: 0
    light: 0
    standard: 0
    balanced: 1
    review: 2
    heavy: 3
    max: 4
  absolute_max_generations:
    off: 0
    light: 0
    standard: 0
    balanced: 1
    review: 3
    heavy: 6
    max: 8

branch_policy:
  reducer_required_before_fanout: true
  spawn_policy_by_profile:
    off: disabled
    light: static_plan_only
    standard: static_plan_only
    balanced: branch_workers_allowed
    review: branch_workers_allowed
    heavy: branch_workers_allowed
    max: branch_workers_allowed
  required_initial_branch_count:
    off: 0
    light: 0
    standard: 0
    balanced: 2
    review: 3
    heavy: 4
    max: 5
  default_branches_per_generation:
    off: 0
    light: 0
    standard: 0
    balanced: 2
    review: 3
    heavy: 4
    max: 5
  max_parallel_branches:
    off: 0
    light: 0
    standard: 0
    balanced: 1
    review: 2
    heavy: 2
    max: 3
  user_override_precedence:
    active_profile_off:
      branch_tournament_plan: static_checklist_only
      branch_tournament_start_continue_finalize: blocked_profile_off
    branches_per_generation_below_required_mix: reject_preflight
    branches_per_generation_above_profile_cap: reject_preflight
    profile_cap_always_wins: true
```

---

## 15. Patch Extraction

```yaml
patch_extraction_contract:
  unit: git_hunk
  max_lines_per_patch: 120
  max_files_per_extraction: 3
  allowed:
    - regression_tests
    - small_helper
    - edge_case_guard
    - docs
    - accessibility_fix
  blocked:
    - large_architecture_rewrite
    - secret_or_env_change
    - risky_migration
    - unreviewed_generated_code
  conflict_handling:
    unit: git_hunk
    on_hunk_conflict: skip_conflicting_hunk_only
    keep_non_conflicting_hunks: true
    record_skipped_hunk_reason: true
    rerun_checks_after_partial_extract: true
    if_partial_extract_checks_fail:
      revert_extracted_hunks_from_that_candidate: true
      mark_patch_candidate_rejected: true
      block_finalization_until_clean: true
    dependency_hunk_guard:
      dependent_clean_hunk_without_skipped_required_hunk: reject_candidate
      undefined_symbol_after_partial_extract: reject_and_revert_candidate
  after_extract:
    - rerun_tests
    - rerun_panel_review_if_profile_allows
    - record_profile_block_if_panel_skipped
```

---

## 16. Sensitive Detection

```yaml
sensitive_detection:
  path_normalization:
    canonicalization_order:
      - parse_file_uri_if_present
      - reject_raw_encoded_separator_or_dot_tokens
      - iterative_percent_decode_to_fixed_point_max_3
      - reject_raw_encoded_separator_or_dot_tokens_after_each_decode_pass
      - reject_residual_percent_encoded_dot_or_separator
      - percent_decode_path_segments
      - reject_encoded_separators_or_dot_segments_into_sensitive_paths
      - normalize_unicode_nfkc
      - normalize_separators_to_slash
      - resolve_dot_segments
      - resolve_symlink_target
      - casefold_sensitive_segments
    normalize_separators_to_slash: true
    resolve_dot_segments: true
    percent_decode_uri_paths: true
    iterative_percent_decode_max_passes: 3
    reject_residual_encoded_dot_slash_backslash: true
    recheck_after_each_percent_decode_pass: true
    recheck_after_file_uri_parse: true
    reject_mixed_encoded_slash_backslash_on_windows: true
    normalize_unicode_nfkc: true
    match_sensitive_segments_case_insensitive: true
    check_symlink_resolved_path: true
  paths:
    - .env
    - .env.*
    - *.env
    - **/.env
    - **/.env.*
    - **/*.env
    - migrations/**
    - **/auth/**
    - **/billing/**
    - **/payment/**
    - infra/**
    - .github/workflows/**
  keywords:
    - drop table
    - delete from
    - production
    - credential
    - token
    - permission
  migration_destructive_if:
    - drops_column_or_table
    - narrows_nullable_to_not_null
    - irreversible_data_transform
```

---

## 17. Loser Wisdom Packing

```yaml
loser_wisdom_contract:
  pool_scope: tournament_run_id
  include:
    - sibling_losers
    - prior_generation_losers
    - partial_timeout_with_valid_idea_card
  max_ideas_per_generation: 8
  max_ideas_in_winner_prompt: 12
  max_bytes_in_winner_prompt: 6000
  packing:
    order: rank_then_dedupe_then_pack
    include_whole_cards_only: true
    encoding: utf8
    byte_accounting_over_final_serialized_utf8: true
    max_bytes_per_idea_card: 1800
    skip_oversized_card_and_continue: true
    record_oversized_omitted_reason: true
    never_split_multibyte_or_json_token: true
    stop_before_next_card_exceeds_byte_cap: true
    record_omitted_idea_ids: true
  dedupe_by:
    - file_path
    - normalized_intent
    - patch_hash
  never_promote_global_until_final_pass: true
```

### 17.1 Shared Team Loser Wisdom

By default, loser wisdom is local to a tournament run. For hands-free team repos, LazyAgent can auto-publish a safe summary board after one-time repo/global policy setup so other LazyAgent users on the same repo can reuse good discarded ideas without requiring everyone to share local `.harness_*` databases or approve each run manually.

```yaml
shared_loser_wisdom_contract:
  default_visibility: policy_controlled
  hands_free_goal:
    no_per_run_prompt: true
    no_manual_publish_button: true
    no_manual_import_button: true
    setup_once_then_auto: true
  policy_sources_in_priority_order:
    - trusted_repo_config_lazyagent_json
    - global_harness_features
    - full_setup_default_profile
    - safe_builtin_default
  safe_builtin_default:
    read_shared_board: true
    publish_shared_board: local_only_until_repo_or_global_policy_enables_auto_publish
    reason: avoid_surprising_team_visible_writes_before_setup
  share_channels:
    repo_shared:
      path: .lazyagent/wisdom/loser-ideas.jsonl
      path_configurable: false
      allowed_path_exact: .lazyagent/wisdom/loser-ideas.jsonl
      reject_path_override: true
      committed_only_when_repo_policy_allows: true
      auto_publish_when_policy_enabled: true
      no_current_run_opt_in_required: true
    pr_shared:
      attach_to_pr_comment_or_artifact: true
      preferred_for_team_repos: true
      auto_publish_when_policy_enabled: true
      no_current_run_opt_in_required: true
    remote_shared_optional:
      requires_explicit_server_config: true
      not_required_for_correctness: true
  publish_allowed_only_if:
    - idea_card_schema_valid
    - shared_cards_source_commit_present
    - patch_hash_optional
    - author_or_run_id_present
    - files_touched_are_not_secret_or_env
    - no_raw_prompt_or_transcript
    - no_full_diff_dump
    - secret_redaction_passed
    - risk_label_present
    - expiry_or_supersedes_policy_present
  team_visibility:
    other_lazyagent_users_can_read_repo_shared_cards: true
    non_lazyagent_users_can_ignore_cards: true
    missing_shared_board_is_not_an_error: true
  shared_board_ingestion:
    streaming_parser_only: true
    never_load_entire_board_into_memory: true
    max_repo_shared_board_bytes: 1048576
    max_cards_scanned_per_run: 200
    max_line_bytes: 4096
    max_serialized_card_bytes_before_parse: 4096
    skip_oversized_line_or_card_and_continue: true
    record_truncation_and_omitted_card_ids: true
    abort_status_if_board_exceeds_safe_scan_window: shared_board_scan_capped
  publish_precedence:
    policy_enabled_auto_publish_wins_over_per_run_prompting: true
    trusted_repo_policy_allows_board_is_enough_after_setup: true
    no_current_run_opt_in_required: true
    record_policy_source_artifact: true
    if_no_policy_enables_publish: local_only_and_no_user_prompt
    repo_visible_publish_requires_trusted_repo_artifact: true
  repo_policy_trust:
    applies_to_all_repo_visible_publish_sources:
      - trusted_repo_config_lazyagent_json
      - global_harness_features_requesting_repo_shared
      - full_setup_default_profile_requesting_repo_shared
    repo_config_can_enable_publish_only_if:
      - config_commit_reachable_from_protected_target_branch
      - config_change_approved_by_code_owner_or_repo_admin
      - policy_artifact_records_approver_and_commit_sha
      - repo_shared_path_matches_allowed_path_exact
    global_or_full_setup_can_enable_repo_shared_only_if:
      - repo_trust_artifact_exists
      - repo_trust_artifact_records_protected_branch_commit
      - repo_trust_artifact_records_code_owner_or_admin_approval
    untrusted_or_changed_repo_config_behavior:
      read_shared_board: true
      publish_shared_board: local_only
      status: repo_publish_policy_untrusted
  auto_publish_policy:
    enabled_values:
      - repo_shared_safe
      - pr_shared_safe
      - both_safe
    disabled_values:
      - off
      - local_only
    default_for_full_setup:
      read_shared_board: true
      publish_shared_board: repo_shared_safe
    blocked_even_when_enabled_if:
      - secret_or_env_detected
      - raw_prompt_or_transcript_present
      - full_diff_dump_present
      - protected_file_touched
      - source_commit_unreachable_or_identity_mismatch
      - missing_source_commit_for_shared_card
      - repo_shared_path_invalid_or_overridden
      - repo_shared_path_symlink_or_gitlink_rejected
      - board_scan_cap_exceeded_before_valid_card
  repo_shared_path_safety:
    safe_join_required: true
    allowed_path_exact: .lazyagent/wisdom/loser-ideas.jsonl
    lstat_every_path_component_before_read_or_write: true
    race_safe_open_required: true
    open_components_relative_to_trusted_repo_root_fd: true
    no_follow_symlinks_on_every_component_and_final_file: true
    reverify_inode_and_file_type_before_commit_or_stage: true
    abort_if_component_changes_between_check_and_open: true
    reject_if_any_component_is:
      - symlink
      - gitlink_or_submodule
      - non_directory_parent
    final_path_must_be_regular_file_or_absent: true
    resolved_path_must_remain_inside_repo_root: true
    reject_absolute_dotdot_encoded_or_unicode_separator_paths: true
  publish_isolation:
    never_mix_board_write_into_selected_user_patch: true
    never_stage_board_file_silently: true
    allowed_outputs:
      - dedicated_lazyagent_wisdom_branch_or_pr
      - pr_artifact_or_comment
      - local_generated_artifact_pending_publish
    generated_board_file_excluded_from_finalizer_patch_by_default: true
    if_user_worktree_dirty:
      do_not_write_repo_shared_file_into_main_worktree: true
      create_dedicated_publish_artifact_or_branch: true
  append_only_publish_cas:
    base_board_blob_sha_recorded: true
    fetch_latest_board_before_publish: true
    merge_or_rebase_latest_board_before_append: true
    dedupe_by:
      - idea_id
      - source_commit
      - patch_hash
      - normalized_intent
    push_only_if_remote_head_matches_expected: true
    on_publish_conflict:
      retry_once_after_fetch_and_dedupe: true
      then_record_pending_artifact: shared_board_publish_conflict_pending
    never_overwrite_remote_board: true
  repo_identity:
    require_canonical_remote_url_or_repo_uuid_match: true
    repo_shared_base_commit_must_be_reachable_from_current_target_lineage: true
    repo_shared_loser_commit_may_be_non_target_if_artifact_provenance_valid: true
    repo_shared_card_requires:
      - base_sha_reachable_from_current_target_lineage
      - source_branch_or_run_id
      - patch_hash_or_artifact_hash
      - loser_commit_optional
    repo_shared_non_target_ref_allowed_only_if:
      - ref_matches_explicit_trusted_ref_allowlist
      - curator_artifact_approves_cross_ref_card
      - current_task_relevance_revalidated
    pr_shared_source_commit_must_be_reachable_from_active_pr_head: true
    same_name_or_same_local_path_is_not_sufficient: true
    forks_default_to_quarantine_unless_explicitly_trusted: true
  injection_policy:
    never_auto_inject_untrusted_card: true
    require_same_repo_identity: true
    same_repo_identity_definition: canonical_remote_url_or_repo_uuid_plus_target_lineage_reachable_base_sha_plus_artifact_provenance
    non_target_ref_counts_only_with_trusted_allowlist_plus_curator_artifact: true
    require_relevance_to_current_task_or_files: true
    require_curator_gate_for_cross_user_cards: true
    max_cross_user_cards_in_prompt: 5
    max_cross_user_bytes_in_prompt: 4000
    max_cross_user_bytes_per_card: 1200
    byte_accounting_over_final_serialized_utf8: true
    skip_oversized_card_and_continue: true
    record_oversized_omitted_reason: true
    show_as_idea_not_instruction: true
    pre_injection_revalidation:
      repo_shared:
        base_sha_reachable_from_current_target_lineage: true
        patch_hash_or_artifact_hash_matches_card: true
        loser_commit_not_required_to_be_target_reachable: true
        non_target_ref_allowed_only_if:
          - ref_matches_explicit_trusted_ref_allowlist
          - curator_artifact_approves_cross_ref_card
          - current_task_relevance_revalidated
      pr_shared:
        active_pr_identity_must_match_card_pr_identity: true
        source_commit_reachable_from_active_pr_head: true
        pr_base_must_match_or_descend_from_current_target_policy: true
      touched_files_still_exist: true
      card_patch_or_intent_still_applicable_to_current_code: true
      current_decisions_do_not_supersede_card: true
      stale_or_conflicting_card_status:
        - stale_card_ignored
        - conflicts_with_current_remote_head
  poisoning_guards:
    untrusted_author_default: quarantine
    stale_card_default: ignore
    card_touching_protected_files: block
    card_conflicts_with_current_remote_head: ignore_until_revalidated
  promotion_policy:
    shared_loser_card_does_not_become_global_lesson: true
    promote_only_if_final_winner_uses_it_and_final_checks_pass: true
```

Cross-user visibility answer:

```text
Same run / same machine: visible through local loser pool.
Different users / different machines: visible automatically after repo/global policy enables shared loser wisdom.
Non-LazyAgent users: not required to read or maintain the board.
No per-run manual action is required; unsafe cards are skipped or quarantined.
```

One-time setup target:

```json
{
  "shared_loser_wisdom": {
    "read_shared_board": true,
    "publish_shared_board": "repo_shared_safe",
    "repo_shared_path": ".lazyagent/wisdom/loser-ideas.jsonl",
    "repo_shared_path_configurable": false,
    "no_per_run_prompt": true,
    "requires_trusted_repo_policy": true,
    "publish_isolation": "dedicated_lazyagent_wisdom_branch_or_pr",
    "max_repo_shared_board_bytes": 1048576,
    "max_cards_scanned_per_run": 200,
    "max_cross_user_cards_in_prompt": 5,
    "max_cross_user_bytes_in_prompt": 4000
  }
}
```

The full setup batch should be able to write this policy once for a trusted repo/team profile and record the trust artifact. After that, branch tournament runs publish/read sanitized loser idea cards automatically, but repo-visible writes stay isolated from the user's normal selected patch.

---

## 18. Breakthrough Claim Gate

```yaml
breakthrough_claim_gate:
  never_claim_breakthrough_from_single_run: true
  require:
    - baseline_comparison
    - reproducible_seed
    - benchmark_result
    - ablation_or_counterfactual
    - cost_and_latency_report
    - external_failure_case_check
  public_claim_allowed_only_if:
    - repeatable_across_repos
    - beats_code_ab_baseline
    - no_hidden_human_intervention
```

---

## 19. Runtime Hardening Contracts

### 19.1 ID Grammar And Safe Path Join

All filesystem-facing IDs must be generated server-side when possible. If accepted from MCP input, they must pass this grammar:

```yaml
identifier_contract:
  allowed_regex: "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
  forbidden_values:
    - "."
    - ".."
    - CON
    - PRN
    - AUX
    - NUL
    - COM1
    - COM2
    - COM3
    - COM4
    - COM5
    - COM6
    - COM7
    - COM8
    - COM9
    - LPT1
    - LPT2
    - LPT3
    - LPT4
    - LPT5
    - LPT6
    - LPT7
    - LPT8
    - LPT9
  forbidden_values_case_insensitive: true
  forbidden_windows_device_basename_before_extension: true
  forbidden_windows_device_basename_regex: "^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\\..*)?$"
  reject_trailing_dot_or_space: true
  forbidden_raw_input:
    - path_separators
    - percent_encoded_separators
    - unicode_slash_variants
    - drive_prefixes
    - absolute_paths
  safe_join_required_for:
    - run_id
    - branch_id
    - artifact_id
    - patch_candidate_id
  containment_check:
    resolve_path: true
    final_path_must_remain_under_tournament_root: true
    symlink_escape_rejected: true
```

Any tool that reads/writes/deletes `.harness_tournament/**` must validate IDs first and then verify the resolved path stays inside the tournament root.

### 19.2 Runtime Directory Vs Worktree Directory

`.harness_tournament/**` is metadata/runtime only. Actual git worktrees must live outside ignored runtime paths or be scanned through explicit git diff APIs.

```yaml
runtime_layout_contract:
  metadata_root: .harness_tournament/
  branch_worktree_root: .harness_worktrees/
  main_auto_watch_ignore:
    - .harness_tournament/**
    - .harness_worktrees/**
  tournament_diff_collector:
    may_scan_branch_worktrees: true
    scan_requires_explicit_run_id_and_branch_id: true
    source_of_truth: git_diff_in_branch_worktree
  branch_diff_source_of_truth: git_diff_in_branch_worktree
  reject_worktree_inside_metadata_root: true
```

### 19.3 Finalizer CAS

Only one finalizer may apply to main workspace.

```yaml
finalizer_cas_contract:
  transition:
    from: reviewed
    to: finalizing
  compare_and_swap_requires_common:
    - expected_run_version
    - selected_winner_artifact_id
    - council_decision_artifact_id
    - main_head
    - dirty_tree_hash
    - rollback_manifest_id
    - selected_patch_hash
  compare_and_swap_requires_when_remote_backed:
    - council_verified_remote_ref
    - council_verified_remote_head_sha
    - fetched_remote_head_before_finalize
    - target_branch_policy_result_or_pr_export_status
  compare_and_swap_when_remote_mode_none:
    remote_fields_must_be_null: true
    remote_mode: none
    records_not_finalized_against_remote: true
  lock:
    scope: main_workspace_target_branch
    lock_key: canonical_repo_root_plus_target_branch_or_local_main_workspace
    global_across_runs: true
    single_finalizer_per_workspace_target_branch: true
    not_keyed_by_run_id: true
  stale_finalizer:
    abort: true
    record_rejected_edge: true
    return_status: stale_finalizer_blocked
  after_apply:
    rerun_final_checks: true
    update_run_status_atomically: finalized_or_rolled_back
```

### 19.4 Multi-User Git Collaboration Guard

This guard covers team repos where some users run LazyAgent and some users do not. LazyAgent must never assume that local `.harness_*` state represents the whole team. The cross-user source of truth is git remote state plus PR/CI status.

```yaml
git_collaboration_guard:
  source_of_truth_order:
    - git_remote_ref
    - target_branch_policy
    - pr_diff_and_ci_status
    - local_worktree_state
    - lazyagent_local_ledger
  run_start:
    git_fetch_required_when_remote_available: true
    git_fetch_skipped_when_remote_mode_none: true
    record:
      - target_remote
      - target_branch
      - base_remote_ref
      - base_sha
      - local_head
      - dirty_tree_hash
      - user_dirty_files
      - remote_mode
      - records_not_finalized_against_remote_when_remote_mode_none
  before_branch_review:
    git_fetch_required_when_remote_available: true
    skipped_when_remote_mode_none: true
    if_remote_moved_since_base_sha:
      mark_existing_branch_reviews_stale: true
      require_rebase_or_merge_latest_target_in_branch_worktree: true
      rerun_branch_tests_and_review: true
  before_council_decision:
    reject_if_any_candidate_is_based_on_stale_remote: true
    require_all_finalists_share_latest_remote_base: true
    compare_external_changes_against_candidate_files: true
    record:
      - council_verified_remote_ref
      - council_verified_remote_head_sha
      - remote_fetch_artifact_id
      - remote_fetch_timestamp
  before_finalize:
    git_fetch_required_when_remote_available: true
    skipped_when_remote_mode_none: true
    compare_fetched_remote_head_against: decision_artifact.council_verified_remote_head_sha
    block_if_fetched_remote_head_differs_from_council_verified_remote_head: true
    return_status_on_remote_moved: stale_finalist_remote_moved
    require_target_policy_check_for:
      - direct_remote_finalize
      - direct_apply_to_tracking_branch
      - pr_mode_when_policy_metadata_discoverable
    policy_unavailable_behavior:
      direct_apply_or_merge: blocked_policy_unverified
      pr_export_only: allowed_with_status_policy_unverified_pr_export_only
      local_patch_apply: not_applicable_because_not_finalized_against_remote
    require_ci_green_if_pr_available: true
    remote_history_rewrite_guard:
      require_merge_base_between_base_sha_and_fetched_remote_head: true
      require_base_sha_ancestor_of_fetched_remote_head: true
      if_missing_merge_base_or_non_ancestor: remote_history_rewritten_blocked
      stale_evaluations_discarded: true
      requires_user_decision_or_restart: true
    require_conflict_check_against:
      - local_dirty_files
      - remote_changed_files_since_base_sha
      - selected_patch_files
  before_local_patch_apply:
    git_fetch_required_when_remote_available: true
    skipped_when_remote_mode_none: true
    conflict_check_when_remote_available: against_fetched_latest_remote_head
    conflict_check_when_remote_mode_none: against_local_head_and_dirty_files
    block_if_remote_fetch_fails: stale_or_unverified_remote_blocked
    output_status: not_finalized_against_remote
  non_lazyagent_user_support:
    missing_artifacts_are_ok: true
    external_commits_are_imported_as_external_actor_events: true
    external_commit_diff_summary_is_static_first: true
    lazyagent_never_requires_teammates_to_install_harness: true
  finalization_modes:
    pr_mode:
      preferred_for_team_repos: true
      destructive_apply_or_merge: false
      policy_unavailable_export_status: policy_unverified_pr_export_only
      output:
        - selected_branch_or_patch
        - evidence_trace
        - rollback_manifest
        - ci_requirements
    single_user_tracked_branch_local_apply:
      allowed_only_if:
        - repo_classified_single_user
        - remote_drift_resolved
        - fetched_latest_remote_and_conflict_check_against_latest_remote_passed
      records_not_finalized_against_remote: true
    explicit_local_only_detached_or_non_tracking_apply:
      allowed_only_if:
        - user_explicitly_requests_local_only_patch_application
        - detached_or_non_tracking_branch
        - one_of:
            - remote_available_non_tracking_and_fetched_latest_remote_and_conflict_check_against_latest_remote_passed
            - remote_mode_none_and_conflict_check_against_local_head_and_dirty_files_passed
      blocked_on_tracking_branch: true
      records_not_finalized_against_remote: true
```

Mixed team invariant:

```text
If target remote moved after tournament start, every old evaluation is advisory only.
No candidate can win until it is replayed or rebased on the latest target and reviewed again.
```

This improves the plan in three ways:

- It prevents a branch tournament from selecting a winner against an outdated version of `main`.
- It lets LazyAgent coexist with normal developers who only use git/PRs.
- It makes PR/CI the shared safety gate instead of requiring every teammate to run the harness.

---

## 20. Implementation Roadmap

| Phase | Build | Acceptance |
|---|---|---|
| P0 | Run contract, reducer gate, profile caps, protected files | No branch spawns without contract/reducer/budget |
| P1 | Solution discovery radar | BA gate, candidate cards, adoption score, and POC gate work under profile caps |
| P2 | Artifact ledger, commit lineage DAG, worktree engine | Branches can create/resume/remove without touching main |
| P3 | Exploration engine | Brief, portfolio, diversity gate, seed, novelty score work deterministically |
| P4 | Branch runner | Strategy prompts, timeout, heartbeat, diff collector, execution record |
| P5 | Review/evaluation harness | Tests, `auto_trigger`, `panel_review`, layer metrics, winner select |
| P6 | Frontier layer | Quality-diversity archive, Pareto frontier, meta-controller, automatic curriculum |
| P7 | Loser wisdom + synthesis | Synthesis branch uses ranked loser idea cards safely |
| P8 | Multi-user git collaboration guard | Remote drift, external actor commits, PR/CI gate, stale review invalidation |
| P9 | Finalizer | Extraction, rollback manifest, merge guard, cleanup, acceptance trace audit |
| P10 | Optional scale-out | Postgres/object store/Docker/Neo4j only if local workload proves it needs them |

---

## 21. Smoke Suite

Required smoke tests:

1. Profile `off` lets `branch_tournament_plan` return a static checklist, but blocks `start/continue/finalize` with `blocked_profile_off`.
2. `balanced` cannot spawn more than profile cap.
3. Branch portfolio rejects duplicate axis.
4. Same seed tuple reproduces same portfolio.
5. Different `branch_index` produces different seed.
6. Worktree does not modify main workspace.
7. Watcher ignores `.harness_tournament/**`.
8. Two branches can call `panel_review` without single-flight collision.
9. Loser lesson is quarantined.
10. Winner lesson only writes after final pass.
11. Dirty main returns `blocked_needs_user`.
12. Crash resumes from tournament DB.
13. Artifact ID exists for every important output.
14. Trace audit retrieves objective, plan step, artifact, evaluator decision, execution record.
15. `git reset` in main workspace is blocked.
16. Partial hunk extraction failure reverts extracted hunks.
17. Sensitive detection catches mixed-case, URI-encoded, symlinked, and Unicode-normalized paths.
18. Oversized loser idea card is skipped while smaller valid cards still pack.
19. Frontier archive CAS rejects stale writer.
20. Meta-controller cold-start returns bounded explore or blocked.
21. Breakthrough claim is blocked without baseline, benchmark, repeatability, and cost report.
22. Finalizer CAS blocks concurrent finalize requests.
23. `run_id="../../.git/hooks"` is rejected before any filesystem operation.
24. Worktree inside `.harness_tournament/**` is rejected.
25. Artifact secret redaction runs before write and before prompt packing.
26. Identical content across two runs yields different `artifact_id` but same `content_hash`.
27. Double-encoded `%252e%252e/.env` is blocked by sensitive detection.
28. Ambiguous domain prompt triggers BA blocking questions before market research.
29. Profile `off` returns static solution checklist and does not call web/LLM research.
30. Research-enabled run writes `market_scan`, `candidate_solution_card`, and `adoption_score` artifacts.
31. New dependency candidate without POC is blocked from winner selection.
32. Baseline current-stack candidate is always present when research runs.
33. Candidate above profile cap returns `reject_preflight`.
34. New technology with higher novelty but worse benchmark cannot beat baseline.
35. Failed POC becomes quarantined loser idea card, not global lesson.
36. Profile `light` and `standard` return static checklist only and spawn zero branches.
37. Profile `light` and `standard` do not write candidate artifacts or POC artifacts.
38. Every supported profile resolves complete source, candidate, generation, branch, and parallelism caps.
39. Balanced research bridge dedupes baseline/current-stack/lowest-migration roles before enforcing cap.
40. Balanced research bridge defers lowest-priority required branch with a decision artifact or rejects preflight when cap cannot be respected.
41. Migration branch is rejected unless current prompt approval plus migration safety artifact plus rollback/forward-fix plan exist.
42. Two sibling branches with same solution class, same files, and same test strategy are rejected as duplicate exploration.
43. Branches with overlapping files are allowed only when hypothesis and patch shape differ.
44. Council decision artifact records why each major branch won or lost.
45. Current-stack/old-technology branch wins when it has equal correctness and lower migration risk.
46. New dependency branch cannot win without candidate solution card, POC result, adoption score, and rollback path.
47. Frontier archive equal-score race uses monotonic artifact sequence, not artifact hash lexicographic order.
48. Main auto-watch ignores `.harness_worktrees/**`; tournament diff collector scans worktrees only by explicit `run_id + branch_id`.
49. URL secrets in candidate cards are redacted before ledger write and prompt packing.
50. Encoded path checks re-run after every percent-decode pass and after file URI parsing.
51. Branch differing only by test strategy while sharing same files, architecture, and solution class is rejected.
52. Windows reserved IDs `CON`, `nul`, `COM1`, `LPT1`, and trailing-dot IDs are rejected before filesystem operations.
53. Identical payload written as a new artifact version in the same run receives a new `artifact_id` but the same `content_hash`.
54. Windows reserved IDs with extensions such as `CON.txt`, `nul.json`, and `COM1.log` are rejected before filesystem operations.
55. Profile `standard` plan returns checklist text only and writes no `candidate_solution_card`.
56. Profile `balanced` research run writes one baseline/current-stack candidate before any non-baseline candidate.
57. Profile `balanced` research run uses at most two branch slots; each slot records both `branch_type` and `exploration_axis`.
58. When all non-baseline candidates hard-fail adoption, the tournament uses documented current-stack fallback branches or returns `blocked_no_valid_non_baseline_candidate`; it never selects a failed new technology.
59. Run start records `base_remote_ref`, `base_sha`, `local_head`, and `dirty_tree_hash` after `git fetch`.
60. Candidate review marks prior evaluations stale when the target remote moved since `base_sha`.
61. A stale finalist cannot enter council decision until rebased or merged onto latest target and re-reviewed.
62. Finalizer blocks when `origin/main` or the tracking target changed after the last verified remote fetch.
63. External commits from users without LazyAgent artifacts are imported as `external_actor` events, not treated as corrupt runs.
64. Missing `.harness_*` state from a teammate is never required for PR-mode finalization.
65. Selected patch touching files changed remotely since `base_sha` requires conflict check and re-review before finalize.
66. Team repo defaults to PR-mode when branch protection or CI metadata is discoverable.
67. Local-apply mode is blocked on unresolved remote drift for tracked/team branches; explicit local-only requests may only produce a non-finalized patch application on detached or non-tracking branches after conflict check.
68. PR-mode finalization exports evidence trace, rollback manifest, selected patch/branch, and required CI checks.
69. Explicit local-only patch application on a normal tracking branch is blocked even when remote drift is resolved; single-user tracked-branch local apply is separate and must still record `not_finalized_against_remote`.
70. Council verifies remote SHA A, remote advances to SHA B before finalize, finalize fetches B, and the guard returns `stale_finalist_remote_moved` instead of finalizing.
71. Two independent runs targeting the same workspace/branch race finalization; exactly one obtains `canonical_repo_root_plus_target_branch` lock and the other returns `workspace_finalizer_lock_held` or stale CAS.
72. `before_branch_review` is the canonical review fetch hook; no implementation path uses the old `before_candidate_review` name.
73. Git repo without remote uses `remote_mode: none`, does not require `origin/main`, and records `not_finalized_against_remote`.
74. Force-pushed or rewritten target history where `base_sha` is not an ancestor returns `remote_history_rewritten_blocked` with no patch apply.
75. Policy API unavailable in PR mode exports PR artifacts as `policy_unverified_pr_export_only`, while direct apply/merge remains blocked.
76. Detached or non-tracking branch with usable `origin/main` is classified as `remote_available_non_tracking`, not `remote_mode: none`.
77. No-remote detached local-only patch apply uses `conflict_check_against_local_head_and_dirty_files_passed`, never `conflict_check_against_latest_remote_passed`.
78. `remote_available_non_tracking` requires fetch at run start, before review, before council, before finalize, and before local patch conflict/apply.
79. Local-only patch apply with a discoverable remote blocks as `stale_or_unverified_remote_blocked` if fetch fails before the latest-remote conflict check.
80. Cross-user loser idea is invisible by default until published as sanitized repo-shared or PR-shared `loser_idea_card`.
81. Published loser idea containing raw transcript, `.env`, secret-like value, or full diff dump is rejected before write.
82. Cross-user loser card is injected only when same repo identity, relevant task/files, curator gate pass, and prompt cap allows it.
83. Shared loser idea that conflicts with current remote head is ignored until revalidated.
84. Repo/global policy enabling shared loser wisdom auto-publishes safe cards without per-run prompt or manual publish action.
85. Cross-user card from same repo name but different canonical remote/fork is quarantined unless explicitly trusted.
86. Five oversized sanitized cards cannot exceed prompt budget: oversized cards are skipped and omitted IDs are recorded.
87. Shared card whose source commit is unreachable from current target/PR base is not injected.
88. Repo-shared board larger than the safe scan window or containing oversized lines is processed by streaming caps only; no implementation may load the full board into memory.
89. PR-shared card from a commit reachable from the active PR head may pass revalidation when PR identity matches; after force-push removes that commit it is rejected.
90. Repo-shared card from a non-target remote branch is rejected unless the branch is explicitly trusted and a curator artifact approves cross-ref reuse.
91. With no repo/global policy enabling publish, shared loser wisdom remains local-only and does not ask the user mid-run.
92. Full setup can enable `repo_shared_safe` by default so future runs publish/read sanitized cards automatically.
93. Repo-shared/PR-shared card without `source_commit` is rejected before write; patch-hash-only cards are local-only/quarantined.
94. Repo config cannot override shared board path outside exactly `.lazyagent/wisdom/loser-ideas.jsonl`.
95. Untrusted repo config enabling publish downgrades to `local_only` and records `repo_publish_policy_untrusted`.
96. Auto-published board writes are isolated into dedicated LazyAgent wisdom branch/PR/artifact and never silently staged into the user's selected patch.
97. Global/full-setup repo-shared publish is ignored unless a trusted repo artifact records protected-branch commit and code-owner/admin approval.
98. `.lazyagent/wisdom/loser-ideas.jsonl` symlink/gitlink/submodule path is rejected before read/write.
99. Two concurrent shared-board publishers append without overwriting; final board contains both cards once or one publisher records `shared_board_publish_conflict_pending`.
100. Repo-shared card from isolated loser branch publishes with target-reachable `base_sha` plus `patch_hash_or_artifact_hash`; loser commit does not need to be target-reachable.
101. Path race swapping `.lazyagent/wisdom` between directory and symlink during publish either aborts or writes inside exact repo path; never follows the symlink.

---

## 22. Open Implementation Notes

### Recommended File/Module Layout

```text
tools/branch_tournament.py
tools/frontier.py
tools/artifact_ledger.py
tools/lineage.py
tools/exploration.py
tools/tournament_safety.py
```

### Recommended Runtime Directory

```text
.harness_tournament/
  <run_id>/
    run_contract.json
    artifact_ledger.jsonl
    lineage.db
    frontier.db
    branch_metadata/
      <branch_id>/
        heartbeat.json
        idea_card.json
        evaluation.json
        patch_candidates/

.harness_worktrees/
  <run_id>/
    <branch_id>/
      # actual isolated git worktree, scanned via git diff
```

All main workspace watcher/auto-trigger scanners must ignore `.harness_tournament/**` and `.harness_worktrees/**`. Tournament diff collectors are the only components allowed to scan `.harness_worktrees/<run_id>/<branch_id>/**`, and only after validating `run_id`/`branch_id`, safe-joining the resolved path, passing containment checks, and reading changes through git diff APIs. Tournament tools must reject any git worktree path created inside `.harness_tournament/**`.

---

## 23. References

These references informed the frontier/exploration upgrades:

- MAP-Elites / quality diversity: https://arxiv.org/abs/1504.04909
- Tree of Thoughts search/backtracking: https://arxiv.org/abs/2305.10601
- Voyager automatic curriculum + skill library: https://arxiv.org/abs/2305.16291
- SWE-agent agent-computer interface: https://arxiv.org/abs/2405.15793
