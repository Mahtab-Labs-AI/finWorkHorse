# ADR-0007: Sign-in and identity provider

- Status: accepted
- Date: 2026-11-28

## Context

`docs/architecture.md` listed "Managed OIDC (Auth0, Cognito or Clerk)" without choosing one. Three parts of the system depend on the choice:

- the API, which validates the sign-in;
- row-level security, which takes `app.user_id` from the signed-in identity (ADR-0009);
- the remote MCP server (FR-25), which must point AI clients at an OAuth authorization server under the MCP authorization spec.

Story #31 and gate M0 ("a user can sign in to an empty app") are blocked until this is decided. The maintainer decided on 2026-11-28 that self-service users sign in with an account they already manage, starting with Google, and that company deployments use Auth0. Self-service sign-in must not be limited to Google.

## Decision

1. **One provider-agnostic OIDC layer, configured per deployment.** A deployment is either *self-service* (personal use and invited individuals) or *company*. A self-service deployment offers one or more user-managed sign-in providers, listed in `AUTH_PROVIDERS`. Google is the default and the first one built; any other provider that supports standard OIDC discovery and the Authorization Code flow with PKCE can be added by config, with its own issuer, client ID and client secret (for example Microsoft personal accounts or Apple, each to be checked before it is enabled). A company deployment uses one Auth0 tenant. The API uses OIDC discovery and each issuer's JWKS. No provider SDK is imported outside `api/auth/`.
2. **Backend-for-frontend sessions.** The API runs the Authorization Code flow with PKCE and validates the ID token once, at the callback. It then issues its own session in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie. The browser never holds a provider token. Sessions are stored server-side in Redis, so sign-out and revocation take effect at once. The session ID rotates at sign-in, and state-changing requests carry a CSRF token.
3. **Invite-only sign-in.** A user-managed provider admits anyone with an account there, so a self-service deployment sets an allowlist of email addresses in config, checked only when the provider marks the email verified. A Google Workspace domain can also be allowed through the `hd` claim. Auth0 deployments restrict access by connection or Auth0 Organization. Public sign-up is out of the MVP and tracked as a Later backlog item.
4. **Identity key.** Users are keyed by the token's `(iss, sub)`, never by email. Google says to use `sub` as the unique identifier and not `email` ([Google OIDC](https://developers.google.com/identity/openid-connect/openid-connect)). See "Mapping the token to `user_id`".
5. **MCP uses tokens issued for our MCP server, never a provider token.** Self-service deployments run a small OAuth 2.1 authorization server of our own that uses the configured providers only to sign the person in. Auth0 deployments use Auth0 as the authorization server. This is built in E10, not S1. See "MCP authorization".
6. **MFA.** Auth0 deployments require MFA by policy. Self-service deployments rely on the user's own provider (for Google, 2-Step Verification), which the app records and can enforce where the provider reports it. See "MFA".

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

The table and function ship in #37, one schema PR at a time: the table in migration 0002 (#37 part 1b) and the function in #37 part 2b, with the access design in ADR-0012.

### MCP authorization

Google, and user-managed providers in general, cannot be the authorization server for our MCP server. The Google case:

