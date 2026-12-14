---
type: fixed
---
- On Windows, settings, routes, workouts, activities, race data and backups are always saved and read as UTF-8, so names with accents, other scripts or emoji no longer fail to save, fail to load or come back garbled. Activity files exported for upload carry such names correctly too.
- On Windows, command-line output with a name the console can't show prints a stand-in character instead of stopping with an error.
- Restoring a backup refuses Windows-style paths (C:\…, \\server\share, ..\…, NTFS streams) and file names Windows treats as devices (NUL, COM1) or silently changes (a trailing dot or space), on every system.
- ANT+: a device that takes the channel another just left no longer gets stuck searching, and closing openride releases the ANT+ stick before it exits.
