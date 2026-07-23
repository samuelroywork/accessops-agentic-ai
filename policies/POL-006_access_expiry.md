# POL-006 · Time-Bound Access & Expiry Policy

## §6.1 Default expiry
If a request does not state a duration, the system assigns the SHORTEST of: (a) the permission
set's max duration, (b) 7 days for prod, 30 days for staging, 90 days for dev.

## §6.2 Requested duration cap
A requested duration exceeding the permission set's max duration MUST be capped at the max, and
the requester informed.

## §6.3 Contractor cap
Contractor grants expire no later than the contractor's contract end date, and never exceed 7 days
for production resources (see POL-003 §3.1).

## §6.4 Debug-driven requests
Access requested "to debug an issue" defaults to 3 days unless a longer need is justified.
