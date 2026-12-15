# Backup & restore in detail

The README has the short version, [Backup & restore](../README.md#backup--restore).

**API keys and tokens are left out** unless you tick *Include API keys and tokens*: the Strava
app secret and connection, the intervals.icu key, Mapillary / Google / Cesium ion tokens, your
openride accounts sign-in, race server keys, paired phones, the network PIN and group codes.
Anyone with such a file can use them, so keep it private. Paired devices (trainer, HR strap,
controllers) are included; on another computer you may have to pair them again.

To restore, choose the `.zip` under *Restore*. openride checks it first (format version,
checksums, sizes and file count, no paths outside its folder, no links) and shows what it
holds and what is here now. Then:

- **Merge** keeps what is here and adds what is new. A route, workout or ride that differs on
  both sides keeps the newer one, or (*keep both*) adds the backup's route or workout under a
  new id. Settings you changed here stay; settings still at their default take the backup's.
  FTP history and earned achievements are combined.
- **Replace** first moves your current data to `before-restore-<date>/` in the openride folder
  (nothing is deleted), then writes the backup. API keys and sign-ins the backup doesn't carry
  are kept from this computer.

A restore never runs during a ride. The page reloads afterwards with the restored data.

**Automatic backups** (off by default): give a folder (a full path, ideally another disk or a
synced folder) and how many to keep; openride then makes one a week while it runs, named
`openride-backup-<date>.zip`, without API keys, and removes the oldest of its own beyond that
number. Settings `auto_backup_dir` and `auto_backup_keep` in `settings.json`.

From the command line: `openride backup [file or folder]` (`--include-secrets` for keys and
tokens) and `openride restore FILE [--mode merge|replace] [--conflicts newer|both]`, which
shows the same preview and asks before it writes anything. Restart openride after restoring
from the command line while it runs.
