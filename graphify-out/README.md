# Tradey pinned structural graph

Source revision: `304c370133b0948ed90d59129ee357977d884b3e` (`main` = `origin/main` when this rebuild started). Published documentation from offline source analysis only; **not deployed, not runtime approval evidence**.

## Scope and results

Fresh full Graphify **0.9.75** rebuild: **247 Git-tree Python source/test files, 262,188 whitespace words; 6,612 graph nodes, 16,976 undirected edges, 279 labeled communities** (previous pin `1b686390`: 223 files, 5,904 nodes, 15,250 edges, 220 communities). Scope is unchanged: root `*.py`, recursive `tests/`, `watchdog/`, `scripts/`. Generated documentation is not indexed.

**Changed since the prior pin `1b686390`** (`git diff --name-status`): 24 added, 40 modified, none removed.

- Added source (9): `alert_policy.py`, `cron_failure_relay.py`, `gate_patterns.py`, `liquidity_screen.py`, `market_calendar.py`, `position_caps.py`, `private_telemetry.py`, `scripts/check_reviewer_readiness.py`, `thesis_criteria.py`.
- Added tests (15): `tests/test_alert_policy.py`, `tests/test_cron_failure_relay.py`, `tests/test_cycle_reliability.py`, `tests/test_dashboard_performance.py`, `tests/test_entry_quote.py`, `tests/test_gate_events.py`, `tests/test_gate_patterns.py`, `tests/test_liquidity_screen.py`, `tests/test_market_calendar.py`, `tests/test_reviewer_preflight.py`, `tests/test_single_share_cap.py`, `tests/test_thesis_criteria.py`, `tests/test_watchdog_account_reconciliation.py`, `tests/test_watchdog_sec_sources.py`, `tests/test_watchdog_strategy_baseline.py`.
- Modified source (22): `alpha_radar.py`, `autotrader.py`, `broker_mcp_bridge.py`, `broker_normalization.py`, `candidate_outcomes.py`, `candidate_retry.py`, `dashboard_mcp.py`, `discovery_pipeline.py`, `discovery_selection.py`, `exit_engine.py`, `market_data.py`, `pending_policy.py`, `public_dashboard.py`, `run_cycle.py`, `watchdog/accounting.py`, `watchdog/cli.py`, `watchdog/lineage.py`, `watchdog/provider_gateway.py`, `watchdog/reports.py`, `watchdog/runtime.py`, `watchdog/source_worker.py`, `watchdog/thesis.py`.
- Modified tests (18): `tests/support_fixtures.py`, `tests/test_alpha_radar.py`, `tests/test_autotrader_reconciliation.py`, `tests/test_blocker_diagnostics.py`, `tests/test_broker_bridge.py`, `tests/test_cycle.py`, `tests/test_dashboard_mcp.py`, `tests/test_dashboard_redesign.py`, `tests/test_entry_authority.py`, `tests/test_execution_policy.py`, `tests/test_exit_engine.py`, `tests/test_pipeline.py`, `tests/test_runtime_paths.py`, `tests/test_safety.py`, `tests/test_three_runtime.py`, `tests/test_watchdog_accounting.py`, `tests/test_watchdog_thesis.py`, `tests/test_watchdog_workflow.py`.

Every selected byte was copied with `git show REV:path` into a dedicated non-deployed scratch analysis directory. SOURCE_SCOPE.json records the exact revision, paths, bytes, SHA-256 and the 124 excluded tracked paths (371 tracked at the revision). No entire-checkout scan, source execution, ledger/state reads, credentials, configs, private outputs, `test_artifacts`, worktrees, or generated docs entered the corpus. Credential-, ledger-, telemetry- and lineage-named modules (`broker_credentials.py`, `durable_jsonl.py`, `private_lineage.py`, `private_telemetry.py`, `exit_ledger.py`, `scripts/repair_nul_jsonl.py`) are code mechanics, not credential stores or ledgers.

Raw AST extraction: **6,549 nodes / 17,620 edges**, including **1,012 INFERRED** callback/heuristic edges and 16,608 EXTRACTED edges. The builder creates 63 implicit endpoint nodes. Raw diagnostics (GRAPH_HEALTH.json) disclose **1,498 dangling-endpoint edges, 29 self-loop edges, zero missing-endpoint edges, and 640 directed / 641 undirected same-endpoint collapses among 16,122 valid candidate edges**. The collapse counts exclude dangling endpoints, so they are not a subtraction formula for the final edge count. No edges were manually authored or repaired. Cohesion range: **0.030303030303030304–1.0**. An independent second extraction and clustering from a fresh snapshot copy produced identical raw output and identical membership for all 279 communities.

**Undirected structural connectivity is not a runtime execution chain.** Static calls do not establish successful execution, chronology, scheduler activation, or broker authorization. This analysis did not run runtime tests. Semantic extraction is empty and extraction token counts are zero; host-assisted community labels fall outside that count. Labels: 167 communities reuse the prior name where membership overlap is ≥50% (Jaccard), and 112 were named fresh from member labels and sources.

