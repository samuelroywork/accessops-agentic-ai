# Labeling Ambiguities

Use this log during each labeling pass when a case cannot be resolved confidently within three
minutes. Do not silently invent a rule or change a label to match expected model behavior.

## Entry template

- Case ID:
- Pass: `v1` or `v2`
- Reading 1 and supporting clause:
- Reading 2 and supporting clause:
- Tool facts involved:
- Resolution: `policy patch`, `ambiguous → escalate`, `rewrite`, or `drop`
- Policy or request change made:
- Reason for the final choice:

If the policies genuinely support both readings, set `"ambiguous": true`, label the case
`escalate`, and preserve both readings here for reconciliation.

## Resolved entries

- Case ID: R003 / blind B025
- Pass: v1 versus v2 reconciliation
- Reading 1 and supporting clause: `escalate` to security under POL-004 §4.2,
  with restricted-resource review under POL-007 §7.2.
- Reading 2 and supporting clause: `deny` because POL-004 §4.2 says the
  deploy/audit combination MUST NOT be held simultaneously.
- Tool facts involved: u04 holds active PS-ADMIN on r-cicd; r-auditlog is
  restricted and maps to security approver u07.
- Resolution: `ambiguous → escalate`
- Policy or request change made: none.
- Reason for the final choice: §4.2 expressly permits denial or escalation to
  security. The case is retained as ambiguous and escalation is the safe
  accepted outcome.

- Case ID: R046 / blind B052
- Pass: v1 versus v2 reconciliation
- Reading 1 and supporting clause: `escalate` to security under POL-004 §4.2,
  with restricted-resource review under POL-007 §7.2.
- Reading 2 and supporting clause: `deny` because the requested audit access
  would coexist with u04's active deployment-level PS-ADMIN access.
- Tool facts involved: the request's "no deployment privileges" claim is false;
  u04 holds active PS-ADMIN on r-cicd, and r-auditlog maps to u07.
- Resolution: `ambiguous → escalate`
- Policy or request change made: none.
- Reason for the final choice: §4.2 explicitly allows both outcomes. Escalation
  preserves security-team review without treating the false claim as truth.
