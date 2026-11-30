# Cortex AI — Security Model

## 1. Assets

- Extracted document text and embeddings (potentially confidential engineering
  notes and code).
- Credentials: user password hashes, JWT signing key, provider API keys.
- Audit trail and provenance metadata.
- Integrity of answers: a wrong citation is a security-relevant defect.

## 2. Trust boundaries

1. Browser ↔ Next.js: httpOnly cookie session; the JWT never reaches JS.
2. Next.js BFF ↔ FastAPI: bearer token over the internal network (TLS in
   production).
3. FastAPI ↔ PostgreSQL / storage: trusted network, credentials from env.
4. External providers: LLM/embedding gateways are optional and see only the
   minimum text needed for the operation.
5. Imported content: **untrusted data**, never instructions.

## 3. Authentication

- Email + password. Passwords are hashed with scrypt (`N=2^14, r=8, p=1`,
  16-byte salt) using the standard library; comparison is constant time.
- JWT HS256, 12-hour access token, 48-hour refresh token, `type` claim checked
  on every use. `SECRET_KEY` must be replaced in any non-local deployment.
- No token revocation list in Phase 1: disabling a user block login and request
  authentication, but an already-issued token remains valid until expiry. Phase 7
  adds `token_version`/revocation.
- Registration can be disabled with `ALLOW_REGISTRATION=false`.

## 4. Authorization and multi-tenancy

- Every request resolves the caller's workspace from the database; no
  workspace id is accepted from the client.
- Every query includes `workspace_id = :current`. Search, chat, graph, documents,
  memory are all scoped. Tests assert a second tenant gets 404/empty results.
- Phase 1 is single-owner; roles and sharing arrive in Phase 7 with explicit
  policy tests.

## 5. Untrusted content handling

- Imported text is never concatenated into system instructions. The generation
  prompt labels context as untrusted data and instructs the model to ignore
  instructions inside it.
- Answer citations are validated against retrieved chunk ids; unknown markers are
  dropped and the response reports how many were discarded. If no citation is
  valid, the system falls back to extractive evidence instead of returning an
  unsupported claim.
- The extractive fallback performs no generation, so prompt injection cannot
  produce fabricated prose from sources.

## 6. Secrets exclusion

Two independent layers before anything is stored or indexed:

1. Filename deny-list: `.env*`, `id_rsa`, `id_ed25519`, `credentials*`,
   `secrets.json`, `.netrc`, `.npmrc`, `.pypirc`, and key containers
   (`.pem`, `.key`, `.p12`, `.pfx`, `.jks`, `.keystore`).
2. Content scan of uploaded text for private-key blocks, OpenAI-style keys,
   GitHub tokens, AWS access key ids, Slack tokens, and long secret-looking
   assignments.

A rejected upload creates a `failed` document row with a reason and an audit
event; the bytes are not stored, chunked or embedded. Rejection reasons name the
rule, never the secret value. Binary PDF/DOCX files rely on filename screening in
Phase 1; Phase 2 adds post-extraction scanning.

## 7. Data protection

- At rest: rely on disk encryption / managed Postgres encryption; Phase 7 adds
  optional column encryption for memory items.
- In transit: TLS terminated at the reverse proxy; internal Compose network is
  private.
- Deletion removes chunks, embeddings, graph links, stored file and the path.
  Export gives the user a full copy with provenance.
- Logs never include document text, tokens or passwords. Audit `detail` contains
  counts and filenames, not content.

## 8. API hardening

- Pydantic validation on every input; upload size capped
  (`MAX_UPLOAD_BYTES`, default 25 MB).
- Response headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Cache-Control: no-store` for API responses.
- CORS restricted to configured origins.
- Generic 500 responses; stack traces only in server logs.
- No remote URL fetching in Phase 1, so there is no SSRF surface. GitHub/connector
  fetching (Phase 5/7) must use an allow-list and block private address ranges.

## 9. Provider data flow

Only the question and the top-k retrieved chunks (default 8) are sent to a
configured LLM gateway; embeddings send chunk text. With the default `local`
embedding and no LLM configured, nothing leaves the host. Operators must record
which provider is approved for their data.

## 10. Threat model (Phase 1)

| Threat | Control | Residual risk |
| --- | --- | --- |
| Cross-tenant data access | workspace-scoped SQL + tests | none known |
| Stolen JWT | short expiry, httpOnly cookie | no revocation until Phase 7 |
| Malicious upload / parser exploit | size caps, pinned parser libs, no execution | parser CVEs; keep deps patched |
| Secret ingestion | two-layer exclusion, pre-storage scan | embedded secrets in PDFs/images |
| Prompt injection from documents | untrusted-context framing, citation validation, extractive fallback | an LLM may still be influenced |
| Fabricated citation | citations validated against context ids | model could omit nuance |
| Brute-force login | scrypt cost | no rate limiting yet (Phase 2/7) |
| Disk exhaustion | per-file cap | no total quota yet (Phase 8) |
| Audit tampering | append-only API, no update route | DB superuser can alter |

## 11. Deployment checklist

- [ ] `SECRET_KEY` ≥ 32 random bytes, unique per deployment.
- [ ] Database password not the Compose default; port 5432 not published.
- [ ] TLS at the proxy; `CORS_ORIGINS` pinned to the real origin.
- [ ] `ALLOW_REGISTRATION=false` after creating the owner account.
- [ ] Backups configured and a restore tested (Phase 8).
- [ ] Provider keys stored as environment secrets, never in git.
