# POL-008 · Approver Matrix Policy

## §8.1 Source of truth
The approver mapping in the organization registry is authoritative. "auto" means the system may
approve without a human, subject to all other policies.

## §8.2 Dual approval
Approver values joined with "_and_" require BOTH named approvers. The ticket MUST list both.

## §8.3 Approver unavailability
If a designated approver is the requester (see POL-004 §4.1) or is offboarding, route to a platform
administrator who is not offboarding.

## §8.4 Team lead resolution
Where the approver is "team_lead", resolve to the engineering manager of the resource's owner team.
