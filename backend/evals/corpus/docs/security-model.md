# Security Model

## Authentication

Users authenticate with email and password. Passwords are hashed with scrypt
using parameters N=16384, r=8, p=1, with a random 16-byte salt per password.
The stored format is `scrypt$N$r$p$salt$hash`.

## Tokens

Access tokens are signed JWTs with HS256 and carry the user id, the token type,
the issue time, the expiry and the active workspace id. Access tokens expire
after **720 minutes (12 hours)**. Refresh tokens use the same signing key and
expire after four times the access lifetime, which is **48 hours**. A refresh
returns a new access token; the workspace claim is resolved from the user's
membership at refresh time.

## Workspace isolation

Every query is scoped to one workspace. A workspace has an owner and may have
invited members. The owner administers spaces and sources; members only see
what is granted to them. Documents from another workspace can never appear in
retrieval results because the permission filter is part of the SQL, not a
post-processing step.

## Spaces and sources

A space is a named slice of the corpus. Public spaces are readable by every
workspace member; a private space is readable only by the owner and by users
with an explicit space grant. A source has an access scope of `workspace` or
`restricted`. Restricted sources require an explicit source grant. Documents
belonging to a source that is not approved are excluded from retrieval.

## Audit log

Security-relevant actions are written to an audit table with actor, action,
target, detail and IP address. Logins, uploads, deletions, chat answers and
evaluation runs are all recorded.
