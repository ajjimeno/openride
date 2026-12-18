---
type: fixed
---
- Ending a ride takes the resistance off the trainer at once, even while a minute checkpoint is still being written to a slow disk.
- Ending a ride just as a checkpoint finished could, rarely, save the ride twice under two ids. It is now always one ride.
- The Rider tab no longer reports an error when the Strava or account status can't be fetched, for example when the page reloads right after restoring a backup.
