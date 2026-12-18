# Online profile audit

15 December 2026 · online_profile_1.6 · 04574ef

## Follow-up · 17 December 2026

The findings below describe the original audit. This follow-up separates changes on
main at 4815912 from work on online_profile_1.9.

| Finding | Status | Remaining work |
|---|---|---|
| 1 · Shared computer | 1.7 binds progress sync to a service and rider per data folder. | Use separate SIMBICI_HOME folders. Local file access and manual uploads are still shared within a folder. |
| 2 · Goal conflicts | 1.7 merges independent changes and asks the rider about conflicting targets. | Continue testing real devices and edits during requests. |
| 3 · Recording identity | 1.7 adds persistent recording IDs and distinguishes legacy summaries by measurements. | Truly identical legacy summaries remain indistinguishable. |
| 4 · Consent and retention | 1.7 adds progress erasure and revokes old grants. 1.8 adds bilingual policies and removes weight from the admin summary. | Verify operator details and review policies before launch. Erasure removes all online awards too. Community features still require explicit opt-in before launch. |
| 5 · Sync status | 1.9 adds on-demand checks, explicit re-upload, retry controls, timestamps and status refresh. | Checks cover uploads tracked on this computer. |
| 6 · Archive size | 1.9 sends changed ride summaries on repeat syncs and moves the merge outside the shared lock. | The 8 MiB cap, full first sync, full refresh on a changed remote revision and single archive row remain. Plan paged sync and test real-world data before increasing limits. |

Live provider sign-in, mail delivery, physical devices, production backups and privacy
review remain outside the offline checks.

### Follow-up verification

The isolated branch suite passed 1,358 tests with 35 skips. A local browser check
uploaded a simulated activity, deleted the online copy, checked the status and
explicitly uploaded it again without reloading the app. Two concurrent updates
to the same archive preserved both rides.

A loopback test used 25,092 synthetic ride summaries with identical power curves,
distinct IDs and no FTP changes. JSON body sizes exclude headers and transport overhead.

| Exchange | Sent | Received |
|---|---:|---:|
| Initial sync | 8,355,679 bytes | 8,356,269 bytes |
| Unchanged repeat | 44 bytes | 634 bytes |

Adding 200 more summaries exceeded the archive limit. The server returned HTTP 413
and all original records remained intact. These figures demonstrate transfer savings
for a warm cache. The server still reads and evaluates the full archive.

## Original audit

**Release recommendation** — Keep testing with isolated rider data. Resolve shared-computer isolation, silent data loss and the draft privacy and terms pages before opening long-term sync to the public. Existing activity permission alone does not enable progress sync.

Source paths below follow the subsequent package rename. Findings refer to the audited revision.

## Findings in priority order

### 1. High · Imported progress can pass between riders on a shared computer

Reproduced with a temporary home. Restored an account containing one award, two goals and an FTP change, cleared the account credentials, then built the next initial sync payload. It still contained the award, both goals and the FTP change, despite an empty rides directory. The local index also scans all rides in that home. This requires a second account to grant access and enable sync. The test inspected the outgoing data locally and did not send it to a second service.

The connection guard protects pending uploads but restored data is written into shared local files. See simbici/progress_sync.py lines 124–174 and simbici/server.py lines 550–553. Use separate SIMBICI_HOME directories per rider until fixed. Keep imported data scoped to service URL and stable account ID, and explicitly select which unassigned local history to import. Test A → sign out → B → A with an offline restart. B should receive no A records and A should recover its history.

### 2. High · Concurrent goal changes can be silently lost

Reproduced with progress_sync.merge. Two devices began with 2 weekly and 10 monthly rides. One changed weekly to 3, the other monthly to 15. The archive ended at 3 and 10. A stale base causes the entire online goal object to win, even for independent edits. Restore can then replace the local change and report success. This is documented behavior, but unlike profile sync it offers no conflict review.

Merge changed metrics separately using the saved base. Preserve both independent edits. If the same metric changed twice, keep the unsent edit until the rider resolves it. Test offline edits, explicit clearing, retries and edits made during a request. See simbici/progress_sync.py lines 106–117, 159–165 and simbici/server.py lines 555–602.

### 3. High impact, uncommon · Duplicate IDs overwrite historical rides

Reproduced by merging 10 km and 20 km summaries with the same local ID. The second replaced the first, leaving one ride of 20 km. IDs derive from local clock time. This can corrupt totals and records across devices or restored histories. The detailed activity API already distinguishes conflicting uploads. See simbici/session.py line 706 and simbici/progress_sync.py lines 114–117.

Use stable recording IDs preserved through backups. For legacy IDs, compare recording identity before merging, preserve conflicts and deduplicate identical retries. Test that two distinct rides survive in both sync orders.

