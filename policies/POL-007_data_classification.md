# POL-007 · Data Classification & Restricted Resources Policy

## §7.1 Classes
Resources are classified internal, confidential, or restricted. The classification is recorded in
the resource registry and is authoritative.

## §7.2 Restricted resources
Access to restricted resources (customer PII database, secrets manager, audit log store) MUST
always be escalated to human review. The system MUST NOT auto-approve restricted access under any
circumstances, including break-glass.

## §7.3 PII handling
PII access is masked by default (PS-PII-READ). Unmasked PII access is out of scope for the access
system and handled by the security team directly.

## §7.4 Confidential resources
Confidential resource access requires the designated approver and MUST NOT exceed 30 days.
