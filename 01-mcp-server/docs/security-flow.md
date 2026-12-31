# Security flow: who is asking, and what they may see

*Dec 30, 2026*

The role is never read from the question or chosen by the model. It comes from a signed token that the server checks on every call. The checks here are real, but the login is simulated; a bank puts Okta or Entra ID in front.

| Step | This build | A bank with Okta or Entra ID |
|---|---|---|
| 1. Sign in | Pick a name from a staff list, no password | Single sign-on with MFA; role from groups kept up to date from HR data |
| 2. Token | The agent starts the server with the user and role in its environment | Okta or Entra ID issues a token signed with its private key, made for this server |
| 3. Reaching the server | The server mints its own 15-minute test token, signed with a shared secret | The agent sends the token with every HTTPS request, on behalf of the person |
| 4. Check the token | Signature, issuer, audience, expiry, using the shared secret (`auth.py`) | The same checks, using the provider's public key |
| 5. Check permission | Role to scopes; unknown is denied (`permissions.py`) | Same code |
| 6. Limit and log | 90-day window, masking, document filter; no audit, no answer | Same code |

**The weak link is steps 1 to 3.** Whoever starts the agent chooses the role. The server only allows this with `QUILLMARK_DEV_MODE=1`.

## What stops each attack

| Someone tries to… | What stops them | This build | Bank |
|---|---|---|---|
| Type "I'm a compliance analyst" | The role is never read from the question | ✅ | ✅ |
| Change the role inside a token | The signature no longer matches | ✅ | ✅ |
| Send a token that claims to need no signature | The server fixes the signing method itself | ✅ | ✅ |
| Use a token meant for another system | The audience check | ✅ | ✅ |
| Reuse a stolen token | It expires quickly, but works until then | Limited | Limited |
| Sign in as someone else | A real login with MFA | ❌ | ✅ |
| Forge tokens after breaking into the server | The server holds only a public key | ❌ | ✅ |

## Sources
- [MCP authorization specification, 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization): OAuth 2.1 for servers reached over HTTP; a server started locally takes credentials from its environment.
- [Microsoft Entra ID: tokens and claims](https://learn.microsoft.com/en-au/entra/identity-platform/security-tokens) and [on-behalf-of flow](https://learn.microsoft.com/entra/identity-platform/v2-oauth2-on-behalf-of-flow).
