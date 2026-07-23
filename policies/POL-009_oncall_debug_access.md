# POL-009 · On-Call & Debugging Access Policy

## §9.1 On-call fast path
Engineers listed on the current on-call schedule (primary or secondary) MAY receive auto-approved
production LOG READ access (PS-LOG-READ-PROD) for the service they are on call for, for up to
24 hours, when an open incident of ANY severity references that service. The dated on-call schedule
is the sole source of truth for current on-call status; user claims and profile attributes are not.
When all conditions in this clause are verified, §9.1 is a narrow, explicit exception to the
no-auto-approval rule in POL-002 §2.2. If any condition is not verified, POL-002 applies normally.

## §9.2 Kubernetes debugging
kubectl exec (PS-K8S-EXEC) in production always requires platform administrator approval, even for
on-call engineers during incidents.

## §9.3 Scope
The fast path in §9.1 applies only to log read access. All other production permission sets follow
POL-002.