## Contents and checks

- `graph.html`, `graph.json`: searchable visual graph and structural graph.
- `GRAPH_REPORT.md`: raw cohesion, high-degree nodes, inferred connections and suggested questions.
- `EXTRACTION_AUDIT.json`, `GRAPH_HEALTH.json`: all raw extraction and unfiltered health diagnostics (package path made portable).
- `SOURCE_SCOPE.json`, `manifest.json`: pinned source SHA-256 inventory and portable AST incremental manifest.
- `STRUCTURAL_QUERY.txt`: six real Graphify BFS queries, plus raw outgoing and incoming call edges (direction, confidence, source locations) for 48 + 27 symbols. Call-site lines were re-checked against `git show REV:file`: 341 of 342 name the callee; the other is an aliased import.
- `BROWSER_VERIFICATION.json`, `graph-preview.png`: actual Chromium render and a visually inspected preview, bound to the HTML and preview hashes.
- `READONLY_VERIFICATION.json`: source (Git blob, snapshot, worktree) and artifact integrity checks; no operational-state read or runtime activation claim.
- `BENCHMARK.txt`, `cost.json`: real CLI estimate-only benchmark and zero extraction LLM token accounting; not measured savings.
- `rebuild.py`: reproducible source-only snapshot/extract/cluster/render recipe (only its docstring changed, to note the HTML node limit).
- `ARTIFACT_MANIFEST.json`: exact byte/SHA-256 inventory of every other payload file; excludes itself and caches.

**HTML node limit:** 6,612 nodes exceeds graphify's default 5,000-node HTML limit and the 6,000 used for the previous pin, so the `--render` step raises `ValueError` unless `GRAPHIFY_VIZ_NODE_LIMIT` is raised. This build used `GRAPHIFY_VIZ_NODE_LIMIT=8000` to keep the full-node searchable view instead of the aggregated community-only view. Raise it again if a future pin passes 8,000.

The browser verified **6,612 loaded nodes, 16,976 edges and 279 legend communities in a 1240×980 viewport**; the graph, sidebar and legend text render visibly. Keyboard-typed searches for `entry_quote`, `liquidity_screen`, `run_exit_stage`, `resolve_pending`, `exit_policy`, `grouped_daily_closes`, `pre_review_validation`, `broker_review_validation`, `position_caps`, `market_calendar`, `alert_policy`, `cron_failure_relay`, `gate_patterns`, `thesis_criteria`, `check_reviewer_readiness`, `exit_operation`, `synthesize_candidate`, `authorize_attempt`, `scheduled_slot` return actual node results. There were no page errors, console errors or failed requests. The HTML needs internet access for its integrity-checked **unpkg vis-network 9.1.6** dependency, which is not vendored. Missing Chromium shared libraries were extracted into isolated scratch storage, with no system or app dependency changes.

## Structural facts at the pin

Unless marked as source text, these are raw EXTRACTED call-site edges, not inferred runtime chains.

Research and cycle:
- `live_research` (`alpha_radar.py:L2177`) calls `discovery_pipeline.discover` (`L2199`), `focused_retrieval` (`L2239`), `gather_evidence` (`L2268`) and `synthesize_candidate` (`L2548`).
- `run_cycle.main` (`run_cycle.py:L476`) calls `scheduled_slot` (`L478`), `in_window` (`L480`), `refresh_liquidity_table` (`L483`) and `execute` (`L484`). `in_window` reads `market_calendar.regular_close` (`L252`).
- `entry_authority.authorize_attempt` (`L137`), `opportunity_identity.resolve_event` (`L309`), `research_memory.complete`/`lookup` (`L100`/`L136`) and `research_memory_transition.apply` (`L143`) keep their positions.

Liquidity screen (`liquidity_screen.py`, before research):
- `discover` calls `load_table` (`discovery_pipeline.py:L81`) and `_screen` (`L93`); `_screen` calls `liquidity_screen.apply` (`L29`), which calls `_reason` (`liquidity_screen.py:L144`) and, through it, `position_caps.max_share_price` (`L135`).
- `liquidity_screen.main` calls `refresh` (`L160`). Source text, no call edge: it passes `market_data.grouped_daily_closes` as the `fetch` value on that line, and `run_cycle.refresh_liquidity_table` starts `liquidity_screen.py refresh` as a subprocess (`run_cycle.py:L472`).
- Source text: a missing, stale or damaged table lets leads through; the autotrader's own volume check stays the authority.

Entry pricing:
- `broker_mcp_bridge.operation` (`L287`) calls `latest_trade_request` (`L340`), `delayed_quote_request` (`L341`) and `entry_quote` (`L425`; defined at `broker_normalization.py:L133`).
- Source text: `entry_quote` returns the live trade price plus or minus half the delayed consolidated spread, or no prices and an `unavailable` reason.

