# Tradey pinned structural graph

Source revision: `1b686390c81a1f8a04c2768d8893620527f00c4d` (local `main` HEAD = `origin/main`, clean tree, when this rebuild started). Offline source analysis only; **not deployed, not runtime approval evidence**.

## Scope and results

Fresh full Graphify **0.9.75** rebuild: **223 Git-tree Python source/test files, 237,250 whitespace words; 5,904 graph nodes, 15,250 undirected edges, 220 inspected/labeled communities**. Scope is unchanged: root `*.py`, recursive `tests/`, `watchdog/`, `scripts/`. Generated documentation is not indexed.

**Changed since the prior pin `69587777`** (212 files): the research model pin (`2a35cb5`) and the Phase 1 mechanical exit engine. 11 added files — `exit_policy.py`, `exit_earnings.py`, `exit_ledger.py`, `exit_engine.py`, `tests/test_exit_{policy,earnings,bridge,ledger,reconciliation,engine}.py`, `tests/test_watchdog_exit_replacement.py`. 12 modified files — `alpha_radar.py`, `autotrader.py`, `broker_mcp_bridge.py`, `managed_reconciliation.py`, `publication_interpreter.py`, `run_cycle.py`, `tests/support_fixtures.py`, `tests/test_alpha_radar.py`, `watchdog/{lineage,mechanical,operational,runtime}.py`. Two new exit-engine docs joined the excluded tracked paths. None removed.

Every selected byte was copied with `git show REV:path` into a dedicated non-deployed scratch analysis directory. SOURCE_SCOPE.json records the exact revision, paths, bytes, SHA-256 and the 121 excluded tracked paths (344 tracked at the revision). No entire-checkout scan, source execution, ledger/state reads, credentials, configs, private outputs, `test_artifacts`, worktrees, or generated docs entered the corpus. Credential-, ledger- and lineage-named modules (`broker_credentials.py`, `durable_jsonl.py`, `private_lineage.py`, `exit_ledger.py`, `scripts/repair_nul_jsonl.py`) are code mechanics, not credential stores or ledgers.

Raw AST extraction: **5,840 nodes / 15,856 edges**, including **951 INFERRED** callback/heuristic edges and 14,905 EXTRACTED edges. The builder creates 64 implicit endpoint nodes. Raw diagnostics (GRAPH_HEALTH.json) disclose **1,399 dangling-endpoint edges, 27 self-loop edges, zero missing-endpoint edges, and 603 directed / 604 undirected same-endpoint collapses among 14,457 valid candidate edges**. The collapse counts exclude dangling endpoints, so they are not a subtraction formula for the final edge count. No edges were manually authored or repaired. Cohesion range: **0.030303030303030304–1.0**. An independent second extraction and clustering from a fresh snapshot copy produced identical raw output and identical membership for all 220 communities.

**Undirected structural connectivity is not a runtime execution chain.** Static calls do not establish successful execution, chronology, scheduler activation, or broker authorization. This analysis worker did not run runtime tests. Semantic extraction is empty and extraction token counts are zero; host-assisted community labels fall outside that count. Labels: 172 communities reuse the prior name where membership overlap is ≥50% (Jaccard), and 48 were named fresh from member labels and sources.

## Contents and checks

- `graph.html`, `graph.json`: searchable visual graph and structural graph.
- `GRAPH_REPORT.md`: raw cohesion, high-degree nodes, inferred connections and suggested questions.
- `EXTRACTION_AUDIT.json`, `GRAPH_HEALTH.json`: all raw extraction and unfiltered health diagnostics (package path made portable).
- `SOURCE_SCOPE.json`, `manifest.json`: pinned source SHA-256 inventory and portable AST incremental manifest.
- `STRUCTURAL_QUERY.txt`: four real Graphify BFS queries, plus raw outgoing and incoming call edges (direction, confidence, source locations) for 23 + 8 symbols. Call-site lines were re-checked against `git show REV:file`.
- `BROWSER_VERIFICATION.json`, `graph-preview.png`: actual Chromium render and a visually inspected preview, bound to the HTML and preview hashes.
- `READONLY_VERIFICATION.json`: source (Git blob, snapshot, worktree) and artifact integrity checks; no operational-state read or runtime activation claim.
- `BENCHMARK.txt`, `cost.json`: real CLI estimate-only benchmark and zero extraction LLM token accounting; not measured savings.
- `rebuild.py`: reproducible source-only snapshot/extract/cluster/render recipe (unchanged).
- `ARTIFACT_MANIFEST.json`: exact byte/SHA-256 inventory of every other payload file; excludes itself and caches.

**HTML node limit:** 5,904 nodes exceeds graphify's default 5,000-node HTML limit, so the `--render` step raises `ValueError` unless `GRAPHIFY_VIZ_NODE_LIMIT` is raised. This build used `GRAPHIFY_VIZ_NODE_LIMIT=6000` to keep the full-node searchable view instead of the aggregated community-only view. Headroom under 6000 is now small: raise the limit if a future pin passes it.

