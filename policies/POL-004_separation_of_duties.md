# POL-004 · Separation of Duties Policy

## §4.1 Self-approval prohibited
No individual may approve their own access request. If the requester is the designated approver,
the request MUST be routed to an alternate approver (the resource owner team's manager or a
platform administrator).

## §4.2 Deploy + audit conflict
A user holding deployment permissions (PS-DEPLOY, PS-ADMIN) on a service MUST NOT simultaneously
hold audit log read access (PS-AUDIT-READ). Requests creating this combination MUST be denied or
escalated to the security team.

## §4.3 Finance conflict
Users in the finance team MUST NOT hold write access (PS-DB-WRITE) to the billing database.
Read-only access is permitted with standard approval.

## §4.4 Offboarding
Users with status "offboarding" MUST NOT receive any new access grants. Existing grants expire on
their last day at the latest.
