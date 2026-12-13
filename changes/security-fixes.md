---
type: security
---
- Other web sites open in your browser can no longer control openride: the ride connection and every request that changes something must come from openride's own page, opened as 127.0.0.1 or localhost.
- openride only answers to 127.0.0.1, localhost and this computer's own name (and its network addresses with `--lan`), so a site can't reach it by pointing its own name at your computer and read your API keys.
- Requests that change something must send JSON or a file upload, so another site can't slip them in as plain-text form posts.
- Profile store, network PIN and network secret can now only be changed in settings.json, and the settings page no longer gets the network secret.
- With `--lan`, wrong PINs and group codes are limited even when many are sent at once: 5 per device and 30 overall every five minutes.
- settings.json, which holds your API keys, is now readable only by you, and so is the openride folder; openride fixes older files when it starts.
