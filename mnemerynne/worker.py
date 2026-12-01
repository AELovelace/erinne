"""Ingestion worker: `mnemerynne worker`. Runs as its own process/systemd unit."""

from __future__ import annotations

import logging
import signal
import sqlite3
import time

from mnemerynne import (db, directory, editing, fs, health, hitlists, jobs, lumipet, m365, proposals, retention, share,
                        sharepoint, sync, tasklists_atera, tasklists_files, worklogs_files, worklogs_store)
from mnemerynne.clients.embed import Embedder
from mnemerynne.config import Settings
from mnemerynne.ingest import parts as upload_parts
from mnemerynne.ingest import pipeline
from mnemerynne.media import catalog

log = logging.getLogger("mnemerynne.worker")


def _mark_file(conn: sqlite3.Connection, file_id: int | None, **fields) -> None:
    if file_id is None:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE files SET {sets}, updated_at = datetime('now') WHERE id = ?", (*fields.values(), file_id))


def run_one(conn: sqlite3.Connection, settings: Settings, embedder: Embedder) -> bool:
    """Process one due job. Returns False when the queue had nothing due."""
    job = jobs.claim(conn)
    if job is None:
        return False
    try:
        if job["kind"] != "ingest":
            raise pipeline.IngestError(f"Unknown job kind '{job['kind']}'.")
        pipeline.process_file(conn, settings, embedder, job["file_id"])
    except pipeline.IngestError as exc:
        # The file itself is the problem; retrying won't help.
        log.warning("Job %s (file %s) failed: %s", job["id"], job["file_id"], exc)
        jobs.fail(conn, job, str(exc), max_attempts=0)
        _mark_file(conn, job["file_id"], status="failed", progress=None, error=str(exc))
    except Exception as exc:  # embedder down, disk full, ...: retry with backoff
        message = f"{type(exc).__name__}: {exc}"
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        retrying = jobs.fail(conn, job, message, settings.job_max_attempts)
        log.warning("Job %s (file %s) error%s: %s", job["id"], job["file_id"],
                    ", will retry" if retrying else ", giving up", message)
        if retrying:
            _mark_file(conn, job["file_id"], status="queued", progress=f"Retrying soon ({message})")
        else:
            _mark_file(conn, job["file_id"], status="failed", progress=None, error=message)
    else:
        jobs.complete(conn, job["id"])
    return True


def m365_sync(conn: sqlite3.Connection, settings: Settings) -> None:
    """Microsoft 365 housekeeping: Entra groups, then SharePoint libraries."""
    if not conn.execute("SELECT 1 FROM m365_tenants WHERE enabled = 1 LIMIT 1").fetchone():
        return
    for name, work in (("Entra group refresh", lambda: m365.refresh_groups(conn, settings)),
                       ("SharePoint sync", lambda: sharepoint.sync_all(conn, settings)),
                       ("SharePoint access cache cleanup", lambda: sharepoint.purge_access_cache(conn))):
        try:
            log.debug("%s: %s", name, work())
        except Exception:  # never let Microsoft stop ingestion
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            log.exception("%s failed", name)


def media_catalog(conn: sqlite3.Connection, settings: Settings) -> None:
    """After each share scan, with Media on: catalog what's new in Media (time-boxed, media/catalog.py)."""
    try:
        with db.table_connection(conn, "media", "media_items") as media_conn:   # media.db once moved there
            if media_conn is not None:
                catalog.run_pass(media_conn, settings, core=conn)
    except Exception:  # never let a bad file or ffprobe stop ingestion
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        log.exception("Media catalog pass failed")


def scan_asked(conn: sqlite3.Connection) -> bool:
    """Whether an admin pressed Rescan media since the last look. A busy database just waits for the next loop."""
    try:
        return catalog.take_scan_request(conn)
    except sqlite3.Error:
        log.warning("Couldn't check for a media rescan request.", exc_info=True)
        return False


