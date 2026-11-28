# ADR-0007: Sign-in and identity provider

- Status: accepted
- Date: 2026-11-28

## Context

`docs/architecture.md` listed "Managed OIDC (Auth0, Cognito or Clerk)" without choosing one. Three parts of the system depend on the choice:

- the API, which validates the sign-in;
- row-level security, which takes `app.user_id` from the signed-in identity (ADR-0009);
- the remote MCP server (FR-25), which must point AI clients at an OAuth authorization server under the MCP authorization spec.

Story #31 and gate M0 ("a user can sign in to an empty app") are blocked until this is decided. The maintainer decided on 2026-11-28 that self-service users sign in with Google and company deployments use Auth0.

## Decision

1. **One provider-agnostic OIDC layer, configured per deployment.** `AUTH_PROVIDER` is `google` (default, for personal and self-service deployments) or `auth0` (company deployments). Issuer, client ID and client secret come from deployment config. The API uses OIDC discovery and the issuer's JWKS. No provider SDK is imported outside `api/auth/`.
2. **Backend-for-frontend sessions.** The API runs the Authorization Code flow with PKCE and validates the ID token once, at the callback. It then issues its own session in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie. The browser never holds a provider token. Sessions are stored server-side in Redis, so sign-out and revocation take effect at once. The session ID rotates at sign-in, and state-changing requests carry a CSRF token.
3. **Invite-only sign-in.** Google sign-in admits any Google account, so a Google deployment sets an allowlist in config: email addresses, or a Workspace domain checked against the `hd` claim. Auth0 deployments restrict access by connection or Auth0 Organization. Public sign-up is out of the MVP and tracked as a Later backlog item.
4. **Identity key.** Users are keyed by the token's `(iss, sub)`, never by email. Google says to use `sub` as the unique identifier and not `email` ([Google OIDC](https://developers.google.com/identity/openid-connect/openid-connect)). See "Mapping the token to `user_id`".
5. **MCP uses tokens issued for our MCP server, never a provider token.** Google deployments run a small OAuth 2.1 authorization server of our own that uses Google only to sign the person in. Auth0 deployments use Auth0 as the authorization server. This is built in E10, not S1. See "MCP authorization".
6. **MFA.** Auth0 deployments require MFA by policy. Google deployments rely on Google 2-Step Verification, which the app records and can enforce if Google reports it. See "MFA".

### Mapping the token to `user_id`

`users.id` (UUIDv7, ADR-0009) is the only user key in the database. A new tenant table maps provider identities to it:

| Column | Type | Note |
| --- | --- | --- |
| `id` | `uuid` | Primary key |
| `user_id` | `uuid NOT NULL` | References `users.id`; forced row-level security on `user_id` |
| `issuer` | `text NOT NULL` | `iss` claim, e.g. `https://accounts.google.com` or the Auth0 tenant URL |
| `subject` | `text NOT NULL` | `sub` claim |
| `email`, `email_verified` | `text`, `boolean` | Refreshed at each sign-in; used for display and the allowlist only |
| `created_at`, `last_login_at` | `timestamptz` | |

`UNIQUE (issuer, subject)`. Linking several identities to one user is out of scope for the MVP.

Sign-in steps:

1. Validate the ID token: signature against the issuer's JWKS (cached, refreshed on an unknown `kid`), `iss`, `aud` equal to our client ID, `exp` with a small clock-skew allowance, `nonce`, and `email_verified` true.
2. Check the deployment allowlist.
3. Resolve the user with `auth_resolve_user(issuer, subject, email)`, a `SECURITY DEFINER` function owned by `fwh_owner`. It is the only cross-tenant lookup, because the user is not known yet. It pins `search_path`, returns only a `uuid`, and creates the `users` and `user_identities` rows on first sign-in.
4. Store only `user_id` in the session. Each request and job transaction runs `SET LOCAL app.user_id` (ADR-0009). `fwh_app` keeps no `BYPASSRLS`.

The table and function ship in the #37 initial migration, so only one schema PR is open at a time.

### MCP authorization

Google cannot be the authorization server for our MCP server:

