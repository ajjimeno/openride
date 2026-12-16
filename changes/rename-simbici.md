---
type: changed
---
- openride is now called **simbici**: the command, the app's title and texts in English and Spanish, the accounts pages and emails, and the project's address (github.com/ajjimeno/simbici).
- Your data moves by itself: at the first start, `~/.openride` is renamed to `~/.simbici`, and a link is left at the old place where the system allows it. If both folders exist, `~/.simbici` is used and the old one is left as it is, with a warning. If the move fails, simbici keeps using `~/.openride`. Nothing is deleted.
- Every `OPENRIDE_*` environment variable still works (`OPENRIDE_HOME`, `OPENRIDE_KEEP_AWAKE`, `OPENRIDE_ACCOUNTS_INTROSPECT_KEY`, `OPENRIDE_RACE_CREATE_KEY`, ...). The new `SIMBICI_*` name wins when both are set.
- Backups made as `openride-backup-*.zip` restore as before; new backups are named `simbici-backup-*.zip` and older versions can still restore them.
- Browser settings (graphics quality, sound, language, pacers, ...) are copied to their new names; the old ones are kept for one more version.
- simbici and older openride versions still ride together: group rides, relays, races and race servers work across the rename, and route fingerprints are unchanged.
- Accounts services and race servers keep their logins: the old cookies and the old approval address (`/connect/openride`) are still accepted, and the app tokens, database and data folder layout are unchanged. What operators can update is in the accounts and race server guides.
