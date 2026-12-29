# Threat model

This covers one team that uses the app on one computer with synthetic data. It has had no external security review.

| Threat | Protection | Test |
|---|---|---|
| Someone reads another tenant's data | Row-level security in the database, besides the checks in the API | `test_another_tenant_cannot_reach_anything` |
| A stolen session | Random token, only its hash is stored, HttpOnly and SameSite cookie, 8 hours | `test_signing_in_and_out` |
| Another website sends requests | Origin check and CSRF token | `test_access.py` |
| Password guessing | Argon2id, limits per account and per address | `test_access.py` |
| Instructions hidden in logs, runbooks or incident text | The text is escaped and marked as data. The model has no tools. Code decides every check and every action | `test_answer_usage_and_model_are_reported` |
| The model invents evidence | Code looks up every quote and number | `test_an_invented_citation_is_sent_back_and_never_believed` |
| The model asks for data outside the incident | The policy refuses, and the evidence server checks again | `test_limits_scope_and_repeatability` |
| Someone approves their own request | Refused, and written to the audit log | `test_who_may_not_decide` |
| A proposal changes after it was read | The decision carries a digest that is checked twice | `test_only_the_proposal_that_was_read_can_be_approved` |
| An approver loses the role during the wait | Checked again just before the change | `test_nothing_changes_without_a_valid_approval` |
| Markup in a report | React shows text. The Markdown export escapes everything | `test_a_report_can_be_downloaded_without_active_content` |
| An API key leaks | Only the worker has it. It is masked in settings and never logged | `test_settings.py` |
| Costs run away | 12 AI calls and 200,000 tokens per run, reserved before each call | `test_the_call_limit_ends_the_run` |

## What remains

- **Data goes to the AI provider.** On Gemini's free tier Google may use it. Redaction removes common shapes of secrets, not all of them. Use synthetic data only.
- **A convincing but wrong argument** can pass every check. That is why a person decides.
- **The checkpoint tables have no row-level security.** Only the worker can read them.
- **Whoever controls the computer** controls the database and `.env`.
- **HTTPS is not included.** The app listens only on this computer. Do not publish the port without the steps in [operations](operations.md).
