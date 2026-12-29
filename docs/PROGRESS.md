# Progress

**Finished:** all eight phases, on 2026-12-29
**Open:** the first run of GitHub Actions, and a live test with Claude

| Phase | Scope | State |
|---|---|---|
| 0 | Discovery and plan | Done |
| 1 | Walking skeleton: database, health API, web shell, CI | Verified locally; CI has not run on GitHub |
| 2 | Identity, tenant isolation, incidents, durable jobs | Verified locally |
| 3 | Simulated data and MCP evidence tools | Verified locally |
| 4 | Document retrieval and model providers | Verified locally and live with Gemini |
| 5 | Investigation graph and workspace | Verified locally and live with Gemini |
| 6 | Approvals, reports and reviewed memory | Verified locally and live with Gemini |
| 7 | Remaining screens, experiments and operations | Verified locally |
| 8 | Release rehearsal | Done from a clean copy |

Results, real AI runs and limits are in [verification](verification.md).

## Verified commands (2026-12-29, Windows)

`T` stands for `docker compose -f compose.test.yaml`.

| Command | Result |
|---|---|
| `python -m ruff check .`, `python -m ruff format --check .`, `python -m mypy` | Clean |
| `T run --build --rm tests -q tests/unit tests/contract tests/integration --ignore=tests/integration/models` | 215 passed |
| `T --profile models run --build --rm models -q tests/integration/models` | 15 passed, real search models |
| `T run --build --rm web` | Type check, lint and 15 tests passed |
| `python tests/smoke/browser_journey.py` | Passed in Edge |
| `python tests/smoke/backup_restore.py` | Restored, approved and applied exactly once |

On a 16 GB computer, do not run all of these together. That used up the memory.

## Phase 2 gate

| Requirement | Evidence |
|---|---|
| A user sees their own incident; another tenant cannot | `test_another_tenant_cannot_reach_anything` |
| A duplicate submit does not duplicate work | `test_simultaneous_submits_create_one_incident` |
| Restart and reconnect keep progress | `test_a_crashed_worker_is_replaced_and_cannot_write_later`, browser journey |

## Phase 3 gate

| Requirement | Evidence |
|---|---|
| Repeated reads are identical; limits, paging and scope hold | `test_limits_scope_and_repeatability` |
| No data differs from missing telemetry | `test_missing_telemetry_is_not_reported_as_quiet` |
| Real MCP child process over stdio | All of `test_evidence.py` uses `open_broker` |
| Evidence links resolve exactly | `test_collection_run_fills_the_ledger` |

## Phase 4 gate

| Requirement | Evidence |
|---|---|
| Indexing again changes nothing; a failed update keeps the old library | `test_indexing_again_changes_nothing`, `test_a_failed_update_leaves_the_old_library` |
| Tenant, service and time filters | `test_other_services_and_tenants_are_not_searched`, `test_a_later_version_is_invisible_to_an_earlier_incident` |
| Exact identifiers and questions by meaning | `test_an_exact_identifier_wins_over_similar_text`, `test_questions_find_the_right_runbook` |
| Reranking can be switched and is recorded | `test_stages_are_recorded_and_can_be_switched` |
| Quotes are exact lines | `test_passages_are_exact_lines_of_the_file` |
| Real embedding and reranking through MCP | `test_collection_uses_the_real_models_through_mcp` |
| Real AI answer | `check-ai` on 2026-12-29: `gemini-helium` answered correctly in 4.6 s. Claude is contract-tested only |

## Phase 5 gate

| Requirement | Evidence |
|---|---|
| A supported finding and a defensible inconclusive one with a real AI | SIM-7F3A and SIM-E62D in [verification](verification.md) |
| Bounded rounds and calls | `test_one_follow_up_round_and_then_it_stops`, `test_the_call_limit_ends_the_run` |
| Malformed answers, missing parts, invented references | `test_malformed_answers_end_in_a_partial_report`, `test_a_broken_source_does_not_disappear`, `test_an_invented_citation_is_sent_back_and_never_believed` |
| Restart and token counts | `test_a_restart_continues_without_repeating_work` |

## Phase 6 gate

| Requirement | Evidence |
|---|---|
| Unauthorized and self-approval denied | `test_who_may_not_decide` |
| Rejection, expiry and a lost role change nothing | `test_nothing_changes_without_a_valid_approval` |
| Altered proposals and duplicate decisions | `test_only_the_proposal_that_was_read_can_be_approved`, `test_deciding_twice` |
| A crash on either side of the change is safe | `test_a_crash_around_the_change_applies_it_once` |
| Only the overlay changes, and a measurement decides | `test_an_approved_change_is_applied_and_then_measured`, `test_actions.py` |
| Reviewed incidents: later ones only, not after withdrawal | `test_a_reviewed_incident_helps_later_ones_only` |

## Phase 7 gate

| Requirement | Evidence |
|---|---|
| Browser: create, watch, open a citation, decide, report | `tests/smoke/browser_journey.py` |
| Each setting changes what runs | `test_experiments.py`, `test_stages_are_recorded_and_can_be_switched` |
| The export matches its schema | `test_the_export_is_complete_valid_and_private`, `test_the_published_schema_is_current` |
| Backup and restore with a waiting approval | `tests/smoke/backup_restore.py` |

## Differences from the specification

- AI time and call limits are higher, see [ADR 0005](adr/0005-investigation-graph.md).
- There are no trace spans or metrics endpoint. Runs record their timing, and logs are structured.
- Old data is not deleted automatically. [Operations](operations.md) suggests periods.
