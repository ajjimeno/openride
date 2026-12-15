# Online accounts: the rider's guide

The README has the short version, [Online accounts](../README.md#online-accounts-in-development).
This page has the details of everything a rider can do with an account. Running the service
is in [accounts-server.md](accounts-server.md).

- [Rider profile](#rider-profile)
- [Sync rider settings](#sync-rider-settings)
- [Private ride storage (API only)](#private-ride-storage-api-only)
- [Account settings](#account-settings)
- [Email confirmation](#email-confirmation)
- [Two-step login](#two-step-login)
- [Security page](#security-page)
- [Connecting openride](#connecting-openride)

## Rider profile

After login, choose *Edit rider profile* to change your display name,
age, weight, height, functional threshold power (FTP), maximum heart rate, country, region,
preferred units, avatar and primary jersey colour. Only the display name is required. Clear an optional measurement
to remove it. Age is entered in years and does not update automatically. Enter weight in kg
and height in cm. The overview shows weight in your preferred units and calculates W/kg
when both FTP and weight are present. The dashboard also shows your jersey, the number of
connected apps and the most recent profile sync among active connections.

## Sync rider settings

Sync is manual and optional. You can still ride offline.

1. On the computer running openride, save the accounts address in the Rider settings and
   choose *Sign in*. If already connected without sync permission, sign out and reconnect.
   Tick the optional profile access box on the approval page. Only approve a trusted computer.
2. Save your local edits before choosing *Compare profiles*. The comparison reads your
   online profile and shows differences from the last saved settings on this computer.
3. Select fields, then choose *Use online values* to import or *Use local values* to upload.
   Confirm the replacement. If either side changed, compare again before retrying.
   Weight is compared in kg to one decimal place. Height is in cm. Missing values, automatic
   units and values outside the supported range cannot replace a setting.
4. Revoke a connection under *Security → Apps* or sign out locally to end access.
   Revocation does not erase values already copied to a device.

The permission covers display name, weight, height, FTP, maximum heart rate, units, avatar
and primary jersey colour. Display name is also used for local group rides. To include
country and region, enable their sync in *Edit rider profile*. Age, credentials, hardware
settings and activities are excluded from profile sync. The account does not create a public profile.

## Private ride storage (API only)

When connecting a computer, you can separately allow
it to upload and read rides, including route names, power, weight and heart rate. Existing
connections have no activity access. GPS access requires a second checkbox and is off by
default. Without it, the service strips sample coordinates on upload and download. Route
names may still reveal a place. Review or revoke the connection under *Security → Apps*.
Granting permission alone uploads nothing. The local uploader and history pages are still
in development.

The service accepts rides started within the past 30 days and hides them as soon as that
window ends. Scheduled cleanup removes expired rows. Account downloads include retained
rides and deleting the account removes its online activities. Local copies are unaffected.
Initial limits per rider are 300 recordings, 32 MiB of stored JSON and 60 upload attempts
per hour. Each request is limited to 8 MiB and 43,200 samples.
The selected fields control each copy. A computer with permission can read and update
all allowed fields until revoked or expired.

## Account settings

Confirm your password before changing your email, downloading your
account data or deleting your account. With provider-only login, confirm your identity on
the Security page first, then return to the action within five minutes. Each confirmation
allows one action.

- To change email, open the newest link in the same logged-in browser within one hour and
  confirm. The old address receives a notice. Other sessions and outstanding reset links end.
- *Download account data* saves a private JSON file with your profile, connected identities,
  devices, sessions and retained security activity. Times are Unix seconds.
- *Delete account* requires typing `DELETE`. It permanently removes the online account and
  associated records from the live database. Local rides and settings remain on your computer.
  Hashed rate-limit counters expire separately.

## Email confirmation

Open the confirmation link in the same browser profile that
requested it. Each link needs a matching one-hour cookie. A later request invalidates
the previous link. Existing pending links from before this update require a new sign-up.

## Two-step login

On the security page a rider can add an authenticator app (any TOTP app:
enter the setup key by hand; there is no QR code yet). Finish in the same session within
five minutes of starting setup or authenticate again to restart. Logging in then also takes the app's
six-digit code, however they log in, including after a password reset and through Google or
Microsoft. Ten single-use recovery codes are shown once for a lost phone. Turning it off takes
the password and a code. There is no other way back in if the app and the codes are both lost.

## Security page

Devices that are logged in (each can be logged out), and the last 25 things
that happened to the account: logins, wrong passwords, password and two-step changes. A login
from a browser the account hasn't seen before is reported by email. The log keeps the network
address and browser of each event for 180 days.

## Connecting openride

In openride, *Settings → Sign in* (with `accounts_url` set) opens
`/connect/openride` in the browser. The rider logs in if needed and approves openride on this
computer; the browser goes back to openride with a one-time code (valid two minutes, once),
only ever to `http://127.0.0.1:PORT/api/account/callback` (or `localhost`, `[::1]`), and
openride trades the code for an *app token* that it keeps in `~/.openride`, never in the page.
An app token lasts 180 days and is listed on the security page under *Apps*, with when it was
last used and a *Revoke* button. Logging out on every device does not disconnect apps;
changing or resetting the password does. Signing out in openride revokes its token.
What apps and race servers can call is in
[accounts-server.md](accounts-server.md#what-apps-and-race-servers-can-call).
