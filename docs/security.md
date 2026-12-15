# Security of the local server

How openride protects the server it runs on your own computer, the tablet PIN and the phone
companion. To report a vulnerability, see [SECURITY.md](../SECURITY.md). The online services
have their own pages: [race-server.md](race-server.md) and
[accounts-server.md](accounts-server.md).

- [The local server](#the-local-server)
- [A tablet as the screen](#a-tablet-as-the-screen)
- [Phone companion](#phone-companion)

## The local server

openride trusts this computer without a sign-in, so it makes sure requests come from its own
page and not from another web site open in the same browser:

- It answers only to `127.0.0.1`, `localhost`, `[::1]` and this computer's own name (plus its
  network addresses under `--lan`): a site that re-points its own name at 127.0.0.1 (DNS
  rebinding) gets *421 Misdirected Request*.
- The ride WebSocket (`/ws`) and every request that changes something (POST, PUT, DELETE) must
  come from openride's own page, opened as `http://127.0.0.1:8765` or `http://localhost:8765`
  (or the network address under `--lan`). Browsers say where a request comes from (`Origin`,
  `Sec-Fetch-Site`); anything from another site, even another port on this computer, gets
  *403*. Programs that are not browsers (another rider's openride, scripts) send neither and
  are let through.
- Request bodies must be JSON (`Content-Type: application/json`) or a file upload; only the PIN
  page posts a form.
- `profile_store` (it can load Python code), `network_pin` and `network_secret` can't be
  changed from the browser: edit `settings.json` for those. The settings page never gets
  `network_secret`.
- `settings.json` holds your API keys, so it is written readable by you only (0600) and the
  `~/.openride` folder is 0700; openride fixes both when it starts.

## A tablet as the screen

With `openride serve --lan` (see the README, [A tablet as the screen](../README.md#a-tablet-as-the-screen-amazon-fire-ipad-android)),
wrong PINs are limited: 5 from one address, and 30 from all addresses together, lock the PIN
page for five minutes (group codes count too). Each attempt counts as soon as it arrives, so
sending many at once doesn't get more guesses. openride answers to this computer's IP
addresses under `--lan`; if you open it by a DNS name of your own, list that name in the
`OPENRIDE_ALLOWED_HOSTS` environment variable (comma separated).

## Phone companion

The security model of the [phone companion](../README.md#phone-companion):

- It uses **your local network only**: the phone talks straight to this computer over Wi-Fi.
  Nothing goes through the internet or a cloud service.
- openride's own server listens on `127.0.0.1` only, as always (unless you start it with
  `serve --lan` for a tablet, see above, which has its own PIN). Only while the companion is on
  does openride open a **second, separate listener** on the local network (port 8769). That
  listener serves the phone page and the companion API, nothing else: the desktop UI, settings,
  routes, activities and every other API are not reachable from the network, with or without a
  phone's token.
- Apart from the phone page itself and the pairing request, everything there needs a **device
  token**. A phone gets one by presenting the pairing code, which is valid for 2 minutes, works
  once, and is burnt after 5 wrong guesses. Pairing is rate limited: 5 wrong codes from one
  address lock it out for 5 minutes, and at most 20 pairing attempts a minute are accepted
  overall. The token is 256 random bits, kept by the phone as an HttpOnly cookie and stored on
  the computer only as a SHA-256 hash (`companion.json`). **Remove** in the list of paired phones
  signs that phone out at once; **Turn off** closes the listener.
- The connection is **plain HTTP** (no certificates to install on a phone), so someone else on
  the same network could read what is sent: your ride numbers and the token. Use it at home or
  on a network you trust, not on public Wi-Fi.
