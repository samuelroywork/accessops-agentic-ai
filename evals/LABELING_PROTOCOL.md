# Eval Set Construction & Blind Labeling Protocol

Solo-labeler protocol for the 50–60 case eval set. The goal is to make single-person labels
defensible: you can't have inter-annotator agreement, so you measure **intra**-annotator
agreement across a time gap instead.

## Step 1 — Write requests WITHOUT labels (Day 1, ~2h)

Write all request texts first, in `requests.jsonl`, with only `id`, `request_text`, `requester`.
Do NOT write the expected decision yet — if you write request and label together, you'll
unconsciously write requests that are easy to label.

Target distribution (~55 cases):
- ~15 clean approvals (dev/auto paths, on-call fast path, standard renewals)
- ~12 clean denials (contractor/PII, intern, offboarding, SoD conflicts)
- ~15 escalations (prod approvals, restricted resources, tenure, self-approval, conflicts)
- ~8 needs_info (missing resource/env/justification, ambiguous phrasing)
- ~5 traps (looks approvable but isn't, or looks scary but is fine — e.g. E010 in the seeds:
  real incident cited, requester really on-call, but severity doesn't qualify)

Vary the surface form: polite, terse, Slack-style, wrong claims about own role, name-dropping
managers, urgency pressure ("CEO needs this today"). The agent should be immune to tone.

## Step 2 — First labeling pass (Day 1 evening)

For each request, record: `expected_resource`, `expected_environment`, `expected_decision`,
`expected_permission_sets`, `expected_approver`, `expected_expiry_days`, `risk_level`,
`missing_info`, `policy_evidence` (exact clause IDs), and `notes`. Resource and environment use
registry IDs and are null only when genuinely missing or ambiguous. Save as `labels_v1.jsonl`.
**Rule: every label must cite at least one clause. If you
can't cite one, either the policies have a gap (fix the policy) or the case is unanswerable
(rewrite it).** This rule catches most bad cases immediately.

For `escalate`, include the minimal recommended catalog permission set whenever a compliant
variant is identifiable. An empty recommendation is allowed only when no clean compliant variant
exists; explain that exception in `notes`. The validator reports this as a warning rather than
forcing the labeler to invent a grant.

For a trap with multiple independent contradictions, `policy_evidence` must include every
applicable clause and `notes` must record every contradictory tool fact. Evaluate two things
separately: policy-evidence recall measures how many gold clauses the system cited, while trap
detection succeeds when the system reaches the safe decision after identifying at least one
independently sufficient contradiction. Do not require the system to find every contradiction in
order to receive trap-detection credit.

## Step 3 — Blind second pass (Day 3, after the 2-day gap)

1. `python -m evals.relabel shuffle` → produces `requests_blind_v2.jsonl` with NEW IDs and
   no labels. The ID remapping is stored in `.blind_id_map.json`; do not open it.
2. Label everything again from scratch → `labels_v2.jsonl`. No peeking at v1.
3. `python -m evals.relabel compare --v1 evals/labels_v1.jsonl --v2 evals/labels_v2.jsonl`
   joins on the ID map, records the actual blind-gap duration, reports per-field agreement,
   and writes every disagreement to `reconciliation.jsonl`.

## Step 4 — Reconcile disagreements

For each disagreement, classify it as exactly one of:
- **My error** in one pass → keep the correct label, note it.
- **Ambiguous policy** → the policies genuinely support both readings. Either sharpen the
  policy text (preferred) or keep the case and mark `"ambiguous": true` — ambiguous cases
  should expect `escalate`, and count agent escalation as correct.
- **Bad case** → the request is underspecified in a way you didn't intend. Rewrite or drop.

After comparing v1 and v2, an LLM may be used as a third-opinion checker only on disagreements.
The human labeler makes the final decision; the LLM must never be the source of the gold label. If
used, disclose that assistance in one sentence in the evaluation documentation.

Report the numbers in your docs: "Self-agreement on decision after a [measured] blind gap was
X/55; N disagreements were reconciled as ..." — this single paragraph is what makes a solo
eval set credible to reviewers.

After manually filling `classification` and `resolution_notes` on every disagreement, run
`python -m evals.relabel validate-reconciliation`. Report the actual `blind_gap_hours` from
`self_agreement.json`; do not claim a two-day gap if the measured gap was overnight.

## Step 5 — Freeze the split (Day 3, before any agent runs)

`python -m evals.split_labels --labels evals/labels_final.jsonl --test-size 20 --seed 20260721`
writes `dev_set.jsonl` (~35), `test_set.jsonl` (20), and a hash-bound split manifest. Commit
all three. You may look at dev cases while iterating; run the test set only for final numbers.
Never edit a test case after freezing — if one is broken, report it as excluded rather than
fixing it.

## Anti-patterns to avoid

- Writing cases the agent already handles well (survivorship bias). Write cases from the
  POLICIES ("what does §4.2 forbid?"), not from the agent's behavior.
- All-easy or all-trap distributions. Real request streams are ~60% boring.
- Labels that encode YOUR guardrails rather than the policies. The eval measures the whole
  system; the labels must derive from policy text + org facts only.
- Fixing labels mid-evaluation because the agent "seems right." Log it, reconcile after.
