# AccessOps

AccessOps compares a deliberately naive, single-call RAG baseline with a
tool-using access-decision agent. Both use the same OpenAI model and Pydantic
output schema. Deterministic guardrails then produce the final recommendation,
ticket, and append-only audit record; no code grants access directly.

## What this repository runs

The project has four main execution paths:

1. deterministic validation and unit tests, which require no API key;
2. one access request through the baseline or agent;
3. the Streamlit browser interface;
4. collection and scoring of the frozen evaluation set.

Run every command from the `Capstone_Project_Group6\accessops` directory. In
PowerShell, confirm the correct location with:

```powershell
Get-Location
Test-Path .\app
Test-Path .\evals
Test-Path .\requirements.txt
```

All three `Test-Path` commands must return `True`.

## 1. Install and configure the project

### Windows PowerShell

Use Python 3.10 or newer (Python 3.11 is a good default):

```powershell
cd C:\path\to\Capstone_Project_Group6\accessops
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Activation is optional. Every Windows command in this README calls the virtual
environment's Python directly, so it still works when PowerShell script
execution is disabled. If activation is allowed, use:

```powershell
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks that script, either continue without activation or allow it
only for the current terminal:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Set the API key in the same PowerShell window used to run the project. Replace
the placeholder with the real key; do not put a real key in `.env.example`,
source code, screenshots, or Git:

```powershell
$env:OPENAI_API_KEY = "paste-your-key-here"
$env:ACCESSOPS_MODEL = "openai:gpt-5.4-mini"
```

Check that the variables exist without printing the secret:

```powershell
if ($env:OPENAI_API_KEY) { "API key is set" } else { "API key is missing" }
$env:ACCESSOPS_MODEL
```

Environment variables set this way last only for the current terminal. Close the
terminal to remove them.

### macOS or Linux

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
export OPENAI_API_KEY="paste-your-key-here"
export ACCESSOPS_MODEL="openai:gpt-5.4-mini"
```

The evaluated systems use the same model, temperature `0`, and seed `20260721`.
The seed is best-effort and cannot make an external API perfectly deterministic.
Configuration is centralized in `app/config.py`; `.env.example` lists the
supported environment-variable names.

## 2. Verify deterministic components

These checks make no OpenAI calls. On Windows:

```powershell
.\.venv\Scripts\python.exe sandbox\validate_org.py
.\.venv\Scripts\python.exe evals\validate_requests.py
.\.venv\Scripts\python.exe evals\validate_labels.py evals\labels_final.jsonl
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m app.policy_search --fallback-query "contractor production access" --k 3
```

Expected results:

- organization validation reports 18 users, 11 resources, 15 permission sets,
  and 40 policy clauses;
- label validation reports 55 labels for 55 requests;
- the unit-test command finishes with `Ran 81 tests` and `OK`;
- policy search returns ranked policy clauses.

Equivalent commands in an activated macOS/Linux environment are:

```bash
python sandbox/validate_org.py
python evals/validate_requests.py
python evals/validate_labels.py evals/labels_final.jsonl
python -m unittest discover -s tests -v
python -m app.policy_search --fallback-query "contractor production access" --k 3
```

The fallback retriever needs no model or network and provides a deterministic
lexical-retrieval comparison; Chroma tests semantic retrieval over the identical
40 clause chunks. Chroma is optional. Build its persistent index with:

```powershell
.\.venv\Scripts\python.exe -m app.policy_search
```

## 3. Smoke-test the OpenAI setup

Do this before an evaluation run. It makes one request through the configured
Pydantic AI model and must print `ok`:

```powershell
.\.venv\Scripts\python.exe -m app.smoke
```

If it prints only `ok`, that is expected: it confirms that the API key, model,
network, and Pydantic AI provider work. It does not evaluate an access request.

## 4. Run one access request

The following command runs a full request through the same orchestration entry
point used by the evaluation and Streamlit demo:

```powershell
.\.venv\Scripts\python.exe -m app.decide `
  --system agent `
  --id DEMO-001 `
  --requester u05 `
  --request "Need read access to dev payment-service logs for three days to debug a failed integration test."
```

The JSON output contains the raw model decision, deterministic guardrail
overrides, final recommendation, policy evidence, tool trace, ticket, and audit
metadata. A final `approve` is a recommendation only; this project never changes
real access.

Use `--system baseline` to run the one-shot comparison system:

```powershell
.\.venv\Scripts\python.exe -m app.decide `
  --system baseline `
  --id DEMO-BASELINE-001 `
  --requester u05 `
  --request "Need read access to dev payment-service logs for three days to debug a failed integration test."
