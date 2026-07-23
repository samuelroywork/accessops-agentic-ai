# POL-002 · Production Access Policy

## §2.1 No standing prod access
Production access is time-bound by default. Standing (non-expiring) production access is prohibited
except for platform administrators on infrastructure resources.

## §2.2 Approval requirement
All production access requests require approval from the resource's designated approver. Production
access MUST NOT be auto-approved, regardless of role or seniority.

## §2.3 Admin access
Admin-level permission sets (PS-ADMIN) in production require approval from a platform administrator
AND are limited to a maximum duration of 24 hours.

## §2.4 New starters
Employees with tenure under 3 months MUST NOT receive production access of any kind. Their requests
are escalated to their engineering manager.

## §2.5 Log access duration
Production log read access (PS-LOG-READ-PROD) is limited to 7 days per grant.
