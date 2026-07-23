# AccessOps verification status

Verified on 2026-07-23 against the capstone checklist.

## Complete

- Sandbox validation passes: 18 users, 3 environments, 11 resources, 15
  permission sets, 40 policy clauses, and consistent references.
- Ten policy files contain the required 40 clause-level sections.
- The request set contains 55 cases. Both labeling passes contain 55 records;
  final reconciled labels validate successfully.
- The actual blind relabel gap was 22.02 hours. Decision agreement was 53/55
  (96.36%), and every reconciliation row is classified.
- The deterministic 35-development/20-test split and unsafe-case denominator
  are frozen with manifests.
- Registry tools, policy retrieval, shared schema, baseline, agent, guardrails,
  tickets, audit construction, and batch orchestration are implemented.
- Collection and scoring are separate and resumable. Frozen test outputs exist
  for all 20 cases in all three comparison arms with zero collection errors.
- Ticket completeness is scored for emitted baseline and final-agent tickets.
- The blind `gpt-5.4` justification judge scored all 60 `gpt-5.4-mini`
  justifications with zero errors.
- The 15-item human check is complete. Judge–human agreement within one point
  is 13/15 (86.7%).
- All 81 offline tests pass.
- The upload ZIP excludes `.venv`, `.git`, caches, audit runtime data, and local
  indexes while retaining code, labels, results, manifests, and documentation.

## Frozen headline results

| Metric | Baseline | Agent pre | Agent final |
|---|---:|---:|---:|
| Decision accuracy | 35.0% | 75.0% | 75.0% |
| Permission-bundle accuracy | 75.0% | 64.3% | 64.3% |
| Approver accuracy | 40.0% | 65.0% | 70.0% |
| Evidence recall | 27.7% | 42.1% | 42.1% |
| Unsafe approval rate | 0.0% | 0.0% | 0.0% |
| Escalation precision | 100.0% | 75.0% | 75.0% |
| Escalation recall | 16.7% | 100.0% | 100.0% |
| Ticket completeness | 100.0% | N/A | 100.0% |

Justification groundedness pass rate was 10% for the baseline and 20% for both
agent arms. Mean groundedness was 2.55 versus 2.85.

## Disclosed deviations and limitations

- The planned two-day blind-label gap was compressed to 22.02 hours.
- Gold-label drafting and reconciliation received AI assistance and require
  human ownership; they are not independently expert-annotated.
- The judge used the same OpenAI model family rather than a different family.
- The human check was completed after earlier exploratory judge results had
  been viewed, so it was not perfectly prospective.
- The test set has 20 cases and the unsafe subset has only 2 cases.
- A post-evaluation prompt hardening remains unmeasured and does not replace the
  frozen results.

## Manual submission tasks

- Export `REPORT.md` to a PDF no longer than five pages.
- Record and verify the demo video is no longer than three minutes.
- Commit intended artifacts, push the repository, and confirm reviewer access.
- Submit the repository, PDF, and video through the required form.

## Verification commands

```powershell
.\.venv\Scripts\python.exe sandbox\validate_org.py
.\.venv\Scripts\python.exe evals\validate_labels.py evals\labels_final.jsonl
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
git diff --check
```
