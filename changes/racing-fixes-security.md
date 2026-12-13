---
type: security
---
- Race servers ignore a category sent in a rider's own profile, so riders can no longer enter an easier category than their W/kg allows.
- A rider who joins a road race late now starts at the line instead of appearing kilometres down the road on their first report.
- Race servers flag riders who go further than their reported power can take them (with room for drafting and descents) and put their results under review; operators can also hold such riders to that distance (`speed_power_action: clamp`).
- On race servers that use openride accounts, a rider must send their sign-in to join a race, so a disabled account can't race by leaving it out; sign-ins are only checked for real entries and are rate-limited per address.
- The group ride relay limits the routes it keeps in memory and the new rides one address can open, and makes room by dropping the longest-empty ride instead of turning everyone away.
- Spectators can no longer fill a race and lock its riders out: they have their own limit and entrants always get in.