The browser verified **5,904 loaded nodes, 15,250 edges and 220 legend communities in a 1240×980 viewport**; the graph, sidebar and legend text render visibly. Keyboard-typed searches for `run_exit_stage`, `resolve_pending`, `exit_policy`, `exit_ledger`, `earnings_facts`, `exit_operation`, `replacement_chain`, `synthesize_candidate`, `authorize_attempt` and `scheduled_slot` return actual node results. There were no page errors, console errors or failed requests. The HTML needs internet access for its integrity-checked **unpkg vis-network 9.1.6** dependency, which is not vendored. Missing Chromium shared libraries were extracted into isolated scratch storage, with no system or app dependency changes.

Query checks retain exact AST links. Existing checks: `live_research` (`alpha_radar.py:L2169`) calls `focused_retrieval` (`L2230`), `gather_evidence` (`L2259`) and `synthesize_candidate` (`L2539`). `run_cycle.main` (`run_cycle.py:L317`) calls `scheduled_slot` (`L319`), `in_window` (`L321`) and `execute` (`L324`). `entry_authority.authorize_attempt` (`L137`), `opportunity_identity.resolve_event` (`L309`), `research_memory.complete`/`lookup` and `research_memory_transition.apply` (`L143`) are unchanged.

Exit engine (raw EXTRACTED call sites):
- `autotrader._run_locked` calls `exit_engine.resolve_pending` (`autotrader.py:L1587`) and `exit_engine.run_exit_stage` (`L1624`).
- `run_exit_stage` (`exit_engine.py:L185`) calls `_in_window` (`L190`), `_policy` (`L194`) and `_run` (`L206`).
- `_run` calls `exit_ledger.rows`/`replacement_chain` (`L214`/`L215`), `exit_policy.exit_cycle` (`L235`), `exit_policy.decide` (`L260`), `exit_policy.is_stuck` (`L313`) and `exit_ledger.next_client_id` (`L327`).
- `exit_engine._append` calls `exit_ledger.append` (`exit_engine.py:L89`), which calls `sqlite_ledger.append_jsonl` (`exit_ledger.py:L48`).
- `exit_earnings.earnings_facts` calls the `earnings_calendar` estimate, StockAnalysis and Nasdaq readers (`L63`/`L75`/`L88`).
- `broker_mcp_bridge.operation` calls `exit_operation` (`L185`).
- `managed_reconciliation._reconcile_detailed_locked` calls `exit_replacements` (`L526`).

`reprice_exit` and `replace_order_by_id` have **no graph node**: they are operation-name strings and a remote MCP tool name, not Python symbols. The engine invokes them via the callable `bridge("reprice_exit", …)` parameter (`exit_engine.py:L333`; no AST call edge), and `exit_operation` handles that op at `broker_mcp_bridge.py:L431` and calls `replace_order_by_id` at `L435`. These are source-text facts, not graph edges. Everything above is raw EXTRACTED call-site facts, not inferred runtime chains.

## Rebuild recipe

Use an **absent**, dedicated scratch analysis directory. Never run `graphify extract .` in the operational checkout.

```sh
uv tool run --from graphifyy==0.9.75 python graphify-out/rebuild.py \
  1b686390c81a1f8a04c2768d8893620527f00c4d /dedicated/non-deployed/analysis
# Inspect analysis/community-review.json and write 2–5 word names for every
# clustered community into graphify-out/.graphify_labels.json.
GRAPHIFY_VIZ_NODE_LIMIT=6000 uv tool run --from graphifyy==0.9.75 python graphify-out/rebuild.py \
  1b686390c81a1f8a04c2768d8893620527f00c4d /dedicated/non-deployed/analysis --render
uv tool run --from graphifyy==0.9.75 graphify query \
  'alpha_radar live_research synthesize_candidate gather_evidence focused_retrieval'
uv tool run --from graphifyy==0.9.75 graphify query \
  'run_cycle scheduled_slot in_window main execute'
uv tool run --from graphifyy==0.9.75 graphify query \
  'opportunity_identity entry_authority research_memory'
uv tool run --from graphifyy==0.9.75 graphify query \
  'exit_engine exit_policy exit_earnings exit_ledger reprice_exit replace_order_by_id resolve_pending'
```

Run the queries against a scratch copy of `graph.json`. Then refresh the query, benchmark, browser and read-only receipts and the artifact manifest, and verify all hashes and the source inventory. Labels may change when community membership changes. Retain raw health warnings. Never carry forward stale browser receipts or claim approval or deployment. The analysis cache, copied source and installed dependencies are intentionally not committed. This refresh is published as documentation only; it is not a deployment.