def run(settings: Settings, *, once: bool = False, poll_seconds: float = 2.0) -> None:
    db.migrate_all(settings.db_path, settings.embed_dim)    # core and every feature file (one process at a time)
    conn = db.connect(settings.db_path)                      # after it: sees search.db and the other feature files
    embedder = Embedder(settings)
    stopping = False

    def _stop(signum, frame):
        nonlocal stopping
        stopping = True
        log.info("Stopping after the current job.")

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    rt = share.configure(settings, directory.from_settings(settings))
    sharepoint.configure(settings)
    if rt is not None:
        log.info("Share: %s (scanned every %d s).", rt.root, settings.share_scan_seconds)

    recovered = jobs.recover_stale(conn, settings.job_stale_minutes)
    if recovered:
        log.info("Requeued %d job(s) left running by a previous worker.", recovered)
    log.info("Worker ready (embedder %s).", settings.embed_url)
    health.beat(conn)                      # /healthz/full: the worker is alive (health.worker)
    last_beat = time.monotonic()
    last_recover = time.monotonic()
    last_purge = 0.0
    last_scan = 0.0
    last_m365 = 0.0
    last_pets, pet_cursor = 0.0, 0
    last_hitlists = 0.0
    last_atera = 0.0
    last_worklogs = 0.0
    try:
        while not stopping:
            did_work = run_one(conn, settings, embedder)
            if once and not did_work:
                break
            if not did_work:
                time.sleep(poll_seconds)
            if time.monotonic() - last_beat > health.HEARTBEAT_SECONDS:
                last_beat = time.monotonic()
                try:
                    health.beat(conn)
                except sqlite3.Error:      # a busy database never stops ingestion; the next beat tries again
                    log.warning("Couldn't record the worker's heartbeat.", exc_info=True)
            if rt is not None and (scan_asked(conn) or time.monotonic() - last_scan > settings.share_scan_seconds):
                try:
                    share.sync(conn, settings)
                except Exception:  # never let a bad scan stop ingestion
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    log.exception("Share scan failed")
                media_catalog(conn, settings)
                last_scan = time.monotonic()   # counted from the end, so a slow scan on a big share can't run back to back
            if time.monotonic() - last_m365 > settings.m365_sync_seconds:
                last_m365 = time.monotonic()
                m365_sync(conn, settings)
            if time.monotonic() - last_pets > 60:      # Lumi Pet reminders: a batch of pets a minute (lumipet.sweep)
                last_pets = time.monotonic()
                try:
                    contact = settings.public_url if settings.public_url.startswith("https://") else "mailto:push@mnemerynne.invalid"
                    with db.table_connection(conn, "games", "lumi_pets") as games:   # games.db, once moved there
                        if games is not None:
                            pet_cursor = lumipet.sweep(games, settings.data_dir, contact, pet_cursor)
                except Exception:  # never let a reminder stop ingestion
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    log.exception("Lumi Pet reminders failed")
            if time.monotonic() - last_hitlists > 60:  # hit lists: the day's open rows carry over at 22:30 PT
                last_hitlists = time.monotonic()
                try:
                    with db.table_connection(conn, "tasks", "hit_lists") as tasks:
                        if tasks is not None:
                            carried = hitlists.sweep(tasks)
                            for hit_id in carried:          # both days' files: today's ↪ marks, tomorrow's rows
                                tasklists_files.carried_files(conn, settings, tasks, hit_id)
                            exported = tasklists_files.export_all(conn, settings, tasks)   # after 23:00 PT, once
                            if exported:
                                log.info("Exported %d task list(s) for tonight's snapshot.", exported)
                            if carried:
                                log.info("Carried hit lists over to the next day: %s.",
                                         ", ".join(f"#{k} ({n} rows)" for k, n in carried.items()))
                except Exception:  # never let a carry-over stop ingestion
                    log.exception("Hit list carry-over failed")
            if time.monotonic() - last_worklogs > worklogs_files.SWEEP_SECONDS:   # work logs → their live files (MN-26)
                last_worklogs = time.monotonic()
                try:
                    with db.table_connection(conn, "tasks", "log_books") as tasks:
                        if tasks is not None:
                            ticked = worklogs_store.log_ticks(tasks)   # ticked tasks → ☑️ Completed tasks, once each
                            if ticked["logged"] or ticked["struck"]:
                                log.info("Work logs: %d ticked task(s) logged, %d struck.", ticked["logged"],
                                         ticked["struck"])
                            written = worklogs_files.sweep(conn, settings, tasks)   # batched writes, today's To do
                            if written:
                                log.info("Wrote %d work log file(s) through.", written)
                except Exception:  # never let a log write stop ingestion
                    log.exception("Work log write-through failed")
            if time.monotonic() - last_atera > 180:     # task lists → Atera tickets, both ways (MN-25 §3.9)
                last_atera = time.monotonic()
                try:
                    with db.table_connection(conn, "tasks", "atera_outbox") as tasks:
                        if tasks is not None:
                            synced = tasklists_atera.sync(conn, settings, tasks)
                            if synced.get("errors"):
                                log.warning("Atera sync: %s", "; ".join(str(e) for e in synced["errors"][:5]))
                except Exception:  # never let the sync stop ingestion
                    log.exception("Atera sync failed")
            if time.monotonic() - last_recover > 300:
                jobs.recover_stale(conn, settings.job_stale_minutes)
                last_recover = time.monotonic()
            if time.monotonic() - last_purge > 3600:
                last_purge = time.monotonic()
                try:
                    removed = fs.purge_expired(conn, settings, settings.trash_days)
                    if removed:
                        log.info("Emptied %d recycle-bin item(s) older than %d days.", removed, settings.trash_days)
                except Exception:  # never let housekeeping stop ingestion
                    log.exception("Recycle bin cleanup failed")
                try:
                    dropped = editing.purge_versions(conn, settings)
                    if dropped:
                        log.info("Dropped %d earlier file version(s) past their keep date.", dropped)
                except Exception:
                    log.exception("File version cleanup failed")
                try:
                    swept = sync.sweep_uploads(conn, settings)
                    if swept:
                        log.info("Dropped %d backup upload(s) nobody finished.", swept)
                except Exception:
                    log.exception("Backup upload cleanup failed")
                try:
                    swept = upload_parts.sweep(conn, settings)      # Files' uploads in parts nobody finished
                    if swept:
                        log.info("Dropped %d upload(s) in parts nobody finished.", swept)
                except Exception:
                    log.exception("Upload-in-parts cleanup failed")
                try:
                    expired = proposals.purge(conn, settings)
                    if expired:
                        log.info("Expired %d change(s) Erynne proposed that nobody applied.", expired)
                except Exception:
                    log.exception("Proposal cleanup failed")
                try:
                    purged = retention.purge(conn, settings)
                    if purged:
                        log.info("Deleted log rows past their keep date: %s.",
                                 ", ".join(f"{n} from {table}" for table, n in purged.items()))
                except Exception:
                    log.exception("Log cleanup failed")
                try:
                    conn.execute("PRAGMA optimize")    # refreshes the statistics SQLite plans its queries with
                except sqlite3.Error:
                    log.warning("Couldn't refresh the database's statistics.", exc_info=True)
    finally:
        embedder.close()
        conn.close()
