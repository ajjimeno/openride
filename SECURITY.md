# Security

## Reporting a vulnerability

Please report security problems privately. Don't use a public issue.

Use GitHub's **private vulnerability reporting**: on the repository page, open the
**Security** tab and choose **Report a vulnerability**. Only the maintainers can see
your report.

Please include:

- what an attacker could do
- how to reproduce it: the steps, the version or commit, and the settings that matter
- whether you plan to publish your findings, and when

We aim to confirm receipt within a week. This is a volunteer project, so fixes may take
longer. We'll keep you informed, and we'll credit you in the release notes unless you'd
rather we didn't.

## What is in scope

- **The accounts service** (`openride accounts`): sign-up, sign-in, two-step login,
  sessions, app tokens, profile sync, private ride storage and the admin pages.
- **The race server** (`openride race-server`): its sign-in, admin pages and race data.
- **The local app** (`openride serve`): its HTTP API and websocket, the phone companion
  on the local network, backup and restore, and the handling of saved tokens for Strava,
  intervals.icu, Mapillary, Cesium ion and the accounts service.

Problems in third-party services that openride talks to (map tiles, terrain, Strava and
others) should go to those services.

## Supported versions

Fixes go into the latest version on `main`. Please check that the problem still exists
there before reporting.