### 4. Public launch blocker · Consent and retention controls

The terms and privacy pages display a draft notice (simbici/accounts/pages.py lines 495–497). Detailed activities expire after 30 days. Progress summaries, including route names, weight and power, remain until account deletion. Deleting a detailed activity only removes its activities row. This separation is documented and intentional. There is no independent archive erase control. The progress confirmation mentions retention but should explicitly include the FTP history, goals and awards left on the computer after sign-out.

Publish reviewed terms and privacy text. Explain both retention periods at deletion. Add an option to erase historical summaries and prevent offline devices from silently recreating them. Preserve earned badges separately according to the rider's choice.

### 5. Medium · Upload and progress status can become misleading

Static review of simbici/web/app.js lines 925–963, simbici/ride_uploads.py and simbici/accounts/db.py line 944. The local uploaded flag suppresses manual upload even after the online copy is deleted. Progress retries run in the background, but the panel polls progress only while queued unless a ride is pending. It can continue showing a retry after success. Reconcile the remote state on demand, offer explicit re-upload, and show last successful sync and next retry. Verify remote deletion and network recovery without refreshing the page.

### 6. Medium · Full history exchange has a hard ceiling

Every progress sync builds a full snapshot. The server merges and serializes the archive while holding the shared database lock. An 8 MiB cap applies to both requests and stored results. The archive grows independently of detailed activity expiry. This is a design risk, not a measured performance failure. Test near-limit accounts, simultaneous logins, and changes after reaching the cap. Prefer incremental updates, bounded pages and a visible recovery path. See simbici/progress_sync.py lines 208–255 and simbici/accounts/db.py lines 874–891.

## Coverage

| Area | Result and limits |
|---|---|
| Registration and confirmation | Tests cover confirmation, initiating-browser binding, replacement pending signups, expired links and unavailable mail. Real delivery and cross-device email clients remain unverified. |
| Login, logout and recovery | Password login, session expiry, individual and all-browser logout, reset links and revocation tests passed. Browser logout everywhere intentionally keeps connected apps. Password changes and resets revoke them. |
| Two-factor authentication | Tests cover authenticator setup, recovery code consumption, provider flows, reset and encrypted secret migration. Live providers and real authenticator apps were not exercised. |
| Profile editing and sync | Separate revocable permission, field selection, round trip and stale preview protection. Sync is manual. Full rider appearance is outside the current field set. |
| Activities and offline recovery | Manual upload, final save, checkpoint exclusion, retry after restart, grant isolation, GPS filtering and duplicate handling passed. See finding 5. |
| Achievements and goals | All 52 existing definitions appeared in Chrome. Restore, first earned dates and offline retry are covered. See findings 1 and 2. |
| Historical statistics | Weekly and monthly summaries, power bests, FTP history and route records use the training index. Partial courses are excluded. Legacy completion depends on matching the saved route. Account weeks use UTC today and local ride dates, so boundary differences merit tests. |
| Multiple devices | Simulated two local homes and restart against one loopback account service. Conflict and shared-home checks exposed findings 1–3. No physical multi-device testing. |
| Deletion and export | Tests cover confirmation, private account export including activities and progress, deletion and cascading removal. Local data remains. Server backup purge was not assessed. |
| Mobile layout | Chrome measured zero document overflow at 320, 375, 768 and 1200 CSS pixels for signup, forgot password, login, dashboard, security, password change, profile, activities and achievements. The activity list was empty. No physical touch, keyboard, screen reader or Safari checks. |
| Security and privacy | Reviewed password handling, browser proof, CSRF, throttling, application grants, GPS minimisation and data lifecycle. This was a local functional review. Production TLS, secrets, restores, live Google and Microsoft sign-in and Microsoft auth_time remain unverified. |
| Duplication and missing functionality | The two stores serve distinct retention needs. Profile, activity and progress sync implement different conflict policies. Reuse conflict handling and status reporting while retaining separate permissions. Award rules and power calculations already share local code. Full appearance sync and archive-only erasure are incomplete. Paid subscriptions were deliberately deferred. |

## Verification

270 tests passed with no skips in the selected suites. Chrome completed account connection and progress sync using a simulated rider. Additional local probes exercised the merge and restore functions. No live account changes, external emails or production uploads were made. Product code was unchanged.

Run the automated subset from the repository root with the following command. The custom Chrome and merge probes were separate from this count.

```sh
.venv/bin/pytest -q -rs tests/test_account*.py tests/test_motivation.py tests/test_online_activities.py tests/test_profile_sync.py tests/test_progress_sync.py tests/test_ride_uploads.py tests/test_training.py
```
