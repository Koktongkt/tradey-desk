# Graph Report - pinned-source  (2026-12-16)

## Corpus Check
- 223 files · ~237,250 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 5904 nodes · 15250 edges · 220 communities (140 shown, 80 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 905 edges (avg confidence: 0.86)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Live Radar Research Core
- Workflow Test Imports
- Offline Test Guard Imports
- Opportunity Identity Binding Evidence
- Exit Engine Ledger Stage
- Watchdog Mechanical Lineage Tests
- Autotrader Broker Validation
- Opportunity State Tests
- Research Deadline Enrichment
- Managed Reconciliation Tests
- Discovery Pipeline Modules
- Watchdog Thesis Monitor Tests
- Entry Authority Execution Tests
- Opportunity Admin Tests
- Publication Interpreter Tests
- Publication Recovery Tests
- Watchdog Workflow Tests
- Trading Safety Tests
- Watchdog Accounting Benchmark
- Structured Extraction Tests
- Watchdog Store Reports
- Watchdog Persistence Reports
- Watchdog Runtime Adapters
- Extraction Compatibility Tests
- Public Dashboard Data
- Opportunity Admin Claims
- SQLite Durable Journals
- Pending Reconciliation Tests
- Execution Blocker Diagnostics
- Entry Eligibility Tests
- Managed Exit Reconciliation
- Keenable Extraction Worker
- Research Extraction Tests
- Opportunity Index Core
- Exit Bridge Reprice Tests
- Radar Source Validation
- Radar Intake Tests
- Focused Reuse Tests
- Watchdog Operational Snapshot Types
- Autotrader Locked Run Cycle
- Entry Authority Memory Transition
- Opportunity Radar Policy Tests
- Watchdog Accounting Tests
- Radar Research Memory
- Research Memory Store Tests
- Pipeline Dashboard Tests
- Candidate Alternatives Tests
- Pending Runtime Tests
- Publication Integration Tests
- Discovery Pipeline Tests
- Read-Only Broker Snapshots
- Publication Recovery Selection
- Focused Pipeline Tests
- Keenable Deadline Tests
- Memory Radar Tests
- Publication Observation Tests
- Opportunity Workflow Scenarios
- Watchdog Notification Tests
- Entry Fill Reconciliation
- Structured Batch Supervision
- Broker Order Collection
- Opportunity Identity Tests
- Watchdog Schedule Eligibility
- Broker MCP Bridge
- Retained Recovery Tests
- Publication Recovery Probes
- Radar Research Tests
- Opportunity Cutover Tests
- Entry Buy Eligibility
- Broker Bridge Tests
- Operational Snapshot Tests
- Broker Process Supervision
- Publication Observation Validation
- Exit Engine Stage Tests
- Extraction Provider Compatibility
- Cycle Cadence Tests
- Enrichment Diagnostics Tests
- Acquisition Research Tests
- Focused Search Tests
- Opportunity Test Fixtures
- Opportunity Cutover Activation
- Dashboard Publish Tests
- Batch Worker Tests
- Dossier Policy Retry Binding
- Thin Candidate URL Rescue
- Reopening Claim Administration
- Watchdog Source Discovery
- Opportunity Retention Tests
- Deferred Rescue Tests
- Research Extraction Dispatch
- Layered Test Runner
- Earnings Calendar Tests
- Runtime Credential Mechanics
- Focused Search Protocol
- Exit Policy Decision Tests
- Focused Coverage Execution
- Provider Gateway Classification
- Gateway Fallback Tests
- Focused URL Allocation
- Identity Acquisition Tests
- Retained Article Tests
- Review History Tests
- Bridge Reuse Contracts
- Run Cycle Entrypoint Audit
- Batch Supervisor Tests
- Radar Evidence Rescue
- Exit Earnings Facts Tests
- Extraction Boundary Tests
- Maintenance Reconciliation Tests
- Rescue Fairness Tests
- Daily Watchdog Tests
- Earnings Facts Fixtures
- Research Budget Guards
- Scout Freshness Tests
- Exit Replacement Reconciliation Tests
- Noop Cycle Tests
- Adversarial Notification Tests
- Extraction Capacity Probe
- Focused Handoff Tests
- Focused Pipeline Probes
- Publication Provenance Tests
- Dashboard Deployment Attempts
- Real Transport Tests
- Retrieval Concurrency Tests
- Focused Coverage Probe Script
- Publication Date Candidates
- Market Data Tests
- Opportunity Activation Tests
- Process Lifetime Tests
- Broker Normalization Helpers
- Fetch Fairness Tests
- Dashboard MCP Publishing
- Project Extraction Probe
- Earnings Resolution Tests
- URL Allocation Tests
- Activation Ordering Tests
- Test Architecture Tests
- Forward Lineage Tests
- Identity Gap Row Validation
- SEC Rescue Tests
- Broker Security Tests
- Concurrent Execution Tests
- Durable JSONL Tests
- Exit Ledger Tests
- Scout Reliability Guards
- Probe Child Diagnostics
- Order Notification Tests
- Date Candidate Tests
- Research Deadline Tests
- Probe Safety Guards
- Shadow Calibration Reports
- Offline Network Boundaries
- Focused Retrieval Reranking
- Discovery Collection Tests
- Dashboard Process Containment
- Readonly Qualification Tests
- Dashboard MCP Entrypoint
- Focused Search Recorder
- Reopening Claim Observations
- Retained Article Parsing
- Offline Research Budget Fixtures
- Acquisition Observation Tests
- Broker Calendar Tests
- Broker Normalization Unit Tests
- Memory Key Tests
- Acquisition Research Routing
- Compat Extraction Invocation
- Focused Capture Wrappers
- Provider Publication Tests
- Discovery State Tests
- Autotrader Exit Wiring Tests
- Protective Exit Tests
- Configured Broker Reader
- Issuer Publication Parsing
- Activation Version Support
- Radar Reuse Tests
- Discovery Evaluation Tests
- Identity Capture Tests
- Focused Pipeline Concurrency Tests
- Gap Retrieval Tests
- Issuer Capture Tests
- Runtime Path Tests
- Focused Capture Containers
- Evidence Readiness Tests
- Radar Notification Tests
- Acquisition Link Parser
- Discovery History Tests
- Discovery Process Tests
- Radar Identity Handoff
- Batch Entry Tests
- Primary Fetch Failure Tests
- Memory Workflow Tests
- Shadow Calibration Tests
- Correlated Research Run Context
- Provider Transport Failures
- JSONL NUL Repair
- Radar Rescue Fallbacks
- Entry Expiry Tests
- Keenable Response Fake
- Research Timestamp Tests
- Synthesis Horizon Tests
- Candidate Outcome Measurement
- Execution Policy Tests
- Capacity Probe Tests
- Radar Persistence Ordering
- Pathlike Launch Tests
- Watchdog CLI Budget
- Discovery Failure Errors
- Exact Exposure Tests
- Reconciliation Clock Fixture
- Dashboard Diagnostics Tests
- Portable Cron Tests
- Fixed Execution Clock
- Provider Publication Timestamp Tests
- Watchdog Report Locking

## God Nodes (most connected - your core abstractions)
1. `TradeySafetyTests` - 82 edges
2. `OpportunityStateTests` - 77 edges
3. `AlphaRadarTests` - 68 edges
4. `retain_article()` - 66 edges
5. `_run_locked()` - 64 edges
6. `build_lineage()` - 64 edges
7. `OpportunityAdminTests` - 62 edges
8. `RadarPolicyTests` - 62 edges
9. `live_research()` - 60 edges
10. `run_watchdog()` - 58 edges

## Surprising Connections (you probably didn't know these)
- `substitute()` --indirect_call--> `lock()`  [INFERRED]
  tests/test_watchdog_reports.py → entry_state.py
- `sleep()` --indirect_call--> `lock()`  [INFERRED]
  tests/test_watchdog_workflow.py → entry_state.py
- `read()` --calls--> `error()`  [INFERRED]
  tests/test_structured_extraction.py → extraction_worker.py
- `read_http_response()` --indirect_call--> `settimeout()`  [INFERRED]
  research_budget.py → tests/test_research_budget.py
- `rescued()` --indirect_call--> `target()`  [INFERRED]
  tests/test_acquisition_research.py → scripts/probe_focused_coverage.py

## Import Cycles
- 3-file cycle: `alpha_radar.py -> focused_pipeline.py -> focused_allocation.py -> alpha_radar.py`

## Communities (220 total, 80 thin omitted)

### Community 0 - "Live Radar Research Core"
Cohesion: 0.04
Nodes (77): is_observation_envelope(), append(), attach_sec_filing_dates(), build_source_receipts(), candidate_alternate_urls(), candidate_preflight(), CandidateRejection, _complete_memory() (+69 more)

### Community 1 - "Workflow Test Imports"
Cohesion: 0.06
Nodes (8): broker_snapshot(), policy_config(), technical_bars(), Clock, MarketWindowTests, ClockDate, Clock, SkipEventAuditTests

### Community 2 - "Offline Test Guard Imports"
Cohesion: 0.05
Nodes (9): _audit(), expected_local_control(), _finish(), install(), successful(), summary(), _unexpected(), blocked_probe() (+1 more)

### Community 3 - "Opportunity Identity Binding Evidence"
Cohesion: 0.05
Nodes (56): _directory(), _issuer(), literal_acquisition_links(), publish_lead(), _read_file(), read_lead(), _validate(), acquire_identity_captures() (+48 more)

### Community 4 - "Exit Engine Ledger Stage"
Cohesion: 0.05
Nodes (42): _active_intents(), _append(), _dec(), ExitStageFailure, _flatten(), visit(), _in_window(), _limit_price() (+34 more)

### Community 5 - "Watchdog Mechanical Lineage Tests"
Cohesion: 0.06
Nodes (22): repriced(), WatchdogExitReplacementTests, LineageTests, snapshots(), base_fixture(), MechanicalTests, observe(), stop_leg() (+14 more)

### Community 6 - "Autotrader Broker Validation"
Cohesion: 0.05
Nodes (52): _admissible_review(), aggregate_proposal_reviews(), _append_reviewer_diagnostic_row(), authoritative_bundle(), blocker_diagnostics_rows(), _bounded_protective_exit(), _broker_bridge(), build_canonical_proposal() (+44 more)

### Community 8 - "Research Deadline Enrichment"
Cohesion: 0.06
Nodes (38): _condition_enrichment(), cached_sec_release_history(), default_trusted_date_loader(), estimate_next_window(), extract_release_date(), _get_json(), _get_text(), nasdaq_earnings_date() (+30 more)

### Community 9 - "Managed Reconciliation Tests"
Cohesion: 0.06
Nodes (7): acquire(), EntryFillReplayTests, ManagedReconciliationTests, reconcile_batch(), competitor(), run(), transport()

### Community 10 - "Discovery Pipeline Modules"
Cohesion: 0.06
Nodes (37): collect_lanes(), one(), _error(), make_queries(), _project(), _parent(), read_history(), record_history() (+29 more)

### Community 11 - "Watchdog Thesis Monitor Tests"
Cohesion: 0.07
Nodes (19): thesis(), baseline(), BaselineTests, ClassificationTests, model(), model(), ConfigTests, model_output() (+11 more)

### Community 12 - "Entry Authority Execution Tests"
Cohesion: 0.06
Nodes (11): AuthorityTests, ProspectiveExecutionTests, _dossier(), _dt_shim(), EntryBoundaryTests, ExecutionCase, bridge(), FinalRecheckTests (+3 more)

### Community 13 - "Opportunity Admin Tests"
Cohesion: 0.08
Nodes (3): canonical_bytes(), digest_of(), OpportunityAdminTests

### Community 14 - "Publication Interpreter Tests"
Cohesion: 0.07
Nodes (7): InterpreterTests, runner(), factory(), LocalSupervisorTests, spawn(), page(), proposal()

### Community 15 - "Publication Recovery Tests"
Cohesion: 0.06
Nodes (9): observation(), page(), RecoveryTests, slow(), model(), model(), RecoveryWiringTests, gather() (+1 more)

### Community 16 - "Watchdog Workflow Tests"
Cohesion: 0.07
Nodes (17): NotificationWorkflowTests, broker_snapshot(), DeliveryAndLockTests, slow_broker(), MechanicalWorkflowTests, OperationalInputDigestTests, PathSafetyTests, broker() (+9 more)

### Community 18 - "Watchdog Accounting Benchmark"
Cohesion: 0.06
Nodes (29): BenchmarkTests, account_overview(), account_strategy(), collect(), _covers(), _drawdown(), _interval(), _marked_curve() (+21 more)

### Community 19 - "Structured Extraction Tests"
Cohesion: 0.06
Nodes (9): envelope(), module(), StructuredExtractionTests, dispatch(), dispatch(), dispatch(), read(), read() (+1 more)

### Community 20 - "Watchdog Store Reports"
Cohesion: 0.08
Nodes (39): _allowed_root(), _failed(), _input_digests(), _input_unchanged(), _mark_complete(), _realpath_strict(), _reporting_retry(), resolve_paths() (+31 more)

### Community 21 - "Watchdog Persistence Reports"
Cohesion: 0.08
Nodes (18): ReportTests, interrupt(), inject(), locked_read(), substitute(), observation(), StoreTests, _default_install() (+10 more)

### Community 22 - "Watchdog Runtime Adapters"
Cohesion: 0.04
Nodes (17): read(), RuntimeAdapterTests, run(), sleep(), broker(), read(), main(), BrokerFailure (+9 more)

### Community 23 - "Extraction Compatibility Tests"
Cohesion: 0.05
Nodes (15): AppOwnedQuerySafetyTests, module(), forbidden(), CompatibilityTests, importer(), sdk(), async_extract(), extract() (+7 more)

### Community 24 - "Public Dashboard Data"
Cohesion: 0.08
Nodes (28): bridge_command(), bridge_command(), broker_executable(), run_bridge(), default_bridge(), activity_summary(), build_data(), fetch_live_portfolio() (+20 more)

### Community 25 - "Opportunity Admin Claims"
Cohesion: 0.11
Nodes (35): lock(), _lock_once(), error(), activate(), _append_grant(), audit_history(), _canonical(), canonical_manifest_digest() (+27 more)

### Community 26 - "SQLite Durable Journals"
Cohesion: 0.13
Nodes (33): append_jsonl(), backup_database(), _canonical_lock(), check_deadline(), _connect(), database_path(), _database_rows(), _ensure_parent() (+25 more)

### Community 27 - "Pending Reconciliation Tests"
Cohesion: 0.09
Nodes (5): _candidate_hash(), NarrowRetrySemanticsTests, PendingObservationContinuationTests, RunIntegrationTests, broker()

### Community 28 - "Execution Blocker Diagnostics"
Cohesion: 0.09
Nodes (12): _candidate(), DryRunDiagnosticsTests, EarningsSpendingTests, approve(), _order(), _quote(), _run_in_root(), fake_bridge() (+4 more)

### Community 29 - "Entry Eligibility Tests"
Cohesion: 0.08
Nodes (13): canonical_digest(), EntryFixtureBase, add(), broker(), write(), EvaluateBuyFailClosedTests, EvaluateBuyTests, LocalEntryExclusionsTests (+5 more)

### Community 30 - "Managed Exit Reconciliation"
Cohesion: 0.10
Nodes (33): metadata(), process(), sessions(), validate_metadata(), check_exact_open_lineage(), check_pending_entries(), check_protection(), check_quantities() (+25 more)

### Community 31 - "Keenable Extraction Worker"
Cohesion: 0.06
Nodes (16): is_error_document(), declaration_failure(), main(), provider_rows(), bind_calls(), read_capture(), run_focused(), valid_request() (+8 more)

### Community 33 - "Opportunity Index Core"
Cohesion: 0.09
Nodes (28): allowance_identifier(), _attempt_authorized(), AttemptAuthorization, _AttemptSeal, authorize_current_attempt(), _baseline_exclusions(), _build(), _candidate_links() (+20 more)

### Community 34 - "Exit Bridge Reprice Tests"
Cohesion: 0.07
Nodes (9): _AcceptingAlpaca, BrokerMcpConfigTests, ExitReadbackTests, ExitSnapshotTests, FakeAlpaca, NoFallbackTests, RepriceExitTests, run() (+1 more)

### Community 35 - "Radar Source Validation"
Cohesion: 0.06
Nodes (25): extract_gateway_publication_date(), extract_page_text(), extract_published_at(), fetch_source(), fetch_source_via_gateway(), failed(), _gateway_provider_failure(), gather_evidence() (+17 more)

### Community 36 - "Radar Intake Tests"
Cohesion: 0.05
Nodes (4): AlphaRadarTests, _isolate_main_root(), _persistable_candidate(), _verified_sources()

### Community 37 - "Focused Reuse Tests"
Cohesion: 0.09
Nodes (10): result(), collected(), capture_module(), FocusedReuseTests, original(), row(), original(), original() (+2 more)

### Community 38 - "Watchdog Operational Snapshot Types"
Cohesion: 0.08
Nodes (12): DashboardRedesignTemplateTests, BrokerWorkerTests, _canonical(), _copied_database(), _loads(), _metadata(), _read_operational(), _unique_object() (+4 more)

### Community 39 - "Autotrader Locked Run Cycle"
Cohesion: 0.08
Nodes (27): _authorize_current_attempt(), broker_review_validation(), buy_eligibility_errors(), _daily_order_count(), dossier_already_reviewed(), emit_placing_notification_once(), entry_policy_version(), _final_entry_recheck_errors() (+19 more)

### Community 40 - "Entry Authority Memory Transition"
Cohesion: 0.13
Nodes (31): _approval(), AttemptProof, AuthorityError, authorize_attempt(), bind_candidate(), _BoundCandidate, _candidate(), _hash() (+23 more)

### Community 41 - "Opportunity Radar Policy Tests"
Cohesion: 0.09
Nodes (4): RadarPolicyTests, discovery(), scout(), synth()

### Community 42 - "Watchdog Accounting Tests"
Cohesion: 0.08
Nodes (3): AccountingTests, fixture(), rounded_fixture()

### Community 43 - "Radar Research Memory"
Cohesion: 0.10
Nodes (29): _read(), read_capture(), read_result(), _Cover, complete_work(), _document(), fresh(), issuer_for_pages() (+21 more)

### Community 44 - "Research Memory Store Tests"
Cohesion: 0.11
Nodes (7): append(), fail_ack(), MemoryStoreTests, fail_ack(), MemoryTransitionTests, lost(), race()

### Community 46 - "Candidate Alternatives Tests"
Cohesion: 0.11
Nodes (4): CandidateAlternativesTests, intake(), model(), prices()

### Community 47 - "Pending Runtime Tests"
Cohesion: 0.09
Nodes (4): pending(), PendingCapacityTests, ThreeRuntimeTests, broker()

### Community 48 - "Publication Integration Tests"
Cohesion: 0.08
Nodes (8): envelope(), PublicationIntegrationTests, interpreting(), recover(), interpret(), rescue(), runner(), raw()

### Community 49 - "Discovery Pipeline Tests"
Cohesion: 0.13
Nodes (9): prepare_prompt(), PipelineTests, state(), save(), collect(), prompt(), collection(), proposal() (+1 more)

### Community 50 - "Read-Only Broker Snapshots"
Cohesion: 0.13
Nodes (11): model(), model(), model(), BrokerBoundaryTests, BrokerSnapshotTests, bracket(), order(), PaginatedTransport (+3 more)

### Community 51 - "Publication Recovery Selection"
Cohesion: 0.11
Nodes (21): body_repair_needed(), interpret_publications(), diagnostics(), fail(), _prepare_request(), _valid_page(), build_observation(), _attach() (+13 more)

### Community 52 - "Focused Pipeline Tests"
Cohesion: 0.11
Nodes (16): SearchResult, SupervisorFailure, allocation(), candidates(), PipelineTests, run(), provider(), run() (+8 more)

### Community 53 - "Keenable Deadline Tests"
Cohesion: 0.09
Nodes (6): KeenableTests, connect(), payload(), TCPDeadlineTests, create(), dispatch()

### Community 54 - "Memory Radar Tests"
Cohesion: 0.10
Nodes (5): MemoryRadarTests, failed(), hold(), fetch(), writer()

### Community 55 - "Publication Observation Tests"
Cohesion: 0.15
Nodes (6): evaluate_publication(), validate_observation(), observe(), page_for(), PublicationObservationTests, article_page()

### Community 56 - "Opportunity Workflow Scenarios"
Cohesion: 0.09
Nodes (6): _digest(), original_text(), rebind_article(), OpportunityWorkflowScenario, discovery(), scout()

### Community 57 - "Watchdog Notification Tests"
Cohesion: 0.20
Nodes (5): NotificationTests, fail(), run(), observation(), _deliver()

### Community 58 - "Entry Fill Reconciliation"
Cohesion: 0.09
Nodes (16): _exit_trigger(), reconcile_managed_exits(), _reconcile_managed_exits_locked(), reconcile_pending_orders(), _reconcile_pending_orders_locked(), broker_order_notification_line(), EntryFillConflict, exact_terminal_readback() (+8 more)

### Community 59 - "Structured Batch Supervision"
Cohesion: 0.10
Nodes (17): batch_error(), extract_batch(), bounded(), valid_batch_request(), validate_batch_urls(), isolated_runpy_command(), check(), main() (+9 more)

### Community 60 - "Broker Order Collection"
Cohesion: 0.11
Nodes (27): gather(), gather(), delayed_fetch(), evidence(), fetch_late(), collect_broker(), pages(), read() (+19 more)

### Community 61 - "Opportunity Identity Tests"
Cohesion: 0.17
Nodes (5): resolve_event(), earnings_pages(), edited(), IdentityTests, ReceiptProvenanceTests

### Community 62 - "Watchdog Schedule Eligibility"
Cohesion: 0.14
Nodes (10): CalendarEdgeTests, CronContractTests, DailyEligibilityTests, MechanicalEligibilityTests, session(), utc(), eligibility(), eligible() (+2 more)

### Community 63 - "Broker MCP Bridge"
Cohesion: 0.18
Nodes (23): Alpaca, alpaca_mcp_config(), complete_open_orders(), earnings_state(), _exit_classify(), exit_operation(), exit_order(), _exit_price() (+15 more)

### Community 64 - "Retained Recovery Tests"
Cohesion: 0.14
Nodes (10): project_row(), _project(), _markdown_header(), publication_witnesses(), retain_article(), visible_header_text(), RetainedRecoveryTests, runner() (+2 more)

### Community 65 - "Publication Recovery Probes"
Cohesion: 0.09
Nodes (17): PublicationProcessError, run_publication_process(), admit(), evaluate(), evaluate_date_candidates(), evaluate_metadata_region(), main(), metadata_region_extract() (+9 more)

### Community 66 - "Radar Research Tests"
Cohesion: 0.10
Nodes (8): gather(), run(), rescue_after_fetch(), gather(), _dated_pair(), _research_none_result(), _research_run(), structured_scout()

### Community 67 - "Opportunity Cutover Tests"
Cohesion: 0.12
Nodes (3): CutoverTests, checked_append(), competing_activation()

### Community 68 - "Entry Buy Eligibility"
Cohesion: 0.13
Nodes (17): _aware_utc(), entry_observation(), EntryDecision, EntryStateError, evaluate_buy(), _evidence(), _finite_positive(), row_digest() (+9 more)

### Community 71 - "Broker Process Supervision"
Cohesion: 0.11
Nodes (12): _group_run(), cleanup(), freeze_kill_tree(), visit(), guardian_main(), identity(), main(), reap_owned() (+4 more)

### Community 72 - "Publication Observation Validation"
Cohesion: 0.11
Nodes (13): binding_contexts(), _contexts(), _current_article(), _dates(), _hash(), _instant_after(), normalize_support(), _page_valid() (+5 more)

### Community 73 - "Exit Engine Stage Tests"
Cohesion: 0.12
Nodes (5): at(), Bridge, calendar(), ExitEngineTests, earnings()

### Community 74 - "Extraction Provider Compatibility"
Cohesion: 0.15
Nodes (18): _available(), _call(), check_url(), CompatibilityError, _config(), _enabled(), _function(), _module() (+10 more)

### Community 76 - "Enrichment Diagnostics Tests"
Cohesion: 0.08
Nodes (8): EnrichmentDiagnosticsTests, loader(), run(), worker(), reason(), config(), __init__(), failure()

### Community 77 - "Acquisition Research Tests"
Cohesion: 0.19
Nodes (4): capture_identity_source(), AcquisitionResearchTests, opened(), bundle()

### Community 78 - "Focused Search Tests"
Cohesion: 0.12
Nodes (9): BoundaryTests, prepare(), run(), manifest(), ManifestTests, module(), QueryContractTests, ReceiptTests (+1 more)

### Community 79 - "Opportunity Test Fixtures"
Cohesion: 0.09
Nodes (7): missing_history_clearance_row(), missing_history_row(), policy_row(), synthetic_capture_ref(), synthetic_resolution(), synthetic_resolution_payload(), IdentityDiagnosticTests

### Community 80 - "Opportunity Cutover Activation"
Cohesion: 0.17
Nodes (16): activate_prospective(), active_baseline(), baseline_for_snapshot(), CutoverError, main(), _manifest(), manifest_digest(), _prefix_digest() (+8 more)

### Community 81 - "Dashboard Publish Tests"
Cohesion: 0.11
Nodes (8): EntryTests, run(), load(), NativeTests, connect(), PayloadTests, PublishTests, call()

### Community 82 - "Batch Worker Tests"
Cohesion: 0.15
Nodes (10): BatchWorkerTests, check(), primary(), rescue(), extract(), extract(), dispatch(), dispatch() (+2 more)

### Community 83 - "Dossier Policy Retry Binding"
Cohesion: 0.11
Nodes (13): _bind_policy_candidate(), _policy_reason(), _RadarAuthority, _resolve_policy(), _stored_policy_eligible(), pre_submission_retryable(), candidate_policy(), PolicyContext (+5 more)

### Community 84 - "Thin Candidate URL Rescue"
Cohesion: 0.12
Nodes (19): filter_evidence(), policy_bundle(), publication_handler(), recover_stage(), rescue_thin_candidates(), route_acquisition(), _post_fetch_rescue_steps(), candidate_rescue_url() (+11 more)

### Community 85 - "Reopening Claim Administration"
Cohesion: 0.13
Nodes (13): _verified_reopening_claim(), Condition, evaluate_condition(), make_reopening_claim(), restore_reopening_claim(), serialize_reopening_claim(), _verify_claim_against_index(), claim_digest() (+5 more)

### Community 86 - "Watchdog Source Discovery"
Cohesion: 0.14
Nodes (14): ConcreteSourceTests, discover(), inspect(), earnings_coverage(), fetch(), gap(), main(), public_url() (+6 more)

### Community 87 - "Opportunity Retention Tests"
Cohesion: 0.09
Nodes (6): gap_review_row(), gap_trade_row(), make_gap_root(), make_root(), RetentionTests, fail()

### Community 88 - "Deferred Rescue Tests"
Cohesion: 0.14
Nodes (5): BundleRescueTests, rescue(), synth(), _deferred_scout(), _event_pages()

### Community 89 - "Research Extraction Dispatch"
Cohesion: 0.16
Nodes (16): extract(), _bind(), _bounded(), _compat_reason(), _envelope(), _error(), extract_owned_tool(), extract_tool() (+8 more)

### Community 90 - "Layered Test Runner"
Cohesion: 0.16
Nodes (12): build_suite(), changed_operational_paths(), discover_modules(), _file_state(), load_manifest(), main(), modules_for_tier(), parse_args() (+4 more)

### Community 92 - "Runtime Credential Mechanics"
Cohesion: 0.13
Nodes (8): configured_alpaca_env(), worker_command(), focused_command(), read_mcp_env_process(), _executable(), hermes_cli(), hermes_runtime(), BrokerCredentialTests

### Community 93 - "Focused Search Protocol"
Cohesion: 0.13
Nodes (9): run_private_child(), _parse_manifest(), parse_search_manifest(), read_search_capture(), search_alternatives(), _search_command(), SearchProtocolError, SearchReceipt (+1 more)

### Community 94 - "Exit Policy Decision Tests"
Cohesion: 0.18
Nodes (5): DecideTests, et(), ExitCycleTests, LastPlannedSessionTests, pos()

### Community 95 - "Focused Coverage Execution"
Cohesion: 0.11
Nodes (11): finish(), account(), execute(), focus(), worker(), guarded_command(), qualify_owned(), command() (+3 more)

### Community 96 - "Provider Gateway Classification"
Cohesion: 0.13
Nodes (7): loads_strict(), classify(), provider_client(), serve(), strict_json(), _strict_json(), _transport_json()

### Community 97 - "Gateway Fallback Tests"
Cohesion: 0.12
Nodes (3): GatewayFallbackGuardTests, direct(), fallback()

### Community 98 - "Focused URL Allocation"
Cohesion: 0.18
Nodes (10): allocate_urls(), Allocation, _syntax_valid(), _check(), extract_allocated(), FocusedFailure, FocusedResult, run_focused_pipeline() (+2 more)

### Community 99 - "Identity Acquisition Tests"
Cohesion: 0.17
Nodes (4): opened(), IdentityAcquisitionTests, opened(), opened()

### Community 102 - "Bridge Reuse Contracts"
Cohesion: 0.13
Nodes (7): error_envelope(), BridgeCommandTests, BridgeFailureDiagnosticsTests, BridgeRetryTests, _fail_process(), _ok_process(), SnapshotErrorContractTests

### Community 103 - "Run Cycle Entrypoint Audit"
Cohesion: 0.24
Nodes (14): audit_result(), cli(), completed_today(), exact_line(), execute(), exit_audit_fields(), exit_notice(), main() (+6 more)

### Community 104 - "Batch Supervisor Tests"
Cohesion: 0.14
Nodes (3): assert_dead(), BatchSupervisorTests, launch()

### Community 105 - "Radar Evidence Rescue"
Cohesion: 0.12
Nodes (4): fetch(), fetch(), _body(), rescue_url()

### Community 106 - "Exit Earnings Facts Tests"
Cohesion: 0.20
Nodes (5): EarningsFactsTests, facts(), Fake, nasdaq_payload(), sa_page()

### Community 107 - "Extraction Boundary Tests"
Cohesion: 0.15
Nodes (3): ProbeTests, broken(), worker()

### Community 109 - "Rescue Fairness Tests"
Cohesion: 0.17
Nodes (7): replay(), gateway(), gather(), run(), sec(), spend(), RescueFairnessTests

### Community 110 - "Daily Watchdog Tests"
Cohesion: 0.23
Nodes (5): DailySeamTests, slow_broker(), DailyWorkflowTests, broken_install(), read_source_state()

### Community 111 - "Earnings Facts Fixtures"
Cohesion: 0.12
Nodes (8): rejection(), setup_key(), EarningsFacts, no_earnings(), RunCycleExitAuditTests, calendar(), session(), StuckTests

### Community 112 - "Research Budget Guards"
Cohesion: 0.13
Nodes (6): search_done(), adopt(), ResearchBudgetGuardTests, focused(), gather(), process()

### Community 113 - "Scout Freshness Tests"
Cohesion: 0.11
Nodes (5): raw(), _bad_response(), _empty_response(), _RawResponse, RetrievalHardeningTests

### Community 115 - "Noop Cycle Tests"
Cohesion: 0.25
Nodes (6): _candidate(), NoOpCycleSkipTests, _proposal(), _review_ts(), ReviewBundleStripTests, _snapshot_with_bars()

### Community 116 - "Adversarial Notification Tests"
Cohesion: 0.16
Nodes (3): AdversarialNotificationTests, fail_install(), build_operational_root()

### Community 117 - "Extraction Capacity Probe"
Cohesion: 0.22
Nodes (13): failed_urls(), main(), observe(), route(), save(), summarize(), wrapped_keyless(), wrapped_primary() (+5 more)

### Community 121 - "Dashboard Deployment Attempts"
Cohesion: 0.19
Nodes (7): classify(), _collect_attempt(), deploy(), main(), record_attempt(), run_attempt(), collector()

### Community 122 - "Real Transport Tests"
Cohesion: 0.18
Nodes (3): RealTransportTests, vendor(), extract()

### Community 124 - "Focused Coverage Probe Script"
Cohesion: 0.21
Nodes (10): search_prompt(), valid_url(), child_state_redirect(), main(), parse_as_of(), private_path(), qualify_pages(), run_probe() (+2 more)

### Community 125 - "Publication Date Candidates"
Cohesion: 0.14
Nodes (5): _attr_value(), date_candidate_text(), _ld_article_dates(), _publish_meta(), _RetainedHTML

### Community 126 - "Market Data Tests"
Cohesion: 0.17
Nodes (4): _daily_payload(), _grouped_payload(), MarketDataTests, _PayloadResponse

### Community 129 - "Broker Normalization Helpers"
Cohesion: 0.22
Nodes (9): average_volume(), completed_session_average_volume(), daily_bars_request(), find_mapping_with_keys(), latest_quote_request(), massive_daily_bars(), symbol_bars(), symbol_mapping() (+1 more)

### Community 130 - "Fetch Fairness Tests"
Cohesion: 0.15
Nodes (6): geturl(), page(), fetch(), lookup(), verify(), blocked()

### Community 131 - "Dashboard MCP Publishing"
Cohesion: 0.26
Nodes (8): decode_result(), native_publish(), call(), payload(), publish(), bounded(), Rejected, worker_main()

### Community 132 - "Project Extraction Probe"
Cohesion: 0.23
Nodes (9): child(), observe(), profile(), tool_driver(), main(), run_probe(), transport_start(), validate_cohort() (+1 more)

### Community 133 - "Earnings Resolution Tests"
Cohesion: 0.36
Nodes (3): EarningsResolutionTests, original(), retained()

### Community 135 - "Activation Ordering Tests"
Cohesion: 0.29
Nodes (3): ActivationOrderingTests, reviewer(), reviews()

### Community 137 - "Forward Lineage Tests"
Cohesion: 0.19
Nodes (3): ForwardLineageTests, broker(), broker()

### Community 138 - "Identity Gap Row Validation"
Cohesion: 0.17
Nodes (7): _validated_identity_record(), _checked_source_row(), extract_row_symbol(), _gap_source_row(), _source_row(), _unresolved_record(), _validate_gap_record()

### Community 139 - "SEC Rescue Tests"
Cohesion: 0.19
Nodes (5): fake_urlopen(), fake_urlopen(), fake_urlopen(), fake_urlopen(), _json_response()

### Community 140 - "Broker Security Tests"
Cohesion: 0.31
Nodes (3): BrokerSecurityEnvelopeTests, _FixtureSession, _security_envelope()

### Community 144 - "Scout Reliability Guards"
Cohesion: 0.17
Nodes (3): ScoutReliabilityGuardTests, gateway(), fetch()

### Community 145 - "Probe Child Diagnostics"
Cohesion: 0.23
Nodes (7): child_diagnostics(), event(), measured_envelope(), measured_size(), save(), write(), child_sinks()

### Community 149 - "Probe Safety Guards"
Cohesion: 0.27
Nodes (8): observed(), install_safety(), allowed(), audit(), guard_fd_write(), call(), guarded_open(), target()

### Community 150 - "Shadow Calibration Reports"
Cohesion: 0.36
Nodes (6): _broker_outcomes(), calibration_report(), main(), measure_outcomes(), record_decision(), refresh()

### Community 151 - "Offline Network Boundaries"
Cohesion: 0.25
Nodes (4): install(), guard(), local(), OfflineBoundaryTests

### Community 156 - "Dashboard MCP Entrypoint"
Cohesion: 0.38
Nodes (6): helper(), main(), runtime_command(), save_receipt(), run_owned(), in_window()

### Community 157 - "Focused Search Recorder"
Cohesion: 0.33
Nodes (3): SearchRecorder, captured(), captured_async()

### Community 158 - "Reopening Claim Observations"
Cohesion: 0.24
Nodes (6): observe_completed_close(), _restore_observation(), ConditionObservation, observation_digest(), _ObservationSeal, seal_observation()

### Community 161 - "Acquisition Observation Tests"
Cohesion: 0.20
Nodes (4): gather(), rescued(), synth(), recovered()

### Community 165 - "Acquisition Research Routing"
Cohesion: 0.22
Nodes (5): acquisition_hint(), is_research_only_input(), _retain_acquisition_research(), acquisition_notes(), acquisition_observation_captures()

### Community 166 - "Compat Extraction Invocation"
Cohesion: 0.42
Nodes (8): _invoke(), run(), call(), keyless(), primary(), _remaining(), _rows(), _safe_urls()

### Community 167 - "Focused Capture Wrappers"
Cohesion: 0.25
Nodes (5): Recorder, captured(), dispatch(), main(), handler()

### Community 168 - "Provider Publication Tests"
Cohesion: 0.25
Nodes (3): provider_publication(), invoke(), invoke()

### Community 171 - "Protective Exit Tests"
Cohesion: 0.22
Nodes (3): _protective_exit_parent(), worker(), broker()

### Community 172 - "Configured Broker Reader"
Cohesion: 0.28
Nodes (3): ConfiguredBrokerTests, collect_configured(), main()

### Community 174 - "Activation Version Support"
Cohesion: 0.32
Nodes (3): activation_version(), ActivationStateError, require_supported_activation()

### Community 194 - "Correlated Research Run Context"
Cohesion: 0.50
Nodes (4): correlated_research_run(), wrapped(), identity_acquisition(), _State

### Community 196 - "JSONL NUL Repair"
Cohesion: 0.60
Nodes (3): _constant(), _object(), recover()

### Community 204 - "Candidate Outcome Measurement"
Cohesion: 0.67
Nodes (3): append(), main(), measure()

## Knowledge Gaps
- **80 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `RadarPolicyTests` connect `Opportunity Radar Policy Tests` to `Acquisition Observation Tests`, `Offline Test Guard Imports`, `Workflow Test Imports`, `Acquisition Research Tests`, `Radar Persistence Ordering`, `Opportunity Workflow Scenarios`, `Opportunity Admin Claims`, `Radar Stored Candidate Reuse`, `Primary Fetch Failure Tests`?**
  _High betweenness centrality (0.030) - this node is a cross-community bridge._
- **Why does `AlphaRadarTests` connect `Radar Intake Tests` to `Workflow Test Imports`, `Radar Research Tests`, `Radar Rescue Fallbacks`, `Article Extraction Tests`, `Radar Evidence Rescue`, `Scout Freshness Tests`, `Runtime Credential Mechanics`?**
  _High betweenness centrality (0.029) - this node is a cross-community bridge._
- **Why does `build_lineage()` connect `Watchdog Mechanical Lineage Tests` to `Workflow Test Imports`, `Offline Test Guard Imports`, `Watchdog Operational Snapshot Types`, `Watchdog Accounting Tests`, `Watchdog Accounting Benchmark`, `Watchdog Store Reports`?**
  _High betweenness centrality (0.026) - this node is a cross-community bridge._
- **Should `Live Radar Research Core` be split into smaller, more focused modules?**
  _Cohesion score 0.037037037037037035 - nodes in this community are weakly interconnected._
- **Should `Workflow Test Imports` be split into smaller, more focused modules?**
  _Cohesion score 0.055134925257231605 - nodes in this community are weakly interconnected._
- **Should `Offline Test Guard Imports` be split into smaller, more focused modules?**
  _Cohesion score 0.054343434343434346 - nodes in this community are weakly interconnected._
- **Should `Opportunity Identity Binding Evidence` be split into smaller, more focused modules?**
  _Cohesion score 0.04923206395960446 - nodes in this community are weakly interconnected._