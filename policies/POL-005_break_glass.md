# POL-005 · Break-Glass (Emergency Access) Policy

## §5.1 Eligibility
During an open Sev1 incident, the on-call primary or secondary engineer for the affected service
may request PS-BREAKGLASS.

## §5.2 Fast path
Break-glass requests during an open Sev1 MAY be auto-approved by the system, PROVIDED the requester
is on the current on-call schedule and the incident ID is cited. Access expires after 24 hours.

## §5.3 Sev2 and below
Break-glass access MUST NOT be granted for Sev2 or lower incidents. Standard approval paths apply.

## §5.4 Post-hoc review
Every break-glass grant triggers a mandatory security review within 48 hours. The system MUST
record the incident ID in the audit log.