- MCP servers "MUST validate that access tokens were issued specifically for them as the intended audience" (RFC 8707). Clients send the `resource` parameter in every authorization and token request ([MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)).
- Google describes its access token only as "a token that can be sent to a Google API". The ID token is issued for our client ([Google OIDC](https://developers.google.com/identity/openid-connect/openid-connect)). Neither names our MCP server as its audience.
- Token passthrough is forbidden: the MCP server "MUST NOT pass through the token it received".
- Clients register with an authorization server in this order: pre-registration, then Client ID Metadata Documents (CIMD), then Dynamic Client Registration (DCR). The current client-registration page marks DCR as deprecated in favour of CIMD ([MCP client registration](https://modelcontextprotocol.io/specification/latest/basic/authorization/client-registration)). We found no Google documentation that offers CIMD or DCR to third parties for their own servers. Google's MCP OAuth guide covers Gemini acting as a client of a partner's server ([Google connected apps](https://developers.google.com/connected-apps/mcp/oauth)).

| | Self-service deployment | Auth0 deployment |
| --- | --- | --- |
| Authorization server | Our OAuth 2.1 server in `api/auth/`, built on a maintained library such as Authlib; the configured providers only sign the person in | Auth0 tenant ([Auth0 for MCP](https://auth0.com/ai/docs/mcp/intro/overview)) |
| Token audience | Our MCP URL; short-lived, signed with our own rotating key | Our MCP URL, through the Resource Parameter Compatibility Profile. Auth0 prefers `audience` when both `audience` and `resource` are sent, so our config must not send `audience` ([Auth0](https://auth0.com/ai/docs/mcp/guides/resource-param-compatibility-profile)) |
| Client registration | CIMD and pre-registration. DCR only if a client needs it; Google says the Gemini app currently requires a `registration_endpoint` | CIMD, which Auth0 recommends for production. DCR is off by default per tenant ([Auth0 DCR](https://auth0.com/ai/docs/mcp/guides/registering-your-mcp-client-application/dynamic-client-registration)) |
| Grants and revocation | `mcp_grants` | Auth0 grants, mirrored to `mcp_grants` |

Both deployments publish `/.well-known/oauth-protected-resource`, which names the configured authorization server. The stdio MCP build needs no OAuth and covers personal use until E10 ships.

### MFA

| | Self-service deployment | Auth0 deployment |
| --- | --- | --- |
| Who turns MFA on | Each user, in their own provider account; for Google, in their Google account ([Google 2-Step Verification](https://support.google.com/accounts/answer/185839)), or a Workspace admin | The deployment admin, with the policy "Always: MFA is required for all logins" ([Auth0 enable MFA](https://auth0.com/docs/secure/multi-factor-authentication/enable-mfa)) |
| What the app sees | Whatever the provider sends. Google's optional `amr` claim can contain `mfa`; it is returned only when requested and enabled. Other providers are checked one by one | `amr` from Auth0 |
| Factors | Chosen by the provider. On Google, A passkey sign-in skips the second step, but a passkey resists phishing on its own | Push, SMS, voice, one-time passwords, WebAuthn, email, Duo and recovery codes. Some factors depend on the plan ([Auth0 MFA](https://auth0.com/docs/secure/multi-factor-authentication)) |

- The session stores `amr` and `auth_time`. When the provider does not report MFA, the app shows a banner linking to that provider's security settings.
- `AUTH_REQUIRE_MFA` blocks sign-in when `amr` lacks `mfa`. #34 tests, time-boxed to half a day, whether Google returns `amr` for our client. A provider counts as MFA-capable only after the same check. With this flag on, the app refuses to start if any enabled provider is not MFA-capable, instead of silently not enforcing it.
- An app-level passkey (WebAuthn) step-up for self-service deployments goes to the backlog. If Google does not return `amr`, it moves to Should for v1.

## Options considered

| Option | For | Against |
| --- | --- | --- |
| User-managed providers (Google first) + Auth0 behind one OIDC layer (chosen) | No vendor bill for personal use; companies get MFA policy, SSO and Organizations | We build an MCP authorization server for self-service deployments; MFA cannot be forced on user-managed providers |
| Auth0 for every deployment | One provider, which is also the MCP authorization server everywhere | Every self-hosted install needs an Auth0 tenant. The free plan covers up to 25,000 monthly active users, and its feature list does not name MFA; Essentials starts at $35/month for up to 500 monthly active users ([Auth0 pricing](https://auth0.com/pricing), read 2026-11-28; the billing period is not stated) |
| Cognito or Clerk | Listed in the architecture draft | Not reviewed further after the maintainer chose Google and Auth0 |
| Self-hosted Keycloak | No vendor; can act as the MCP authorization server | We would run and patch an identity server. Kept as a Later option |

## Consequences

- No passwords are stored. A personal deployment needs only an OAuth client registered with each provider it offers, for example a Google Cloud OAuth client.
- S1 builds Google sign-in only. More self-service providers are added later, one config entry and one claims test each. Auth0 is covered in S1 by mock-issuer tests and wired up for real when a company deployment needs it.
- Every auth test runs against a mock issuer twice, once with Google-shaped claims and once with Auth0-shaped claims, including a key rotation.
- E10 grows by an OAuth 2.1 authorization server for self-service deployments. This does not affect M0 but is a schedule risk for FR-25, and the work gets its own security review (auth is a CODEOWNERS path).
- Issue changes:
  - #31: social login leaves Out of scope; the MFA criterion becomes "required on Auth0 deployments; recorded, and enforceable when reported, on self-service deployments".
  - #37: adds `user_identities` and `auth_resolve_user`.
  - #34: adds the `amr` spike and the JWKS rotation test.
  - #38: its test-only user dependency is replaced by the real session.
- New backlog items: a second self-service provider after Google (Should for v1), public self-service sign-up (Later), passkey step-up (Should for v1 since the check on 2026-12-26, see the notes below), account linking across issuers (Later; more likely needed once several providers are offered, because the same person signing in through two providers gets two users), self-hosted Keycloak (Later).

## Notes from building it (2026-12-26, #34)

The maintainer decided the first two.

- **A session ends after 1 hour without a request, and always after 12 hours.** Both are constants in `api/auth/session.py`.
- **The email allowlist applies to every provider, Auth0 too.** The app refuses to start with a provider and an empty allowlist. A switch for deployments that restrict access by connection or Organization can come with the first one.
- **Changed settings end every session.** Each session stores a keyed fingerprint of the providers, the allowlist, `AUTH_REQUIRE_MFA` and the client secrets. So someone removed from the allowlist is signed out when the API restarts. Such a session stays in Redis until it expires, and signing out deletes it (#251).
- **Google always shows its account choice** (`prompt=select_account`, #251). Other providers get it once their documentation confirms that they support it.
- **The `hd` rule for a Google Workspace domain isn't built yet.** Only whole addresses can be allowed.

**Google's `amr`, checked on 2026-12-26 (#34).** Google sends no `amr` to an app whose publishing status is "Testing". What it sends to a published and verified app is still unknown.

- **What was tried.** A sign-in with the real Google, with scope `openid email` and `claims={"id_token":{"amr":{"essential":true},"auth_time":{"essential":true}}}`. The ID token had neither `amr` nor `auth_time`. Whether the person used a second step or a passkey wasn't recorded.
- **Why.** Google requires the app to be published and verified, with the security bundle features turned on, and says `amr` may be missing even then ([security bundle](https://developers.google.com/identity/siwg/security-bundle)). For our app in Testing, both settings were listed but greyed out.
- **What follows, as decided under "MFA".**
  - Google stays not MFA-capable (`AUTH_GOOGLE_MFA_CAPABLE=false`), so the app refuses to start with `AUTH_REQUIRE_MFA=true` and Google enabled.
  - The app shows the "turn on 2-Step Verification" banner (built on 2026-12-27, #35). While Google reports nothing, everyone who signs in with Google sees it, also people who already use a second step. So it says only that Google didn't tell us, and can be hidden for 30 days in that browser.
  - The passkey step-up moves from Later to Should for v1.
- **Repeat the check** if the app is ever published and verified, with a second step and with a passkey.
