# Storage retention, 24 Dec 2026

Supersedes "Ledger never deleted" in ROLLING_WINDOW_2026-11-07.md. Approved by Kiran on 24 Dec 2026.

## Measured
The collectors stop at 476 MB; the database had grown from 318 MB (9 Dec) to 420 MB.
- `universe_membership` was last pruned on 24 Nov: the rule kept a whole day's list (about 2,780 rows) while any scan row of that day existed, and 40 to 80 Stage-2 rows a day are kept for good.
- `evidence_ledger_events` was 153 MB, about 2 MB more each trading day, never pruned, and last copied to Drive on 9 Nov.

## Rules now
1. **Daily stock lists**: older than 14 days, the row goes once no stored scan row of that day *and that stock* remains.
2. **Evidence ledger**: an event goes when it is older than 60 days, was recorded before the day before the oldest stored scan day, is a one-event record (`LEDGER_PRUNABLE_EVENTS`), and is alone in its chain. Labels, reports and the registered forward tests read the events of stored scans, so those stay. Without a stored scan nothing goes. Feature definitions and feature-quality chains stay.
3. The nightly run first copies every closed ledger day to Drive, then prunes, ledger last. As for every table: restore proof, upload, byte check, custody check, then the delete, whose conditions the database checks again row by row (`guard_canonical_archive_delete`, `guard_ledger_archive_delete`).
4. Nobody else can delete ledger events, and nobody can change one.

## Order of release
Apply `sql/storage_retention_2026-12-24.sql` together with the merge: the old job refuses to run while its role may delete ledger events, the new one refuses until it may. Every run of `scheduled_collector.py --migrate` (only when someone ticks `apply_migrations` in the collector workflow; scheduled runs skip it) puts the old trigger back. That is the safe side: nothing can be deleted, and the nightly run stops with `ARCHIVE_LEDGER_DELETE_GUARD_REQUIRED` and a phone alert. **After each migrate, apply the script again.**

## Effects to know
- Decision counts on the main page's evidence panel fall by the decisions that were pruned; none of them had an outcome.
- Events since 11 Nov 2026 stay while the Stage-2 rows of those days are stored, so the ledger still grows by about 2 MB a trading day. The next step is a smaller scan event, or releasing days after the registered tests are done.
- Freed pages return to the disk only with `VACUUM FULL`.

## 25 December 2026: the nightly copy reads only new ledger days

The export started at the first ledger event every night and read the whole ledger (about 270 MB as text) from the
database, only to pass over pages already on Drive. That was the biggest repeated read of the hosted plan's 5 GB monthly
transfer. It now starts behind the last exported event, taken from the newest exported file on Drive
(`archive_maintenance.last_exported`). Batches made by pruning are passed over. With no exported file found it starts at
the first event, as before. The restore proof, the retention periods and the deletion guards are unchanged.

## 31 December 2026: a library update no longer makes old copies look damaged

pyarrow 26.0.1 writes the same rows as other bytes than 24.0.0 did. A batch copied to Drive by the old version and pruned
after the update was compared with a file written now, and refused (`ARCHIVE_CHECKSUM_MISMATCH`, 30 and 31 December; no
row was lost, the ledger's old events only stayed). A batch that is already in the catalog is now read back and held to
the checksum recorded when it was stored (`archive_maintenance.stored_copy`), its rows must be exactly the selected ones,
and nothing is uploaded again. The restore proof, the custody check and the deletion guards are unchanged. A file on
Drive that no record vouches for (a run that died between upload and record) is still refused after a library update.