- MCP servers "MUST validate that access tokens were issued specifically for them as the intended audience" (RFC 8707). Clients send the `resource` parameter in every authorization and token request ([MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)).
- Google describes its access token only as "a token that can be sent to a Google API". The ID token is issued for our client ([Google OIDC](https://developers.google.com/identity/openid-connect/openid-connect)). Neither names our MCP server as its audience.
- Token passthrough is forbidden: the MCP server "MUST NOT pass through the token it received".
- Clients register with an authorization server in this order: pre-registration, then Client ID Metadata Documents (CIMD), then Dynamic Client Registration (DCR). The current client-registration page marks DCR as deprecated in favour of CIMD ([MCP client registration](https://modelcontextprotocol.io/specification/latest/basic/authorization/client-registration)). We found no Google documentation that offers CIMD or DCR to third parties for their own servers. Google's MCP OAuth guide covers Gemini acting as a client of a partner's server ([Google connected apps](https://developers.google.com/connected-apps/mcp/oauth)).

| | Google deployment | Auth0 deployment |
| --- | --- | --- |
| Authorization server | Our OAuth 2.1 server in `api/auth/`, built on a maintained library such as Authlib; Google only signs the person in | Auth0 tenant ([Auth0 for MCP](https://auth0.com/ai/docs/mcp/intro/overview)) |
| Token audience | Our MCP URL; short-lived, signed with our own rotating key | Our MCP URL, through the Resource Parameter Compatibility Profile. Auth0 prefers `audience` when both `audience` and `resource` are sent, so our config must not send `audience` ([Auth0](https://auth0.com/ai/docs/mcp/guides/resource-param-compatibility-profile)) |
| Client registration | CIMD and pre-registration. DCR only if a client needs it; Google says the Gemini app currently requires a `registration_endpoint` | CIMD, which Auth0 recommends for production. DCR is off by default per tenant ([Auth0 DCR](https://auth0.com/ai/docs/mcp/guides/registering-your-mcp-client-application/dynamic-client-registration)) |
| Grants and revocation | `mcp_grants` | Auth0 grants, mirrored to `mcp_grants` |

Both deployments publish `/.well-known/oauth-protected-resource`, which names the configured authorization server. The stdio MCP build needs no OAuth and covers personal use until E10 ships.

### MFA

| | Google deployment | Auth0 deployment |
| --- | --- | --- |
| Who turns MFA on | Each user, in their Google account ([Google 2-Step Verification](https://support.google.com/accounts/answer/185839)), or a Workspace admin | The deployment admin, with the policy "Always: MFA is required for all logins" ([Auth0 enable MFA](https://auth0.com/docs/secure/multi-factor-authentication/enable-mfa)) |
| What the app sees | The optional `amr` claim, which can contain `mfa`; it is returned only when requested and enabled | `amr` from Auth0 |
| Factors | Chosen by Google. A passkey sign-in skips the second step, but a passkey resists phishing on its own | Push, SMS, voice, one-time passwords, WebAuthn, email, Duo and recovery codes. Some factors depend on the plan ([Auth0 MFA](https://auth0.com/docs/secure/multi-factor-authentication)) |

- The session stores `amr` and `auth_time`. When Google does not report MFA, the app shows a banner linking to 2-Step Verification.
- `AUTH_REQUIRE_MFA` blocks sign-in when `amr` lacks `mfa`. #34 tests, time-boxed to half a day, whether Google returns `amr` for our client. If it does not, the app refuses to start with this flag on a Google deployment, instead of silently not enforcing it.
- An app-level passkey (WebAuthn) step-up for Google deployments goes to the backlog. If Google does not return `amr`, it moves to Should for v1.

## Options considered

| Option | For | Against |
| --- | --- | --- |
| Google + Auth0 behind one OIDC layer (chosen) | No vendor bill for personal use; companies get MFA policy, SSO and Organizations | We build an MCP authorization server for Google deployments; MFA cannot be forced on Google |
| Auth0 for every deployment | One provider, which is also the MCP authorization server everywhere | Every self-hosted install needs an Auth0 tenant. The free plan covers up to 25,000 monthly active users, and its feature list does not name MFA; Essentials starts at $35/month for up to 500 monthly active users ([Auth0 pricing](https://auth0.com/pricing), read 2026-11-28; the billing period is not stated) |
| Cognito or Clerk | Listed in the architecture draft | Not reviewed further after the maintainer chose Google and Auth0 |
| Self-hosted Keycloak | No vendor; can act as the MCP authorization server | We would run and patch an identity server. Kept as a Later option |

## Consequences

- No passwords are stored. A personal deployment needs only a Google Cloud OAuth client.
- S1 builds Google sign-in. Auth0 is covered in S1 by mock-issuer tests and wired up for real when a company deployment needs it.
- Every auth test runs against a mock issuer twice, once with Google-shaped claims and once with Auth0-shaped claims, including a key rotation.
- E10 grows by an OAuth 2.1 authorization server for Google deployments. This does not affect M0 but is a schedule risk for FR-25, and the work gets its own security review (auth is a CODEOWNERS path).
- Issue changes:
  - #31: social login leaves Out of scope; the MFA criterion becomes "required on Auth0 deployments; recorded, and enforceable when reported, on Google deployments".
  - #37: adds `user_identities` and `auth_resolve_user`.
  - #34: adds the `amr` spike and the JWKS rotation test.
  - #38: its test-only user dependency is replaced by the real session.
- New backlog items: public self-service sign-up (Later), passkey step-up (Later, or Should for v1 if Google sends no `amr`), account linking across issuers (Later), self-hosted Keycloak (Later).
