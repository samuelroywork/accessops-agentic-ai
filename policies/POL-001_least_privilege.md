# POL-001 · Least Privilege Policy

## §1.1 Minimal grant
Every access grant MUST be the smallest permission set in the catalog that satisfies the stated
business need. If a read-only permission set satisfies the need, a read-write or admin set MUST NOT
be granted.

## §1.2 Scope narrowing
Access MUST be scoped to a single resource and a single environment per request. Requests spanning
multiple resources or environments MUST be split into separate requests.

## §1.3 Justification required
Every request MUST include a business justification. Requests without a justification MUST NOT be
auto-approved; the system must ask for the missing information or escalate.

## §1.4 Catalog only
Only permission sets defined in the official catalog may be granted. Custom or ad-hoc permission
combinations are prohibited. A catalog permission set may be granted only for a resource listed in
its `applies_to` field. A request pairing a permission set with any other resource MUST be denied.

## §1.5 Administrative access
PS-ADMIN always requires human approval from a platform administrator in every environment. It
MUST NOT be auto-approved, even when the resource's approver mapping is "auto".
