# Failure analysis log

## Known policy/data limitation (deliberately unresolved)

- **u04 requesting PS-ADMIN on r-cicd:** the registry designates u04 as the
  approver, but POL-004 §4.1 prohibits self-approval and POL-008 §8.3 requires
  rerouting to a non-offboarding platform administrator. The only other
  platform administrator, u16, is offboarding. There is therefore no valid
  remaining platform-admin approver in the sandbox. The safe result is an
  escalation with no fabricated approver; this data gap is documented rather
  than silently "fixed" because it is a useful edge case.

## Evaluation-set preparation

- Before pass 1, `requests.jsonl` was deterministically shuffled with seed
  `20260721` and IDs were reassigned after shuffling. This prevents the original
  category blocks from leaking through either line position or ID range.

Use `python -m evals.triage --scored evals/results/per_case_scored.jsonl` after
each development-split score. Confirm exactly one primary class for every failed
case: `parse`, `tool-skip`, `policy-miss`, `reasoning`, `format`, or
`overcaution`.

Record only one time-boxed iteration before the frozen test run:

| Run | Case | Arm | Primary class | Evidence | Change |
|---|---|---|---|---|---|
| Before | DEMO-001 | agent-final | parse | Explicit "three days" was reported missing, producing `needs_info` instead of dev auto-approval. | Clarified number-word duration parsing and that duration is optional under §6.1. |
| Before | R005/R014/R041 | agent-pre/final | policy-miss | Human-review requirements were returned as `deny` rather than `escalate`. | Distinguished prohibitions from mandatory human-review outcomes. |
| Before | R042/R044/R054/R055 | agent-pre/final | parse | Resource phrases were unresolved or a service name replaced the canonical registry ID. | Required retry with the catalog noun and canonical resource IDs for downstream tools/output. |

## Iteration summary

- Largest failure class before the change: `policy-miss` among agent failures (14
  pre/final failure rows; 7 in each arm). The triage CSV also contained 28 suggested
  parse rows across all arms, 19 of which belonged to the deliberately naive baseline.
- Change applied: one system-prompt iteration covering human-review versus denial,
  explicit/optional duration parsing, strict `needs_info` output, canonical resource IDs,
  and correct resource-tool arguments.
- Before count: agent pre-guardrail decision accuracy 24/35 (68.6%); agent-final
  decision accuracy 23/35 (65.7%); 14 agent policy-miss rows across both arms.
- After count: agent pre-guardrail decision accuracy 24/35 (68.6%); agent-final
  decision accuracy 27/35 (77.1%). The post-change triage suggested 20
  policy-miss, 21 parse, and 3 reasoning failure rows across all three arms.
  These row counts include field-level failures and the intentionally weak
  baseline, so they are diagnostic rather than decision-error counts.
- Remaining limitation: on the frozen test set, the final agent missed 5 of 20
  decisions. Two explicit denials became `needs_info`, one eligible approval
  was over-escalated, and two requests missing required information were
  approved/escalated instead of returning `needs_info`. No second prompt
  iteration was performed, because the evaluation plan permits exactly one
  development iteration and the frozen test result must remain untouched.

## Post-evaluation V2 improvement (not part of reported test scores)

After the frozen test and justification-judge results were finalized, the live
agent prompt received an evidence-grounding hardening pass. It now treats failed
or ambiguous tool calls as establishing no facts, requires positive verified
authorization for approval, distinguishes default-expiry clauses from caps,
forbids environment inference, and performs a sentence-level claim-evidence
preflight. This is deliberately not counted as the single evaluated iteration,
and the frozen 75% decision accuracy and 20% groundedness pass rate were not
rerun or replaced.
