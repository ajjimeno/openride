# Running a relay or a race server

This is for whoever hosts group rides over the internet or competitions for many riders. How
riders use them is in the README: [Group rides over the internet](../README.md#group-rides-over-the-internet)
and [Competitions](../README.md#competitions). The design of the race server (the contract
between its parts, the protocol and the decisions made while building it) is in
[racing.md](racing.md); this page is how to run one.

- [Running a relay](#running-a-relay)
- [Running a race server](#running-a-race-server)
- [Setting up HTTPS](#setting-up-https)
- [Who is who](#who-is-who)
- [Public events and private rides](#public-events-and-private-rides)
- [Keeping it friendly](#keeping-it-friendly)
- [Admin pages](#admin-pages)
- [Rider profiles from a database](#rider-profiles-from-a-database)
- [Upgrading from openride](#upgrading-from-openride)

## Running a relay

On any server with a public address (a €4/month VPS is plenty for hundreds of
riders): copy simbici there, `python3 -m venv .venv && .venv/bin/pip install .`, and run
`.venv/bin/simbici relay` (port 8766; no Bluetooth or graphics needed) behind an HTTPS proxy,
for example [Caddy](https://caddyserver.com/), which gets the certificate by itself:

```text
# /etc/caddy/Caddyfile
relay.example.org {
    reverse_proxy 127.0.0.1:8766
}
```

and start the relay with `.venv/bin/simbici relay --host 127.0.0.1 --behind-proxy` (as a systemd service
to keep it running; [Setting up HTTPS](#setting-up-https) has the whole setup). Riders then enter just `relay.example.org`. Limits: 60 riders a room, 16
connections from one address, 2,000 rooms.

A relay keeps rooms in memory only and forgets them 15 minutes after the last
rider leaves. It sees the names, positions, speeds and W/kg of the riders in a room, and the
routes they share. A wrong code finds an empty room, never someone else's ride.

## Running a race server

To race other people, everyone points simbici at the same race
server: Events → *Race server…* → its address (and the create key if it has one). The server
owns the clock, the calendar, sign-ups, the race (bots ride there) and the results; each
rider's simbici sends its own rider 2 times a second and gets the whole field back. Run it like
a relay (see above), on its own port:

```bash
.venv/bin/simbici race-server --host 127.0.0.1 --behind-proxy --create-key "$KEY"
# port 8768; data in ~/.simbici/race-server (--data DIR); SIMBICI_RACE_CREATE_KEY also works
```

behind an HTTPS proxy (`races.example.org { reverse_proxy 127.0.0.1:8768 }` with Caddy).
Riders' names, categories, W/kg, kit colours and race positions are public on the server;
weights and FTPs are not. A race running when the server stops is cancelled.

A race server takes up to 2,000 spectators per race, and riders who signed up always get in.

The command line options:

```text
simbici race-server [--port 8768] [--data DIR] [--create-key KEY] [--profile-store SPEC] [--behind-proxy]
                    [--auth rider-key|accounts] [--accounts-url URL] [--organiser ID] [--config policy.json]
                    [--admin-key KEY | --admin ACCOUNT_ID --public-url URL]
                    [--require-route-hash]
                                  host competitions for many riders (on a server; admin pages at /admin)
simbici race-server ban|unban|hide|unhide TARGET [--reason TEXT] [--data DIR]
                                  moderate: a rider id, an address or network, or an event id
```

## Setting up HTTPS

HTTPS is recommended but not required. Without it, everything a rider's simbici sends (rider
keys, the create key, positions and W/kg) crosses the internet readable by anyone on the
way. For a club's Sunday race that may be fine; HTTPS costs nothing with
[Caddy](https://caddyserver.com/) and takes about 15 minutes, so it is worth doing.
The one exception is the accounts service, which carries passwords: it refuses to run for
other machines without an `https://` address (see [accounts-server.md](accounts-server.md)).

simbici's servers speak plain HTTP; a proxy in front of them on the same machine does HTTPS
and gets the certificate. Riders type just the name (`races.example.org`) and simbici uses
`https://` and `wss://` by itself.

**Plain HTTP instead.** Start the server without `--host 127.0.0.1` (it then listens on every
address) and open its port in the firewall. Riders enter the address with the port,
`203.0.113.5:8768` or `races.example.org:8768` (`:8766` for a relay): an IP address or a name
with a port means plain http, a bare internet name means https.

### What you need

- A server with a public IP address (any small Linux VPS) with Python 3.10 or newer.
- A domain name, with a DNS **A** record (and **AAAA** for IPv6) for each service pointing at
  the server, for example `races.example.org`, `relay.example.org` and
  `accounts.example.org`. A free name from a dynamic DNS service works too.
- Ports **80** and **443** open in the server's firewall (and the hosting provider's).
  Caddy uses port 80 to prove to Let's Encrypt that it owns the name. simbici's own ports
  (8766-8768) stay closed: only the proxy talks to them.

### 1. Install simbici

```bash
sudo useradd --system --create-home --home-dir /opt/simbici simbici
sudo -u simbici git clone https://github.com/ajjimeno/simbici.git /opt/simbici/app
cd /opt/simbici/app
sudo -u simbici python3 -m venv .venv
sudo -u simbici .venv/bin/pip install .
```

The race server keeps its data in `/opt/simbici/.simbici/race-server` (the `simbici` user's
home); `--data DIR` puts it elsewhere.

### 2. Run each service with systemd

One unit per service, listening on `127.0.0.1` only, with `--behind-proxy` so the per-address
limits see the rider's address rather than the proxy's. Secrets go in a file only root can read:

```bash
sudo install -m 600 /dev/null /etc/simbici.env
python3 -c 'import secrets; print("SIMBICI_RACE_CREATE_KEY=" + secrets.token_urlsafe(24))' | sudo tee -a /etc/simbici.env
```

```ini
# /etc/systemd/system/simbici-race.service
[Unit]
Description=simbici race server
After=network-online.target
Wants=network-online.target

[Service]
User=simbici
WorkingDirectory=/opt/simbici/app
EnvironmentFile=/etc/simbici.env
ExecStart=/opt/simbici/app/.venv/bin/simbici race-server --host 127.0.0.1 --behind-proxy
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

For a relay, copy it as `simbici-relay.service` with
`ExecStart=/opt/simbici/app/.venv/bin/simbici relay --host 127.0.0.1 --behind-proxy`; for
the accounts service, `simbici-accounts.service` with `simbici accounts --behind-proxy` and
its settings (`SIMBICI_ACCOUNTS_URL=https://accounts.example.org` and the rest from
[accounts-server.md](accounts-server.md)) in the environment file. Then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now simbici-race simbici-relay   # and simbici-accounts
journalctl -u simbici-race -f                            # its log
```

### 3. Put Caddy in front

Install Caddy from your distribution or [caddyserver.com](https://caddyserver.com/docs/install)
and list the services you run:

```text
# /etc/caddy/Caddyfile
races.example.org {
    reverse_proxy 127.0.0.1:8768
}
relay.example.org {
    reverse_proxy 127.0.0.1:8766
}
accounts.example.org {
    reverse_proxy 127.0.0.1:8767
}
```

```bash
sudo systemctl reload caddy
```

Caddy gets a Let's Encrypt certificate for each name on the first request and renews it by
itself; it passes the live race and group ride connections (WebSockets) through and adds the
`X-Forwarded-For` and `X-Forwarded-Proto` headers simbici reads. Nothing else to configure.

### Or nginx

If the server already runs nginx, get a certificate with
[certbot](https://certbot.eff.org/) (`sudo certbot --nginx -d races.example.org`) and proxy
like this. The `Upgrade` and `Connection` lines matter: without them the pages load but races
and group rides never connect.

```nginx
# in the http { } block, once
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 443 ssl;
    server_name races.example.org;
    # ssl_certificate lines: certbot adds them

    location / {
        proxy_pass http://127.0.0.1:8768;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 1h;
    }
}
```

Use one proxy only: with `--behind-proxy` simbici trusts the last `X-Forwarded-For` entry, so
a CDN or second proxy in front would make every rider look like the same address (see
[accounts-server.md](accounts-server.md#running-behind-a-proxy)).

### 4. Check it

```bash
curl -sS https://races.example.org/api/race/info     # the race server answers in JSON
curl -sSI https://relay.example.org/                 # HTTP/2 200
curl -sS https://accounts.example.org/healthz
```

Then in simbici: Events → *Race server…* → `races.example.org`; the events list loads, and a
test race shows the field moving. For a relay: Group ride → *Ride over the internet* → `relay.example.org` → *Start online ride*.

If it fails:

- **The certificate never arrives:** the DNS record doesn't point at the server yet
  (`dig +short races.example.org`), or port 80 is blocked. `journalctl -u caddy` says which.
- **502 Bad Gateway:** the simbici service isn't running (`systemctl status simbici-race`) or
  listens on another port.
- **Pages load, races don't connect:** the proxy isn't passing WebSockets (nginx: the
  `Upgrade` lines above).
- **Everyone hits the per-address limits together:** `--behind-proxy` is missing, so every
  rider has the proxy's address.

## Who is who

By default a race server gives each rider a secret rider key on their
first sign-up (simbici keeps it in `race_tokens.json`). With
`--auth accounts --accounts-url https://accounts.example.org` (and the accounts service's
introspect key in `SIMBICI_ACCOUNTS_INTROSPECT_KEY`) riders sign in with their simbici
account instead: Settings → *simbici accounts address* → Save → *Sign in*, which opens the
accounts site to approve this simbici. The account's name is the rider's name there.
Running the accounts service itself is in [accounts-server.md](accounts-server.md).

## Public events and private rides

Only organisers put events on the public calendar:
whoever has the create key, or riders listed with `--organiser RIDER_ID` (repeatable).
Anyone else creates a **private ride**: not listed, joined with its invite code (Events →
*Invite code* → *Join ride*), up to 20 riders and 50 bots, 3 upcoming per rider. A server
caps events at 100 bots, and runs at most 50 races and 2000 bots at once; events start at
most 90 days ahead. Change any of these with `--config policy.json` (see
[racing.md](racing.md)).

## Keeping it friendly

Names and event titles are checked (no links, no slurs or
profanity, also spelled with digits); in a race riders send only preset messages
("Ride on", "Nice pull!", ...), one every 5 s, and anyone can mute a rider. Implausible
numbers (over 25 W/kg for 5 s, 7 W/kg for 20 min, 120 km/h) are capped and the result is
marked *under review*. Three sign-ups without starting in 30 days block sign-ups for a
week. An event's organiser can remove and ban riders from it; the server's owner bans
riders or addresses and hides events:

```bash
.venv/bin/simbici race-server ban rk-0123456789ab --reason "abuse"   # or an address / network
.venv/bin/simbici race-server hide EVENT_ID                         # unban / unhide undo
```

Every moderation action is appended to `moderation.log.jsonl` in the server's data folder.
An organiser sees *Riders* on their event's card in the Events tab: *Remove* takes a rider out
(they may sign up again), *Ban* also keeps them out of that event.

## Admin pages

The race server has its own admin site at `https://races.example.org/admin`
(plain pages, no script): a dashboard (live races, riders connected, bots racing against the
caps, upcoming events), every event including private and hidden ones (search, hide, cancel,
see the riders, remove or ban one), results *under review* with why and the numbers behind
the flag (accept, or disqualify: the rider is ranked last and loses their points), server
bans by rider id or address/network with a reason and an optional number of days, organisers
(added here, besides `--organiser`), the limits in effect (read-only: they come from
`--config`), and the moderation log with filters. Every sign-in and action is logged with the
admin's id. Who gets in:

```bash
# rider keys: whoever has the admin key (at least 24 characters; or SIMBICI_RACE_ADMIN_KEY)
.venv/bin/simbici race-server --behind-proxy --admin-key "$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
# simbici accounts: the listed accounts, signing in on the accounts site
.venv/bin/simbici race-server --behind-proxy --auth accounts --accounts-url https://accounts.example.org \
    --admin acct-12 --public-url https://races.example.org
```

With accounts, the accounts service must list the race server's callback in
`SIMBICI_ACCOUNTS_SERVER_CALLBACKS=https://races.example.org/admin/callback`, and the admin's
account needs two-step login and a login from the last 15 minutes; no app token is made. An
admin session lasts 30 minutes (it survives a restart; a new admin key ends them all), and sign-ins are rate-limited per address.

## Rider profiles from a database

Riders (name, weight, FTP, category, kit, country, and
which ones are bots) are read through one small interface, `ProfileStore`. simbici ships a
JSON file (`profiles.json`); a database-backed store is a Python class with `get`, `get_many`
and `list`, plugged in with one setting, `"profile_store": "python:package.module:factory"`
in `settings.json`, or `simbici race-server --profile-store python:package.module:factory`.
Bots marked `is_bot` in the store join races before generated ones. See
[profiles-store.md](profiles-store.md); the design of the whole feature is in
[racing.md](racing.md).

## Upgrading from openride

The project was called openride. Relays and race servers from before and after the rename
work with riders on either version:

- **Data:** the default data folder is `~/.simbici/race-server`. At the first start,
  `~/.openride` is moved to `~/.simbici` for the user the server runs as (if both exist,
  `~/.simbici` is used and a warning is logged). With `--data DIR` nothing moves.
- **Environment:** `OPENRIDE_RACE_CREATE_KEY`, `OPENRIDE_RACE_ADMIN_KEY`,
  `OPENRIDE_RACE_PUBLIC_URL`, `OPENRIDE_ACCOUNTS_INTROSPECT_KEY` and every other `OPENRIDE_*`
  variable still work; the `SIMBICI_*` name wins when both are set.
- **Command and unit:** `ExecStart=.../bin/openride race-server ...` (or `relay`) still works,
  with a notice on the log; change it to `.../bin/simbici`. Rename an `openride-*.service` unit
  if you like (`systemctl disable --now` the old one, enable the new one).
- **Protocol:** unchanged. The headers keep their old names on the wire
  (`X-Openride-Group`, `X-Openride-Admin`, `X-Openride-Entry`, `X-Openride-Create-Key`); the
  servers also accept `X-Simbici-*`. Route fingerprints are the same as before, so stored
  events and their routes still match the riders' roads.
- **Admin pages:** the admin cookie is now `simbici_race_admin`; the old `openride_race_admin`
  is still accepted, so signed-in admins stay signed in.
