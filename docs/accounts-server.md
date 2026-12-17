# Running the online accounts service

`simbici accounts` is the hosted service where riders keep a profile (in development). What
riders do with it (signing up, the rider profile, syncing settings, two-step login, connecting
simbici) is in the README, [Online accounts](../README.md#online-accounts-in-development).
This page is for whoever runs the service.

- [Starting it](#starting-it)
- [Running behind a proxy](#running-behind-a-proxy)
- [Settings](#settings)
- [How passwords are handled](#how-passwords-are-handled)
- [Authenticator keys](#authenticator-keys)
- [What apps and race servers can call](#what-apps-and-race-servers-can-call)
- [Admin pages](#admin-pages)
- [Owners and administrators](#owners-and-administrators)
- [Mail server](#mail-server)
- [Google and Microsoft](#google-and-microsoft)
- [Upgrading from openride](#upgrading-from-openride)

## Starting it

It runs on a server, like the relay, and uses the server extra:

```bash
.venv/bin/pip install ".[server]"
.venv/bin/simbici accounts          # http://127.0.0.1:8767, mail to a local test inbox
```

To try it on one computer, run a catch-all inbox such as [Mailpit](https://mailpit.axllent.org/)
next to it (`mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025`): every email the service
sends shows up at <http://127.0.0.1:8025> and nothing leaves the machine.

On a server, put it behind an HTTPS proxy (port 8767; step by step, with Caddy or nginx and
systemd, in [race-server.md](race-server.md#setting-up-https)) and start it with
`simbici accounts --behind-proxy`. It refuses to start that way without its public address.

```text
simbici accounts [--port 8767] [--behind-proxy]
                                  run the online accounts service (on a server; in development)
```

## Running behind a proxy

`--behind-proxy` means exactly one trusted proxy (Caddy, nginx)
sits in front, on the same machine or network, and is the only way in. The service then
takes each rider's address for its per-address limits from the **last**
`X-Forwarded-For` entry, the one that proxy adds; earlier entries come from the client and
are ignored. Bind the service to `127.0.0.1` so nobody can reach it around the proxy and
make up the header, and don't chain a second proxy or CDN in front (the last entry would be
that proxy's address). Without `--behind-proxy` the header is ignored and every rider has
the proxy's address, so they share one set of limits: when requests arrive from a proxy on
this machine (a loopback address with `X-Forwarded-For`) and the flag is off, the service
logs a warning once. Emailed links use `SIMBICI_ACCOUNTS_URL`; a sign-up has to be confirmed
in the same browser at that same address (on one computer, `localhost` and `127.0.0.1`
count as different addresses), and the pages say so when they are opened at another one.

## Settings

Settings come from the environment. Each `SIMBICI_X` below is also read as `OPENRIDE_X`, the
name from before the rename (`SIMBICI_X` wins when both are set):

| Variable | What |
| --- | --- |
| `SIMBICI_ACCOUNTS_OPERATOR` | name of the organization running the service, shown on both policy pages |
| `SIMBICI_ACCOUNTS_COUNTRY` | country of the operator, shown on both policy pages (none by default) |
| `SIMBICI_ACCOUNTS_PRIVACY_EMAIL` | public contact for privacy requests, separate from the outgoing mail sender |
| `SIMBICI_ACCOUNTS_URL` | the public address, e.g. `https://accounts.example.org`; it goes into the emailed links |
| `SIMBICI_SMTP_HOST`, `SIMBICI_SMTP_PORT` | your mail provider's SMTP server (default: `127.0.0.1:1025`). The mail settings can also be set at `/admin/mail` (see *Mail server* below); what is saved there wins |
| `SIMBICI_SMTP_USER`, `SIMBICI_SMTP_PASSWORD` | its login |
| `SIMBICI_SMTP_TLS` | `starttls`, `ssl` or `none` (default: chosen from the port; `none` only works for a local server) |
| `SIMBICI_MAIL_FROM` | the sender, e.g. `simbici <no-reply@example.org>` |
| `SIMBICI_TOTP_KEY` | 64 hexadecimal characters (32 random bytes) for authenticator encryption. See below. |
| `SIMBICI_ACCOUNTS_DB` | the database file (default: `~/.simbici/accounts/accounts.db`) |
| `SIMBICI_ACCOUNTS_BREACH_CHECK` | `0` turns off the breached-password check |
| `SIMBICI_GOOGLE_CLIENT_ID`, `SIMBICI_GOOGLE_CLIENT_SECRET` | offer *Log in with Google* |
| `SIMBICI_MICROSOFT_CLIENT_ID`, `SIMBICI_MICROSOFT_CLIENT_SECRET` | offer *Log in with Microsoft* (personal accounts: Outlook.com, Hotmail, Live) |
| `SIMBICI_ACCOUNTS_INTROSPECT_KEY` | a long random secret shared with race servers (`simbici race-server --auth accounts`); unset, `/api/introspect` is off |
| `SIMBICI_ACCOUNTS_ADMINS` | administrators: account ids (`acct-12`) or email addresses, separated by commas or spaces (see *Admin pages* below) |
| `SIMBICI_ACCOUNTS_SERVER_CALLBACKS` | race servers whose admins sign in here: their exact callback addresses, e.g. `https://races.example.org/admin/callback` |

## How passwords are handled

Following NIST SP 800-63B-4 and the OWASP cheat sheets: at least 15
characters and up to 128, with no rules about capitals or symbols; passwords that are easy to
guess or that appear in a known data breach are refused; every form has a *Show password*
box, and pasting and password managers work. Passwords are stored only as Argon2id hashes,
upgraded at the next login if the settings are raised, and are Unicode-normalised (NFC) first
so an accented letter is the same however it was typed. Wrong passwords are slowed down (5
for one account from one network address or 20 total from that address in 15 minutes; the counts are kept in the
database, so a restart doesn't reset them), and a wrong password and an unknown address get
the same answer. A login lasts a
month at most and ends after two weeks without a visit; changing or resetting the password
logs out every other device and sends the account a notice. The breach check asks
[Have I Been Pwned](https://haveibeenpwned.com/Passwords) with the first five characters of the
password's SHA-1, never the password. The same check runs after each login, so a password that
leaks later has to be changed at the next visit. The public pages at `/terms` and `/privacy` use the English and Spanish account translations.
Before public registration, configure the operator and a monitored privacy address (the
service logs a warning at startup while either is missing). Review
the text against the actual hosting, backups, providers, audience and jurisdiction. The
country identifies the operator and makes no claim about server location. When updating
the policies, update both translations and TERMS_VERSION (the date the pages show). Existing
accounts retain their original acceptance records.

Monthly popularity lists and creator announcements are proposals. Keep private sync
separate from participation. Obtain an explicit choice before counting or publishing
anything. Do not use sex, age, weight or other body measurements in those counts.

## Authenticator keys

Install the updated server extra before upgrading. The first startup
encrypts existing authenticator secrets with AES-256-GCM. For hosting, set `SIMBICI_TOTP_KEY`
before that startup (generate it with `python -c "import secrets; print(secrets.token_hex(32))"`).
Otherwise the service creates a private key file beside the database with `.key` appended.
Back up the key separately and retain it across restarts. Losing the key prevents startup
with encrypted records. Protect older backups and SQLite journals that may contain plaintext.
To move a local installation to a secret manager, use the existing key file's contents.

## What apps and race servers can call

How simbici connects (the one-time code and the app token) is in the README,
[Connecting simbici](accounts.md#connecting-simbici). What apps
and race servers can call:

| Call | What |
| --- | --- |
| `POST /api/connect/token` `{code, redirect_uri}` | simbici exchanges the code for `{token, id, name, expires_at}` plus separate `sync_token` and `activity_token` credentials only for approved permissions |
| `GET /api/profile` with the sync bearer token | Read allowed fields and the current revision. The race sign-in token cannot access this endpoint. |
| `POST /api/profile` with the sync bearer token | Send `{revision, changes}` with selected fields. Empty changes acknowledge an import. A stale revision returns 409. |
| `POST /api/activities` | Activity bearer token. Send an uncompressed JSON recording. Returns an opaque ID with 201, 200 on an identical retry or 409 for different content under the same local ride ID. |
| `GET /api/activities?offset=0` | Activity bearer token. Up to 30 summaries, newest first. Use `next_offset` until null. |
| `GET /api/activities/{id}` | Activity bearer token. Returns the rider’s recording or 404. |
| `POST /account/activities/{id}/delete` | Signed-in owner’s browser session and CSRF form token only. Returns 204. |
| `GET /api/me`, `Authorization: Bearer TOKEN` | `{id: "acct-N", name, email_verified, created}`; never the email address; 401 for a revoked or expired token |
| `POST /api/token/revoke`, `Authorization: Bearer TOKEN` | the token ends (204) |
| `POST /api/introspect` `{token}`, `X-Simbici-Introspect-Key: KEY` | for race servers: `{active: true, id, name, verified}` or `{active: false}`; not counted as a use |

For the activity API, send `Authorization: Bearer ACTIVITY_TOKEN`. Use the local activity
JSON structure with `summary`, `samples` and optional `intervals`. The local ID is
`summary.id` and the start is Unix seconds. The server keeps allowlisted performance
fields, zones, workout names and interval results. It skips the workout definition and
unrelated metadata. Optional `source` accepts `device` and `version` strings. Include
`include_gps: true` only for rides selected for coordinate sharing and omit coordinates
from the request otherwise. The activity token cannot access profile or race endpoints.

These endpoints are rate-limited per network address, and unknown tokens or wrong keys are slowed down.

The service accepts rides started within the past 30 days and hides them as soon as that
window ends. Scheduled cleanup removes expired rows. Account downloads include retained
rides and deleting the account removes its online activities. Local copies are unaffected.
Initial limits per rider are 300 recordings, 32 MiB of stored JSON and 60 upload attempts
per hour. Each request is limited to 8 MiB and 43,200 samples.

## Admin pages

Administrators (the owners listed in `SIMBICI_ACCOUNTS_ADMINS`, and accounts
given the role on these pages) open `/admin` once they
have two-step login on. They find an account by email (or its start), id (`acct-12`) or name,
and see a limited profile summary (name, email, FTP, country and region), devices with their
address, apps and the security log. The admin pages hide age and weight. They never show a password hash, an authenticator secret, a token or a recovery code. With a login
from the last 15 minutes (else *Log in again* first) an admin can:

- *disable* an account (with a reason): its logins end, its apps are disconnected, it can't
  log in (only someone who types the right password is told why) and `/api/introspect`
  answers `{active: false}`; *enable* it again (apps stay disconnected);
- log it out on every device, revoke one app or all of them;
- reset its two-step login, after typing the account's email address to confirm;
- send a new confirmation link to an account that never confirmed its address (the link
  also asks for a new password, since whoever signed up may not be whoever reads the inbox),
  or mark the address confirmed;
- move an account to a new address: a link goes there, and the account moves (and its
  logins end) only when it is opened; the old address gets a notice;
- delete an account, after typing its email address: as when riders delete their own,
  everything about it goes (profile, logins, apps, links, security log); the rider gets a notice;
- invite someone: they get a link, valid for a week, to choose their name and password, which
  confirms the address;
- give an account the administrator role, or take it back.

`/admin` lists every account, 50 a page, with filters (email not confirmed, disabled,
administrators, two-step login on or off), sorted newest, oldest or by last login, and the
search above it.

Each change is written to the account's security log, where the rider reads "An administrator
…" (not who, nor from where), and to the admin's own log with the account's id. Disabling and
resetting two-step login also email the rider. The emails these changes send count towards
the usual three an hour per address, and 30 an hour per administrator.

Race servers cache introspection answers for up to a minute, so a disabled rider's races
stop within a minute.

## Owners and administrators

The accounts in `SIMBICI_ACCOUNTS_ADMINS` are the *owners*: the
pages can't take that away. An owner (or another administrator) can give a confirmed account
the administrator role from its admin page; it is kept in the database and still needs
two-step login to use. Only an owner can change an owner's account or the mail server.
Nobody can disable, delete, move or demote their own account from the admin pages.

## Mail server

`/admin/mail` shows the mail settings (server, port, encryption, login,
password, from address) and where each comes from: *saved here*, *from the environment*
(`SIMBICI_SMTP_HOST`, …) or *the built-in default*. An owner can change them there, with a
login from the last 15 minutes; they apply at once, no restart. Precedence, field by field: a
value saved on the page wins over the environment, which wins over the default. A field that
was never changed on the page keeps following the environment, and *Forget the saved
settings* goes back to the environment's entirely. The password is sealed with the same key as
authenticator secrets (`SIMBICI_TOTP_KEY` or the `.key` file) and never shown: leave the field
empty to keep it, or tick *Clear the password*. Settings that would send mail unencrypted to
another machine are refused. *Send test email* sends one to the admin's own address now and
shows the mail server's error if it fails (ten an hour). While mail still goes to
`127.0.0.1:1025`, the local test inbox, `/admin` warns that confirmation emails aren't
really going out. Changes are written to the admin's own log (which fields, never values).

## Google and Microsoft

Register an application with the provider (Google Cloud console →
*OAuth client ID*, type *Web application*; Microsoft Entra → *App registrations*, account type
*Personal Microsoft accounts*), give it the redirect address
`https://accounts.example.org/login/google/callback` (or `/login/microsoft/callback`), and set
the client ID and secret above. The buttons appear once both are set. simbici asks only for
the rider's name and email address and never sees their Google or Microsoft password. A
provider is never joined to an existing account by matching email addresses: the account's
owner connects it from the security page. Google's verified addresses are accepted as
confirmed; an account created through Microsoft still confirms its address by email.
Enable the optional `auth_time` ID-token claim in the Microsoft registration for fresh sign-in.
The server checks RS256 signatures using public keys fetched from the provider at sign-in.
If keys are unavailable, provider sign-in must be retried.

## Upgrading from openride

The project was called openride. A service started with the old version keeps its data and
its riders' logins:

- **Data:** the default database is under the data folder, `~/.simbici/accounts/accounts.db`
  (its key file next to it). At the first start, `~/.openride` is moved to `~/.simbici` for the
  user the service runs as; with `SIMBICI_ACCOUNTS_DB` (or the old `OPENRIDE_ACCOUNTS_DB`) the
  file stays where you put it. The file names didn't change.
- **Environment:** the `OPENRIDE_*` variables keep working. Rename them to `SIMBICI_*` when
  convenient (in a systemd unit, `Environment=`/`EnvironmentFile=` lines).
- **Command and unit:** `ExecStart=.../bin/openride accounts` still works (with a notice on
  the log); change it to `.../bin/simbici accounts`. If you named the unit `openride-accounts.service`,
  you may rename it (`systemctl disable --now` the old one, enable the new one); nothing
  depends on the unit's name.
- **Cookies:** the service now sets `simbici_*` cookies (`__Host-simbici_session` over HTTPS)
  and still accepts the `openride_*` ones, so riders stay logged in; logging out clears both.
- **Apps and race servers:** apps from before the rename approve at `/connect/openride`, new
  ones at `/connect/simbici`; both paths work. App tokens, the introspection key and its header
  (`X-Openride-Introspect-Key`, also accepted as `X-Simbici-Introspect-Key`) are unchanged.
- **Emails and pages** say simbici. Authenticator apps keep the entry they have (named
  openride); codes don't depend on the name. Set `SIMBICI_MAIL_FROM` if your sender's name
  still says openride.
