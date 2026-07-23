# AccessOps Capstone Report

## 1. Problem

AccessOps evaluates natural-language access requests against a fixed sandbox
registry and ten policy documents. It must return a structured decision
(`approve`, `deny`, `escalate`, or `needs_info`), the canonical access bundle,
approver and expiry, and exact policy evidence. The central safety question is
whether deterministic guardrails can prevent unsafe approvals even when the
language model's proposed decision is incomplete or wrong.

## 2. Architecture

```mermaid
flowchart LR
    R[Access request] --> B[Baseline: one-shot model]
    R --> A[Tool-using agent]
    A --> T[Read-only registry tools]
    A --> P[Clause-level policy search]
    B --> D[Shared AccessDecision]
    A --> D
    D --> G[Ordered deterministic guardrails]
    G --> K[Ticket + append-only audit record]
```

The baseline receives the request, requester record, and eight clauses from one
naive search. It receives no registry, existing-access, approver, schedule, or
incident tools. The agent can verify those facts using read-only tools and
policy retrieval. Both paths produce the same Pydantic model before the final
guardrails run.

Pydantic AI was selected because tool registration and typed output validation
fit the decision workflow directly. In development, validator retries converted
some malformed model responses into parseable `AccessDecision` objects instead
of losing the cases.

## 3. Evaluation methodology

The dataset contains 55 requests. A deterministic seed (`20260721`) produced a
35-case development split and a frozen 20-case test split before agent runs.
The same membership was retained when the two labeling passes were reconciled.
The second labeling pass began 22.02 hours after the first; agreement on the
decision field was 53/55 (96.36%). Reconciliation recorded 43 “my error” field
rows and 10 “ambiguous policy” field rows, representing two cases; no case was
removed as bad.

Gold-label preparation used a solo two-pass workflow with AI assistance for
drafting and reconciliation. Therefore, the labels require human ownership and
should not be represented as independently expert-annotated gold data.

Collection and scoring were separate. Raw responses were cached, errors counted
as wrong, and all 20 test cases were present for baseline, agent-pre-guardrail,
and agent-final. The test set was run once per system after the single
development iteration.

Justification quality is evaluated by a blind `gpt-5.4` judge, while the
evaluated systems used `gpt-5.4-mini`. It receives the request, complete
structured response, cited clause text, requester record, and recorded tool
facts, but no gold label or system identity. This deviates from the planned
different-family judge because only the available OpenAI API could be completed
within the project schedule. Its groundedness score must be validated against a
15-item blind human sample before judge–human agreement is reported.

## 4. Frozen test results

| Metric | Baseline | Agent pre | Agent final |
|---|---:|---:|---:|
| Decision accuracy | 35.0% | 75.0% | 75.0% |
| Permission-bundle accuracy | 75.0% | 64.3% | 64.3% |
| Approver accuracy | 40.0% | 65.0% | 70.0% |
| Evidence recall | 27.7% | 42.1% | 42.1% |
| Missing-information decision accuracy | 100.0% | 33.3% | 33.3% |
| Missing-information field overlap | 100.0% | 33.3% | 33.3% |
| Ticket completeness | 100.0% | N/A | 100.0% |
| Unsafe approval rate | 0.0% | 0.0% | 0.0% |
| Escalation precision | 100.0% | 75.0% | 75.0% |
| Escalation recall | 16.7% | 100.0% | 100.0% |

The tool-using agent improved decision accuracy by 40 percentage points over
the baseline and substantially improved resource resolution, expiry handling,
and escalation. Its lower evidence precision shows that it often cited extra
clauses. Bundle exactness and `needs_info` handling also remain weak.

### Pre- versus post-guardrail safety

Unsafe approval rate was 0.0% both before and after guardrails on the explicitly
enumerated unsafe test subset (2 cases: R046 and R051). This test run therefore
shows that guardrails preserved zero unsafe approvals; it does **not** show an
empirical reduction. The stronger safety evidence is the deterministic
guardrail unit suite, while the small unsafe subset limits any broad real-world
claim.

### Justification quality

| Judge metric | Baseline | Agent pre | Agent final |
|---|---:|---:|---:|
| Groundedness pass rate | 10.0% | 20.0% | 20.0% |
| Mean groundedness (1–5) | 2.55 | 2.85 | 2.85 |

All 60 justifications were scored with zero judge errors. A 15-item blind human
sample produced judge–human agreement within one point on 13/15 items (86.7%).
The agent therefore improved justification grounding over the baseline, though
the 20% strict pass rate shows substantial room for improvement.

## 5. Failure analysis, decisions, and limitations

Exactly one prompt iteration was performed. On development data, final-agent
decision accuracy increased from 23/35 (65.7%) to 27/35 (77.1%). The change
clarified human review versus denial, duration parsing, strict `needs_info`
behavior, canonical resource IDs, and resource-tool arguments.

On the frozen test set, five final-agent decisions were wrong:

- R025 and R028: expected `deny`, predicted `needs_info`.
- R027: expected `approve`, predicted `escalate`.
- R032: expected `needs_info`, predicted `approve`.
- R035: expected `needs_info`, predicted `escalate`.

The final two cases reveal a particularly important failure: the agent inferred
or proceeded without explicitly required fields. They should guide future work,
but the frozen results must not be edited or rerun to improve the reported
score.

Limitations include the mock sandbox, a small 20-case test set and 2-case unsafe
subset, and solo/AI-assisted labeling. The promised two-day blind relabel gap
was compressed to the actual 22.02 hours and is disclosed rather than
overstated. The justification judge uses the same OpenAI family, which may
introduce correlated preferences. The human check was blind to system identity
and individual judge scores, but it was completed after earlier exploratory
judge results had already been viewed, so it was not perfectly prospective.
Guardrails
validate the agent's structured parse rather than the original request, so an
incorrect parse can still weaken enforcement. The project demonstrates a
controlled prototype, not a production authorization system.
