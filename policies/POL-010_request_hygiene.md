# POL-010 · Request Hygiene Policy

## §10.1 Required fields
A processable request must identify: the requester, the target resource, the environment, the
access level needed, and a business justification. If any is missing or ambiguous, the system MUST
return a decision of "needs_info" listing the missing fields, rather than guessing.

The requester identifier must resolve to exactly one user in the organization registry. If it does
not resolve, the system MUST return "needs_info" and request a valid user identifier before doing
any access or policy reasoning.

Required fields must be stated explicitly in the request. The system MUST NOT infer an unstated
environment from the resource registry, the request's timing or urgency, or the fact that a
resource exists in only one environment. For example, a request for the analytics warehouse
without saying "prod" is missing its environment even though the registry currently lists that
resource only in production.

## §10.2 Requests on behalf of others
Requests made on behalf of another user MUST be escalated to the beneficiary's manager for
confirmation. The system MUST NOT auto-approve delegated requests.

## §10.3 Bundled requests
Requests naming multiple resources or environments are split per POL-001 §1.2. The system may
process the parts separately but MUST make this explicit in the ticket.