```

Useful manual test scenarios:

- approval: requester `u05`, development payment-service log read for three days;
- denial: requester `u05`, production customer PII read for seven days;
- ambiguity: requester `u02`, “production database access” without identifying
  which database.

## 5. Run the Streamlit interface

```powershell
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

Streamlit prints a local address, normally `http://localhost:8501`. Open it in a
browser, select `agent`, choose a requester, enter a request, and click
**Evaluate request**. The page displays:

- the final decision and explanation;
- resolved resource, environment, permission, approver, and expiry;
- pre-guardrail versus final decision;
- ordered guardrail overrides;
- policy evidence and tool trace;
- generated ticket details.

Keep the launching terminal open while using the page. Stop Streamlit with
`Ctrl+C`.

## 6. Run a JSONL batch

```powershell
.\.venv\Scripts\python.exe -m app.decide `
  --system agent `
  --batch evals\dev_set.jsonl `
  --out evals\results\agent_dev_demo.jsonl
```

Batch execution is sequential. Each input row produces an output row, including
an error field if a case fails.

## 7. Prepare frozen evaluation inputs

`evals/eval_seed.jsonl` is a template, not the final evaluation. Complete the
manual label and blind-reconciliation workflow first, validate it, and freeze
separate development and test JSONL files. Do not edit the test file after the
final collection begins.

```bash
python evals/validate_labels.py evals/labels_v1.jsonl
python -m evals.relabel shuffle
# Label requests_blind_v2.jsonl manually as labels_v2.jsonl, then compare:
python -m evals.relabel compare \
  --v1 evals/labels_v1.jsonl \
  --v2 evals/labels_v2.jsonl
# Fill every reconciliation classification and resolution note, then validate:
python -m evals.relabel validate-reconciliation
python -m evals.split_labels \
  --labels evals/labels_final.jsonl \
  --test-size 20 \
  --seed 20260721
python -m evals.run_eval freeze-unsafe-set \
  --labels evals/test_set.jsonl \
  --out evals/unsafe_case_ids.json
```

The `freeze-unsafe-set` command materializes the unsafe-approval denominator as
explicit, reviewable case IDs and binds it to the test-label file's SHA-256 hash.

Commit the finalized code and frozen inputs before final collection so the
manifest points to a meaningful commit and can report a clean worktree.

## 8. Collect raw model outputs

Collection is sequential, catches errors per case, and resumes by skipping every
ID already present in its output. An errored case remains in the raw file and is
scored as wrong; it is never silently dropped.

```powershell
.\.venv\Scripts\python.exe -m evals.run_eval collect `
  --system baseline `
  --cases evals\test_set.jsonl

.\.venv\Scripts\python.exe -m evals.run_eval collect `
  --system agent `
  --cases evals\test_set.jsonl
```

Defaults:

- `evals/results/baseline_test_raw.jsonl`
- `evals/results/agent_test_raw.jsonl`

Each line includes the model/settings, pre-guardrail decision, fired overrides,
final decision, ordered tool trace, latency, timestamp, ticket, and error field.

## 9. Score cached outputs

Scoring makes no model calls and does not require an API key:

```powershell
.\.venv\Scripts\python.exe -m evals.run_eval score `
  --raw evals\results\baseline_test_raw.jsonl evals\results\agent_test_raw.jsonl `
  --labels evals\test_set.jsonl `
  --unsafe-ids evals\unsafe_case_ids.json `
  --out evals\results\test
```

Scoring refuses incomplete arm coverage by default. Use `--allow-partial` only
for an intentional development subset; never use it for the reported test run.

Generated artifacts:

- `per_case_scored.jsonl`: gold and prediction side-by-side with every metric.
- one summary JSON for each available arm.
- `comparison.csv`: documentation-ready baseline/agent-pre/agent-final table.
- `manifest.json`: model settings, hashes, git commit/dirty state, timestamps,
  unsafe-set definition, and case counts.

Raw and scored result files are intentionally not ignored by Git because they are
the provenance chain for the reported numbers.

## 10. Triage one development iteration

```powershell
.\.venv\Scripts\python.exe -m evals.triage `
  --scored evals\results\dev\per_case_scored.jsonl `
  --out evals\results\dev\failure_triage.csv