Autotrader validation:
- `_run_locked` calls `pre_review_validation` (`autotrader.py:L1833`), `post_review_validation` (`L1894`) and `broker_review_validation` (`L1922`).
- The last two both call the new `_reviewed_plan_validation` (`L1516`/`L1533`), which calls `validate_order_with_details` (`L1523`), as `pre_review_validation` does directly (`L1502`).
- Source text: `post_review_validation` drops `stale_quote`; `broker_review_validation` keeps it, on a fresh snapshot.

Exit engine:
- `autotrader._run_locked` calls `exit_engine.resolve_pending` (`autotrader.py:L1691`) and `exit_engine.run_exit_stage` (`L1728`).
- `run_exit_stage` (`exit_engine.py:L185`) calls `_in_window` (`L190`), `_policy` (`L194`) and `_run` (`L206`).
- `_run` calls `exit_ledger.rows`/`replacement_chain` (`L214`/`L215`), `exit_policy.exit_cycle` (`L235`), `exit_policy.decide` (`L260`), `exit_policy.is_stuck` (`L316`) and `exit_ledger.next_client_id` (`L330`).
- `exit_engine._append` calls `exit_ledger.append` (`exit_engine.py:L89`), which calls `sqlite_ledger.append_jsonl` (`exit_ledger.py:L48`).
- `exit_earnings.earnings_facts` calls the `earnings_calendar` estimate, StockAnalysis and Nasdaq readers (`L63`/`L75`/`L88`).
- `broker_mcp_bridge.operation` calls `exit_operation` (`L289`); `managed_reconciliation._reconcile_detailed_locked` calls `exit_replacements` (`L526`).

Monitoring, alerts and dashboard:
- `cron_failure_relay.compose` calls `alert_policy.classify` (`cron_failure_relay.py:L159`), `transient_streak` (`L168`) and `render` (`L178`).
- `autotrader._append_gate_event_row` calls `private_telemetry.append_private_row` (`autotrader.py:L750`). `gate_patterns.main` calls `find_patterns` (`gate_patterns.py:L300`).
- `scripts/check_reviewer_readiness.py` `main` calls `check` (`L117`), which calls `probe_once` (`L91`).
- `watchdog/cli.py` `_run_locked` calls `accounting.load_inception_baseline` (`L386`), `inception_account_baseline` (`L390`), `account_overview` (`L391`) and `thesis.approved_baselines` (`L427`).
- `thesis_criteria.apply` calls `normalize` (`thesis_criteria.py:L112`). Source text, no call edge: `alpha_radar.py:L2146` calls `thesis_criteria.apply` through a function-local import.
- `public_dashboard.build_data` calls `trade_record` (`L316`), `holding_plans` (`L317`) and `performance_history` (`L325`).

`reprice_exit` and `replace_order_by_id` have **no graph node**: they are operation-name strings and a remote MCP tool name, not Python symbols. The engine invokes them via the callable `bridge("reprice_exit", …)` parameter (`exit_engine.py:L336`; no AST call edge), and `exit_operation` handles that op at `broker_mcp_bridge.py:L522` and calls `replace_order_by_id` at `L526`. These are source-text facts, not graph edges.

## Rebuild recipe

Use an **absent**, dedicated scratch analysis directory. Never run `graphify extract .` in the operational checkout.

```sh
uv tool run --from graphifyy==0.9.75 python graphify-out/rebuild.py \
  304c370133b0948ed90d59129ee357977d884b3e /dedicated/non-deployed/analysis
# Inspect analysis/community-review.json and write 2–5 word names for every
# clustered community into graphify-out/.graphify_labels.json.
GRAPHIFY_VIZ_NODE_LIMIT=8000 uv tool run --from graphifyy==0.9.75 python graphify-out/rebuild.py \
  304c370133b0948ed90d59129ee357977d884b3e /dedicated/non-deployed/analysis --render
uv tool run --from graphifyy==0.9.75 graphify query \
  'alpha_radar live_research synthesize_candidate gather_evidence focused_retrieval'
uv tool run --from graphifyy==0.9.75 graphify query \
  'run_cycle scheduled_slot in_window main execute'
uv tool run --from graphifyy==0.9.75 graphify query \
  'opportunity_identity entry_authority research_memory'
uv tool run --from graphifyy==0.9.75 graphify query \
  'exit_engine exit_policy exit_earnings exit_ledger reprice_exit replace_order_by_id resolve_pending'
uv tool run --from graphifyy==0.9.75 graphify query \
  'liquidity_screen discovery_pipeline grouped_daily_closes refresh_liquidity_table market_calendar position_caps'
uv tool run --from graphifyy==0.9.75 graphify query \
  'entry_quote broker_normalization broker_mcp_bridge validate_order_with_details latest_trade_request delayed_quote_request'
```

Run the queries against a scratch copy of `graph.json`. Then refresh the query, benchmark, browser and read-only receipts and the artifact manifest, and verify all hashes and the source inventory. Labels may change when community membership changes. Retain raw health warnings. Never carry forward stale browser receipts or claim approval or deployment. The analysis cache, copied source and installed dependencies are intentionally not committed. This refresh is published as documentation only; it is not a deployment.
