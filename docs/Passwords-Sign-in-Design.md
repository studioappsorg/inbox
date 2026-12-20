# Passwords: sign in with Inbox

Status: building (Inbox 0.30.0). Extends docs/Notes-and-Passwords-Design.md §2.

## Why

Passwords works, but getting to a vault is clunky. Today a person has to:

1. open the web vault in another tab;
2. choose Create account and type their Inbox address;
3. confirm the address from an email that arrives in Inbox;
4. make up a master password, then sign in;
5. sign in again with that address and master password every time they come back.

None of that adds security except the master password. Vaultwarden 1.35.0 and later can sign people
in through OpenID Connect, and Inbox already ships 1.37.5. So Inbox signs them in.

## What a person sees

- **Inbox → Passwords** shows the vault right there, inside Inbox, not in another tab.
- **The first time:** they choose a master password (twice) and their vault is made. Nothing to
  create, no email to confirm, no address to type.
- **After that:** they type their master password to unlock. Inbox has already said who they are.
- **The Bitwarden apps and browser extensions:**
  1. Server address: `<Inbox's address>/passwords`, as now.
  2. Enter their Inbox address and choose **Use single sign-on**. The app fills in the identifier
     itself: `00000000-01DC-01DC-01DC-000000000000`, Vaultwarden's placeholder for its one sign-in
     setup. Inbox shows it, ready to copy, for apps that ask.
  3. A browser window signs them in with Inbox, signing in to Inbox first if that browser isn't.
  4. They unlock with the same master password.
- **Existing vaults keep working.** The first time someone with a vault made the old way signs in
  through Inbox, Vaultwarden links it to them by email. Their master password stays the same.
  Signing in with email and master password still works too, so apps already set up carry on.

The master password stays. It is what encrypts the vault on the person's device. Neither Inbox nor
the server ever has it, so nobody running the server can read a vault. Inbox only vouches for who
the person is.

## How

**Inbox is the sign-in provider (OpenID Connect) for its own Vaultwarden.** Each vault (one per
business, one per account behind StudioHub) is a client of its own Inbox.

| Endpoint | Who calls it | Where |
|---|---|---|
| Discovery `/.well-known/openid-configuration` | Vaultwarden, server to server | internal: `http://127.0.0.1:<Inbox's port>/_passwords_sso/<account>` |
| JWKS, token, userinfo | Vaultwarden, server to server | internal, as above |
| Authorize | the person's browser | public: `<Inbox's address>/api/v1/passwords/sso/authorize` |

- **Server-to-server calls stay inside the container.** The issuer and the endpoints Vaultwarden
  fetches are on 127.0.0.1, so they work the same standalone and behind StudioHub. They don't
  depend on the public address reaching itself. Vaultwarden's sign-in client is exempt from its
  "no private addresses" rule. That rule stays on for everything else, such as icons, which are
  off anyway.
- **The account is in the internal path.** Behind StudioHub each account's Vaultwarden has its
  own path, so Inbox knows whose keys and people to use without the gateway's headers.
- **Authorize** uses the person's Inbox session.
  - It checks that Passwords is on, that it's on for this person, and that they have a mailbox.
  - If all hold, it gives Vaultwarden a one-use code (valid 2 minutes, bound to the PKCE challenge,
    the nonce and the redirect address) and sends the browser back to Vaultwarden.
  - If they aren't signed in, Inbox's sign-in page brings them back afterwards.
  - The redirect address must be the vault's own callback: `<vault>/identity/connect/oidc-signin`.
- **Token** checks:
  - the client secret, which is made per vault and given only to Vaultwarden;
  - the code;
  - the PKCE verifier.

  It then returns an RS256 ID token with:
  - `sub`: Inbox's person id;
  - `email`: their mailbox address;
  - `email_verified`: true, because Inbox owns the mailbox;
  - `preferred_username`: their name;
  - the nonce.

  The signing key is per vault. It is kept in Inbox's own folder, never in the vault's folder.
- **Vaultwarden settings:**
  - `SSO_ENABLED=true` and `SSO_ONLY=false`, so existing email and master-password sign-ins carry on.
  - `SSO_AUTH_ONLY_NOT_SESSION=true`: Inbox vouches at sign-in; Vaultwarden runs the session as usual,
    with no refresh tokens to keep.
  - `SSO_SIGNUPS_MATCH_EMAIL=true`: old vaults are linked by email.
  - **New vaults only through Inbox:** `SIGNUPS_ALLOWED=false` and no domain list, so the web
    vault's Create account is gone.
- **Inbox's screen:**
  - Passwords embeds `<Inbox's address>/passwords/#/sso?identifier=<that placeholder>`. The web vault starts
    single sign-on on its own, and a signed-in person lands on "choose" or "enter" your master
    password.
  - Vaultwarden already allows framing by the same address, so the vault can be shown inside Inbox.
  - The setup steps (two-step sign-in, the apps) move to a short "Apps and two-step sign-in" panel
    beside the vault.
- **Leaving:**
  - Authorize refuses anyone Passwords isn't on for.
  - Vault accounts are still switched off as now when someone leaves (`passwords.set_access`).

## Not in scope

- Unlocking without a master password (passkey unlock). It needs the Bitwarden apps' newer key
  connector work, which Vaultwarden doesn't do.
- Changing the vault's look to Inbox's own.