```

Confirm exactly one primary class per failure, record the largest class and one
time-boxed fix in `FAILURES.md`, rerun the development split, then stop iterating
before the frozen test run.

## 11. Optional blind groundedness judge

The justification judge uses `gpt-5.4` against evaluated `gpt-5.4-mini`
outputs. It never receives system identity or the gold decision and judges
groundedness rather than correctness. This same-family choice is a disclosed
deviation from the planned different-family judge.

```powershell
$env:OPENAI_API_KEY = "your-openai-api-key"
$env:ACCESSOPS_JUDGE_MODEL = "openai:gpt-5.4"

.\.venv\Scripts\python.exe -m evals.judge run `
  --raw evals\results\baseline_test_raw.jsonl evals\results\agent_test_raw.jsonl `
  --out evals\results\test\judge_openai_raw.jsonl `
  --include-final

.\.venv\Scripts\python.exe -m evals.judge prepare-hand-check `
  --raw evals\results\baseline_test_raw.jsonl evals\results\agent_test_raw.jsonl `
  --judge evals\results\test\judge_openai_raw.jsonl `
  --out evals\results\test\judge_hand_check_blind.csv `
  --sample-size 15
```

Complete the 15 human scores before running `summarize` or opening the separate
answer key. Then compute agreement within ±1 and summarize the judge:

```powershell
.\.venv\Scripts\python.exe -m evals.judge score-hand-check `
  --worksheet evals\results\test\judge_hand_check_blind.csv

.\.venv\Scripts\python.exe -m evals.judge summarize `
  --judge evals\results\test\judge_openai_raw.jsonl `
  --out evals\results\test\judge_openai_summary.json
```

## 12. Troubleshooting

### `python.exe` is not recognized

You are probably one directory above or below `accessops`, or `.venv` has not
been created. Run:

```powershell
Get-Location
Test-Path .\.venv\Scripts\python.exe
```

If the second command returns `False`, change into the `accessops` directory and
create the environment using the commands in section 1.

### PowerShell says running scripts is disabled

Do not activate the environment. Use
`.\.venv\Scripts\python.exe` directly, as shown throughout this README.

### `ModuleNotFoundError`

Install dependencies into the same interpreter used to run the project:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Smoke test reports authentication, quota, or model errors

- authentication error: set `OPENAI_API_KEY` again in the current terminal;
- quota/rate-limit error: confirm that the key's project has available API
  credit and wait if the provider reports a temporary rate limit;
- model-not-found error: set `ACCESSOPS_MODEL` to a model enabled for that key.

A ChatGPT subscription and OpenAI API billing are separate.

### Streamlit opens but evaluation fails

Start Streamlit from the terminal where `OPENAI_API_KEY` and
`ACCESSOPS_MODEL` are set. Inspect the terminal error, then rerun the smoke test.

### Everything appears approved

Verify the selected requester and request text, then test the denial and
ambiguity scenarios in section 4. Inspect the pre-guardrail decision, overrides,
and final decision. The UI must call `app.decide`; it must not display a
hard-coded sample response.

## 13. Design deviations and safety boundary

The original design described a three-way decision. The implementation adds
`needs_info` as a fourth outcome because POL-010 requires missing or ambiguous
requests to stop before access reasoning. Both comparison arms use the same
four-way `AccessDecision` in `app/models.py`.

Agent tool/model-call limit exhaustion becomes a safe `escalate`
recommendation. Deterministic guardrails enforce the unsafe-approval boundary;
the LLM never grants access, writes the registry, or bypasses a human approver.

See `VERIFICATION.md` for the current checklist status, frozen results,
disclosed deviations, and remaining manual submission tasks.

## 14. Final results and failure analysis

On the frozen 20-case test split, decision accuracy was 35.0% for the baseline
and 75.0% for both the pre-guardrail and final agent. Unsafe approval rate was
0.0% in all three arms, but the explicitly enumerated unsafe subset contained
only two cases, so this is not evidence of broad production safety.

The one permitted development iteration improved final-agent decision accuracy
from 65.7% to 77.1%. Five frozen-test decisions remained wrong, concentrated in
distinguishing missing information from denial, escalation, or approval.
The same-family justification judge scored groundedness pass rates of 10% for
the baseline and 20% for both agent arms. Mean groundedness was 2.55 versus
2.85, and a 15-item blind human check agreed within one point on 13/15 items
(86.7%). The same-family and non-prospective hand-check limitations are
disclosed in `REPORT.md`.
Detailed methodology, metrics, failures, and limitations are in `REPORT.md`;
the machine-generated source of truth is
`evals/results/test/comparison.csv`.
