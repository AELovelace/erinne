"""Command-line administration: `mnemerynne <command>` or `python -m mnemerynne <command>`.

Passwords are prompted for (or read from stdin with --password-stdin), never
taken as arguments, so they stay out of shell history and process lists.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import sys

from mnemerynne import db, permissions, users
from mnemerynne.config import get_settings

# How long `serve` lets open requests finish when stopped; mnemerynne-web's
# TimeoutStopSec leaves room for it.
SHUTDOWN_GRACE_SECONDS = 10


def _connect():
    from mnemerynne import directory, share

    settings = get_settings()
    db.migrate_all(settings.db_path, settings.embed_dim)     # core, every feature file, and their tables
    conn = db.connect(settings.db_path)
    share.configure(settings, directory.from_settings(settings))
    return conn


def _read_password(args: argparse.Namespace) -> str:
    if args.password_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords do not match.")
    return first


def cmd_init_db(args):
    conn = _connect()
    print(f"Database ready at {get_settings().db_path} (schema v{db.schema_version(conn)}).")


def cmd_check_orphans(args):
    """Delete feature rows (games, rooms, ...) whose user or file is gone from core (db.sweep_orphans)."""
    _connect()
    swept = db.sweep_orphans(get_settings().db_path)
    if not swept:
        print("Nothing to remove: every feature row's user and file still exists.")
    for where, count in swept.items():
        print(f"Removed {count} row(s) from {where}.")


def cmd_tasklists_move(args):
    """The one-shot move of task lists and hit lists into tasks.db (tasklists_move; docs/plans/tasklists.md §2.5)."""
    from mnemerynne import tasklists_move, users

    conn = _connect()
    user = users.get_user(conn, args.user)
    if user is None:
        raise SystemExit(f"No user {args.user!r}.")
    report = tasklists_move.move(conn, get_settings(), list_files=args.list or [], hit_list_files=args.hit_list or [],
                                 user_id=user["id"], dry_run=args.dry_run)
    print(("DRY RUN (nothing changed): " if args.dry_run else "") + "\n".join(report.lines()))
    if report.failed:
        raise SystemExit(1)


def cmd_worklogs_move(args):
    """The one-shot move of the work logs into tasks.db (worklogs_move; docs/plans/worklogs.md §5, MN-26)."""
    from mnemerynne import users, worklogs_move

    conn = _connect()
    user = users.get_user(conn, args.user)
    if user is None:
        raise SystemExit(f"No user {args.user!r}.")
    files = list(args.file or []) + worklogs_move.files_in(conn, args.folder or [])   # named files + whole folders
    report = worklogs_move.move(conn, get_settings(), file_ids=files, user_id=user["id"], dry_run=args.dry_run,
                                prefixes=worklogs_move.parse_prefixes(args.prefix), daily_file=args.daily)
    print(("DRY RUN (nothing changed): " if args.dry_run else "") + "\n".join(report.lines()))
    if report.failed or any(not a["same"] for a in report.audit):
        raise SystemExit(1)


def cmd_worklogs_repair(args):
    """Fix what the first work-log import read in (worklogs_repair, MN-26 feedback): split-off "Tested"/"Next"
    entries folded back, times only from headings, who as a name, "mine", the text's leading dash, tested.
    Every log's text stays byte for byte the same, or that log is left alone."""
    import sqlite3
    from mnemerynne import worklogs_files, worklogs_repair, worklogs_store as L

    settings = get_settings()
    live = db.connect_feature(settings.db_path, L.FEATURE)
    tconn = live
    if args.dry_run:                                                    # a copy in memory: nothing real changes
        tconn = sqlite3.connect(":memory:", isolation_level=None)
        tconn.row_factory = sqlite3.Row
        live.backup(tconn)
        tconn.execute("PRAGMA foreign_keys = ON")                     # like the live database
    report = worklogs_repair.repair(tconn, book_ids=args.book or None)
    print(("DRY RUN (nothing changed): " if args.dry_run else "") + "\n".join(report.lines()))
    live.close()
    if report.failed:
        raise SystemExit(1)


def cmd_tasklists_tidy(args):
    """The one-shot tidy of the lists' holdovers (tasklists_tidy): done items into ✅ Done, Change logs and the old
    CHANGELOG files into history, COMPLETE files into ✅ Done, stubs out; --retire makes the old files read-only."""
    import sqlite3
    from pathlib import Path
    from mnemerynne import tasklists_files, tasklists_store as S, tasklists_tidy
    from mnemerynne.ingest import store

    settings = get_settings()
    conn = _connect()
    user = users.get_user(conn, args.user)
    if user is None:
        raise SystemExit(f"No user {args.user!r}.")
    live = db.connect_feature(settings.db_path, S.FEATURE)
    tconn = live
    if args.dry_run:                                                    # a copy in memory: nothing real changes
        tconn = sqlite3.connect(":memory:", isolation_level=None)
        tconn.row_factory = sqlite3.Row
        live.backup(tconn)
    archives = {}                                                       # prefix -> (COMPLETE file, CHANGELOG file)
    for spec in args.archive or []:
        prefix, complete_id, changelog_id = spec.split(":")
        archives[prefix] = (int(complete_id), int(changelog_id))

    def text_of(file_id):
        row = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
        if row is None:
            raise SystemExit(f"No file {file_id}.")
        return row, store.content_path(conn, settings, file_id).read_bytes().decode("utf-8")

    lists = tconn.execute("SELECT * FROM task_lists WHERE kind = 'list' ORDER BY id").fetchall()
    if args.list:
        lists = [r for r in lists if r["prefix"] in args.list]
    out = Path(args.out) if args.out else None
    for lst in lists:
        before = S.export(tconn, lst["id"])
        complete = changelog = None
        if lst["prefix"] in archives:
            complete, changelog = (text_of(i) for i in archives[lst["prefix"]])
        report = tasklists_tidy.tidy(
            tconn, lst["id"], complete_text=complete[1] if complete else None,
            changelog_text=changelog[1] if changelog else None,
            complete_name=complete[0]["display_name"] if complete else "COMPLETE file",
            changelog_name=changelog[0]["display_name"] if changelog else "CHANGELOG file")
        print(report.line())
        after = S.export(tconn, lst["id"])
        if out is not None:                                             # before/after copies to compare
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{lst['prefix']}.before.md").write_text(before, encoding="utf-8")
            (out / f"{lst['prefix']}.after.md").write_text(after, encoding="utf-8")
        if not args.dry_run and after != before:
            tasklists_files.write_list(conn, settings, tconn, lst["id"], actor_id=user["id"],
                                       summary="tidied (done items into ✅ Done, history kept, stubs out)")
        if args.retire and complete:
            for (row, _), kind in ((complete, "complete"), (changelog, "changelog")):
                done = tasklists_tidy.retire(tconn, lst["id"], row, kind, user["id"])
                print(f"    {row['display_name']} ({row['id']}): " + ("now read-only" if done else "already read-only"))
    if args.dry_run:
        print("DRY RUN: nothing changed (a copy of tasks.db was tidied in memory).")
    live.close()


def cmd_move_back(args):
    """A phase's tables back into core for the code before it (db.move_back): the B-to-A step of an A/B test."""
    from mnemerynne import backup
    running = backup.running_services()
    if running:
        raise SystemExit(f"Stop the services first ({', '.join(running)}): the files can't change under them.")
    copied = db.move_back(get_settings().db_path, args.feature)      # no migrate first: the files stay as they are
    if not copied:
        print(f"Nothing to move back: there is no {args.feature}.db, or it has none of its tables.")
        return
    for table, count in copied.items():
        print(f"{table}: {count} row(s) back in core.")
    print(f"{args.feature}.db is set aside as {args.feature}.moved-back-<time>.db. "
          "Now put the code from before this phase back, and start the services.")


def cmd_create_user(args):
    conn = _connect()
    users.create_user(conn, args.username, _read_password(args), role=args.role)
    print(f"Created {args.role} '{args.username.lower()}' with a private inbox.")


def cmd_reset_password(args):
    conn = _connect()
    if not users.set_password(conn, args.username, _read_password(args)):
        raise SystemExit(f"No user '{args.username}'.")
    print(f"Password updated for '{args.username.lower()}'.")


def cmd_set_role(args):
    conn = _connect()
    if not users.set_role(conn, args.username, args.role):
        raise SystemExit(f"No user '{args.username}'.")
    print(f"'{args.username.lower()}' is now {args.role}.")


def cmd_list_users(args):
    conn = _connect()
    for u in users.list_users(conn):
        state = "" if u["active"] else "  (disabled)"
        print(f"{u['username']:<30} {u['role']}{state}")


def cmd_share_init(args):
    """Prepare the SMB share: the marker that says it is mounted, the Users
    folder and the trash, and folders for inboxes that are still empty."""
    from mnemerynne import share

    settings = get_settings()
    conn = _connect()
    rt = share.current()
    if rt is None:
        raise SystemExit("Set MNEMERYNNE_SHARE_ROOT (e.g. /srv/storage/share) first.")
    if not rt.root.is_dir():
        raise SystemExit(f"{rt.root} doesn't exist (is the storage mounted?).")
    try:
        (rt.root / share.MARKER).touch()
        share.make_dir(rt.root / settings.users_folder)
        share.make_dir(rt.trash)
    except (OSError, share.ShareError) as exc:
        raise SystemExit(f"Can't write to the share as this user: {exc}\n"
                         "Give the service user access first (see deploy/linux/README.md, section 5d).")
    print(f"Share ready at {rt.root} (trash: {rt.trash}).")
    attached, waiting = 0, []
    for row in conn.execute("SELECT c.id, u.username, u.ad_account, "
                            "(SELECT count(*) FROM files f WHERE f.collection_id = c.id) AS files "
                            "FROM collections c JOIN users u ON u.id = c.owner_user_id "
                            "WHERE c.kind = 'private' AND c.share_path IS NULL").fetchall():
        if row["files"]:
            waiting.append(f"{row['username']}'s inbox ({row['files']} files)")
            continue
        share.attach_inbox(conn, row["id"], row["username"], row["ad_account"])
        attached += 1
    for row in conn.execute("SELECT c.name, (SELECT count(*) FROM files f WHERE f.collection_id = c.id) AS files "
                            "FROM collections c WHERE c.kind = 'library' AND c.share_path IS NULL").fetchall():
        waiting.append(f"library {row['name']} ({row['files']} files)")
    print(f"{attached} empty inbox(es) now live in {settings.users_folder}/ on the share.")
    if waiting:
        print("Still stored inside Mnemerynne (not on the share yet):")
        for line in waiting:
            print(f"  {line}")


def cmd_share_export(args):
    """Move inboxes and libraries stored inside Mnemerynne onto the share."""
    from mnemerynne import share

    conn = _connect()
    rt = share.current()
    if rt is None:
        raise SystemExit("The share isn't configured (MNEMERYNNE_SHARE_ROOT).")
    if not share.mounted(rt):
        raise SystemExit(f"The share isn't mounted (no {rt.root / share.MARKER}); run share-init first.")
    rows = conn.execute("SELECT c.id, c.kind, c.name, u.username FROM collections c "
                        "LEFT JOIN users u ON u.id = c.owner_user_id WHERE c.share_path IS NULL "
                        "ORDER BY c.kind = 'library', c.name COLLATE NOCASE").fetchall()
    wanted_libs = {n.lower() for n in args.library}
    wanted_users = {n.lower() for n in args.user}
    targets = [r for r in rows if args.all or (r["kind"] == "library" and r["name"].lower() in wanted_libs)
               or (r["kind"] == "private" and (r["username"] or "").lower() in wanted_users)]
    unknown = (wanted_libs - {r["name"].lower() for r in rows if r["kind"] == "library"}) | \
              (wanted_users - {(r["username"] or "").lower() for r in rows if r["kind"] == "private"})
    if unknown:
        raise SystemExit(f"Not found, or already on the share: {', '.join(sorted(unknown))}")
    if not targets:
        raise SystemExit("Nothing to export. Name --library/--user, or use --all.")
    failed = False
    for r in targets:
        label = f"library {r['name']}" if r["kind"] == "library" else f"{r['username']}'s inbox"
        try:
            result = share.export(conn, r["id"], dry_run=args.dry_run)
        except share.ShareError as exc:
            print(f"✗ {label}: {exc} (nothing changed)")
            failed = True
            continue
        if result.problem:
            print(f"✗ {label}: {result.problem}")
            failed = True
            continue
        verb = "would move" if args.dry_run else "moved"
        print(f"✓ {label}: {verb} {result.files} file(s), {result.folders} folder(s), "
              f"{result.bytes / 1_048_576:.1f} MB to {rt.root / result.share_path}")
        for line in result.renamed:
            print(f"    {'would rename' if args.dry_run else 'renamed'} {line} (not allowed in Windows)")
        if r["kind"] == "library" and not args.dry_run:
            print("    Access now follows the folder's permissions on the share; Mnemerynne's grants no longer "
                  "apply. Check them in Windows (Properties → Security).")
    if failed:
        raise SystemExit(1)


def cmd_share_scan(args):
    from mnemerynne import share

    conn = _connect()
    if share.current() is None:
        raise SystemExit("The share isn't configured (MNEMERYNNE_SHARE_ROOT).")
    stats = share.sync(conn)
    print(f"{stats.libraries} library change(s), {stats.added} file(s) added, {stats.changed} changed, "
          f"{stats.moved} moved, {stats.removed} removed; folders: {stats.folders_added} added, "
          f"{stats.folders_removed} removed.")
    for line in stats.skipped:
        print(f"  skipped: {line}")


def cmd_delete_user(args):
    conn = _connect()
    if users.get_user(conn, args.username) is None:
        raise SystemExit(f"No user '{args.username}'.")
    if not args.yes:
        answer = input(f"Delete '{args.username.lower()}', their inbox and its files, conversations and "
                       f"Claude tokens? Type the username to confirm: ")
        if answer.strip().lower() != args.username.strip().lower():
            raise SystemExit("Not deleted.")
    from mnemerynne import share

    inbox = conn.execute("SELECT c.id, c.share_path FROM collections c JOIN users u ON u.id = c.owner_user_id "
                         "WHERE c.kind = 'private' AND u.username = ? COLLATE NOCASE",
                         (args.username.strip(),)).fetchone()
    rt = share.current()
    if inbox and inbox["share_path"] and rt is not None and (rt.root / inbox["share_path"]).exists():
        # Off the share (nobody else may inherit it), but kept for an admin.
        keep = rt.trash / share.trash_name("inbox", inbox["id"], args.username.lower())
        share.rename(rt.root / inbox["share_path"], keep)
        print(f"Moved their inbox folder to {keep}.")
    users.delete_user(conn, args.username)  # also their memories and conversation history
    print(f"Deleted '{args.username.lower()}'.")


def cmd_create_library(args):
    conn = _connect()
    lib_id = permissions.create_library(conn, args.name)
    print(f"Created library '{args.name}' (id {lib_id}).")


def cmd_grant(args):
    conn = _connect()
    lib = permissions.get_library(conn, args.library)
    user = users.get_user(conn, args.username)
    if lib is None or user is None:
        raise SystemExit("Unknown library or user.")
    permissions.grant_user(conn, lib["id"], user["id"], can_write=args.write)
    print(f"Granted '{user['username']}' {'read/write' if args.write else 'read'} access to '{lib['name']}'.")


def cmd_revoke_tokens(args):
    from mnemerynne import api_tokens

    conn = _connect()
    user = users.get_user(conn, args.username)
    if user is None:
        raise SystemExit("Unknown user.")
    count = api_tokens.revoke_all(conn, user["id"])
    print(f"Revoked {count} Claude token(s) for '{user['username']}'.")


def cmd_worker(args):
    from mnemerynne import worker

    worker.run(get_settings(), once=args.once)


def cmd_import(args):
    from pathlib import Path

    conn = _connect()
    settings = get_settings()
    if args.library:
        target = permissions.get_library(conn, args.library)
        if target is None:
            raise SystemExit(f"No library '{args.library}' (create it with create-library).")
        collection_id, owner = target["id"], None
    else:
        user = users.get_user(conn, args.user)
        if user is None:
            raise SystemExit(f"No user '{args.user}'.")
        collection_id, owner = permissions.private_collection_id(conn, user["id"]), user["id"]
    import_folder(conn, settings, Path(args.path), collection_id, owner, flat=args.flat)
    print("Queued; run `mnemerynne worker` (or the mnemerynne-worker service) to process them.")


_JUNK_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}


def import_folder(conn, settings, folder, collection_id, owner, *, flat: bool = False) -> tuple[int, int, int]:
    """Add every file under `folder`, keeping its subfolders (unless `flat`).

    PDF, Markdown and text files are queued for indexing; anything else is
    stored as not searchable. Returns (added, existing, rejected).
    """
    from mnemerynne import fs
    from mnemerynne.ingest import store

    added = existing = rejected = 0
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        if path.name.lower() in _JUNK_FILES or path.name.startswith(("~$", ".")):
            continue
        parts = [] if flat else list(path.relative_to(folder).parent.parts)
        try:
            _, created = store.add_path(conn, settings, path, collection_id, owner, folder_parts=parts)
        except (store.UploadError, fs.FsError) as exc:
            rejected += 1
            print(f"  rejected {path.name}: {exc}")
            continue
        added += created
        existing += not created
        print(f"  {'added' if created else 'already there'}: {path.relative_to(folder)}")
    print(f"{added} added, {existing} already present, {rejected} rejected.")
    return added, existing, rejected


def cmd_purge_trash(args):
    from mnemerynne import fs

    conn = _connect()
    settings = get_settings()
    days = settings.trash_days if args.days is None else args.days
    removed = fs.purge_expired(conn, settings, days)
    print(f"Deleted {removed} item(s) that were in a recycle bin for more than {days} day(s).")


def cmd_sync_status(args):
    """Desktop backup: whether it's on and for whom, and every backed-up folder (or one person's)."""
    from mnemerynne import sync

    conn = _connect()
    cfg = sync.load_settings(conn)
    print(f"Backups are {'on' if cfg['enabled'] else 'off'}; group: {cfg['group'] or '(none)'}; "
          f"backup address: {get_settings().backup_url or '(the main address)'}.")
    rows = [r for r in sync.all_roots(conn) if not args.user or r["username"].lower() == args.user.lower()]
    if not rows:
        print("No backed-up folders" + (f" for {args.user}." if args.user else "."))
    for r in rows:
        state = "" if r["present"] else " (deleted on the NAS)"
        print(f"{r['username']}: {r['computer']}\\{r['label']}{state}: {r['files']} files, "
              f"{r['bytes'] / 1024 ** 3:.2f} GB, searchable {'on' if r['searchable'] else 'off'}, "
              f"last sync {r['last_sync'] or 'never'}")


def cmd_reclassify(args):
    from mnemerynne.ingest import store

    queued = store.reclassify(_connect(), get_settings())
    for name in queued:
        print(f"  queued: {name}")
    print(f"{len(queued)} file(s) that were stored only are now being made searchable.")


def cmd_reindex(args):
    from mnemerynne import jobs

    conn = _connect()
    where, params = ("WHERE id = ?", (args.file,)) if args.file else ("", ())
    ids = [r[0] for r in conn.execute(f"SELECT id FROM files {where}", params)]
    with db.transaction(conn):
        if args.reextract:
            # Drop cached text so extraction (and OCR) runs again with current code.
            conn.execute(f"DELETE FROM blob_units WHERE sha256 IN (SELECT blob_sha256 FROM files {where})", params)
        for file_id in ids:
            conn.execute("UPDATE files SET status = 'queued', progress = NULL, error = NULL WHERE id = ?", (file_id,))
            jobs.enqueue(conn, "ingest", file_id)
    print(f"Queued {len(ids)} file(s) for re-chunking and re-embedding.")


def cmd_reembed(args):
    from mnemerynne.clients.embed import Embedder
    from mnemerynne.ingest.reembed import reembed_all

    settings = get_settings()
    conn = db.connect(settings.db_path)
    db.migrate(conn, settings.embed_dim, ensure_vectors=False)
    print(f"Rebuilding all vectors with {settings.embed_model} ({settings.embed_dim}-dim) "
          f"from {settings.embed_url}. Search returns fewer results until this finishes.")
    embedder = Embedder(settings)
    try:
        count = reembed_all(conn, settings, embedder)
    finally:
        embedder.close()
    print(f"Done: {count} vectors.")


def cmd_draft_gold(args):
    import asyncio
    from pathlib import Path

    from mnemerynne.clients.llm import LLM
    from mnemerynne.evaluation import dump_gold
    from mnemerynne.evaluation.draft import draft

    settings = get_settings()
    conn = _connect()
    out = Path(args.out)
    if out.exists() and not args.force:
        raise SystemExit(f"{out} exists; pass --force to overwrite (it may hold verified items).")

    async def run():
        from mnemerynne.teacher import allowed_collections
        llm = LLM.teacher(settings, base_url=args.teacher_url)
        allowed = allowed_collections(conn, settings, llm) if llm.is_remote else None
        try:
            return await draft(conn, llm, teacher_allowed=allowed, n_answerable=args.n, n_offtopic=args.offtopic,
                               n_scope=args.scope, as_user=args.as_user, outsider=args.outsider or None)
        finally:
            await llm.aclose()

    items = asyncio.run(run())
    dump_gold(items, out)
    counts = {}
    for i in items:
        key = ("answerable" if i.answerable else "unanswerable") + "/" + i.split
        counts[key] = counts.get(key, 0) + 1
    print(f"Wrote {len(items)} draft items to {out}: {counts}. Review them and set \"verified\": true.")


def cmd_eval_retrieval(args):
    import json
    import time
    from pathlib import Path

    from mnemerynne.clients.embed import Embedder
    from mnemerynne.clients.rerank import Reranker
    from mnemerynne.evaluation import load_gold
    from mnemerynne.evaluation.retrieval_eval import evaluate

    settings = get_settings()
    if args.no_gate:
        settings.vector_max_distance = settings.vector_max_distance_no_keywords = 99.0
    conn = _connect()
    items = load_gold([Path(p) for p in args.gold], split=args.split, verified_only=args.verified_only)
    embedder = Embedder(settings)
    reranker = Reranker(args.rerank_url) if args.rerank_url else None
    try:
        report = evaluate(conn, settings, embedder, items, reranker)
    finally:
        embedder.close()
    report["config"] = {"embed_model": settings.embed_model, "rerank": args.rerank_url or None,
                        "vector_max_distance": settings.vector_max_distance, "split": args.split}
    for key, value in report["summary"].items():
        print(f"{key:>28}: {value}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Report: {out}")


def cmd_eval_answers(args):
    import asyncio
    from pathlib import Path

    from mnemerynne.answer import PROMPT_VERSION
    from mnemerynne.clients.embed import Embedder
    from mnemerynne.clients.llm import LLM
    from mnemerynne.clients.rerank import Reranker
    from mnemerynne.evaluation import load_gold
    from mnemerynne.evaluation.answer_eval import evaluate_answers

    settings = get_settings()
    conn = _connect()
    items = load_gold([Path(p) for p in args.gold], split=args.split, verified_only=args.verified_only)
    if args.limit:
        items = items[: args.limit]
    if args.agent:
        _write_report(args, _eval_answers_agent(args, settings, conn, items))
        return

    async def run():
        restrict = None
        if args.generator_openai:
            # The remote API under test: teacher settings (key/model), and only the
            # allowed libraries' text may appear in its prompts.
            from mnemerynne.teacher import allowed_collections
            settings.teacher_flavor = "openai"
            if args.generator_model:
                settings.teacher_model = args.generator_model
            generator = LLM.teacher(settings)
            restrict = allowed_collections(conn, settings, generator)
        else:
            generator = LLM(args.generator or settings.llm_url, timeout=settings.llm_timeout,
                            reasoning_tokens=settings.llm_reasoning_tokens)  # as in production
        judge = None if args.no_judge else LLM(args.judge or settings.llm_url, timeout=settings.llm_timeout)
        embedder = Embedder(settings)
        reranker = Reranker(args.rerank_url) if args.rerank_url else None
        try:
            return await evaluate_answers(conn, settings, embedder, generator, judge, items, reranker,
                                          restrict_to=restrict)
        finally:
            embedder.close()
            await generator.aclose()
            if judge:
                await judge.aclose()

    report = asyncio.run(run())
    report["config"] = {"generator": args.generator or settings.llm_url, "label": args.label,
                        "prompt_version": PROMPT_VERSION, "split": args.split, "rerank": args.rerank_url or None}
    _write_report(args, report)


def _write_report(args, report: dict) -> None:
    import json
    from pathlib import Path

    for key, value in report["summary"].items():
        print(f"{key:>28}: {value}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Report: {out}")


def _eval_answers_agent(args, settings, conn, items) -> dict:
    """eval-answers --agent: each question through the chat agent, as --as (or each item's as_user),
    with the web app's model path: the balancer nodes, then MNEMERYNNE_LLM_URL (or --agent-url alone)."""
    import asyncio

    from mnemerynne import balancer as balancer_mod
    from mnemerynne import directory, sharepoint
    from mnemerynne.clients.embed import Embedder
    from mnemerynne.clients.llm import LLM
    from mnemerynne.evaluation.agent_eval import PROMPT_VERSION, ReadOnlyAgent, evaluate_agent

    if args.as_user and users.get_user(conn, args.as_user) is None:
        raise SystemExit(f"No user '{args.as_user}'.")
    if args.agent_url:
        settings.llm_url = args.agent_url
    sharepoint.configure(settings)
    cfg = balancer_mod.load_config(conn)
    nodes = [] if args.agent_url else cfg["nodes"]

    async def run():
        balancer = balancer_mod.Balancer()
        balancer.configure(nodes, balancer_mod.api_key(settings, cfg))
        poller = None
        if nodes:
            await balancer.poll_once()   # which nodes are ready before the first question
            poller = asyncio.create_task(balancer.run())
        embedder = Embedder(settings)
        the_directory = directory.from_settings(settings)
        agent = ReadOnlyAgent(settings, lambda: embedder, lambda: the_directory, balancer=balancer)
        judge = None if args.no_judge else LLM(args.judge or settings.llm_url, timeout=settings.llm_timeout)
        try:
            return await evaluate_agent(conn, agent, judge, items, args.as_user)
        finally:
            if poller:
                poller.cancel()
            await agent.aclose()
            await balancer.aclose()
            embedder.close()
            if judge:
                await judge.aclose()

    report = asyncio.run(run())
    report["config"] = {"generator": args.agent_url or (f"{len(nodes)} balancer node(s), then {settings.llm_url}"
                                                        if nodes else settings.llm_url),
                        "path": "agent", "as": args.as_user or "each item's as_user", "label": args.label,
                        "prompt_version": PROMPT_VERSION, "split": args.split}
    return report


def cmd_backup(args):
    from pathlib import Path

    from mnemerynne.backup import BackupError, backup

    settings = get_settings()
    try:
        result = backup(settings, Path(args.dest) if args.dest else settings.backup_dir, keep=args.keep)
    except BackupError as exc:
        raise SystemExit(f"Not backed up: {exc}") from exc
    print(f"Snapshot {result['snapshot']}; {result['blobs_copied']} new file(s) copied; "
          f"pruned {len(result['pruned'])} old snapshot(s); kept {', '.join(result['config']) or 'no settings files'}.")
    for warning in result["warnings"]:
        print(f"Warning: {warning}")


def cmd_restore(args):
    from pathlib import Path

    from mnemerynne.backup import RestoreError, restore, snapshots

    settings = get_settings()
    source = Path(args.source) if args.source else settings.backup_dir
    if args.list:
        print("\n".join(snapshots(source)) or f"No snapshots in {source / 'db'}.")
        return
    try:
        result = restore(settings, source, args.date, force=args.force)
    except RestoreError as exc:
        raise SystemExit(f"Not restored: {exc}") from exc
    print(f"Restored the {result['date']} snapshot to {result['database']}; "
          f"{result['blobs_copied']} file(s) copied back.")
    if result["moved_aside"]:
        print(f"The database it replaced is in {result['moved_aside']}.")
    if result["files"]:
        print(f"Also restored: {', '.join(result['files'])}.")
    if result["missing_blobs"]:
        print(f"Warning: {result['missing_blobs']} file(s) in the database have no bytes in the backup; "
              f"they will fail to open. Check {source / 'blobs'}.")
    env = result["env_backup"]
    if result["secret_key"] == "matches":
        print("The secret key matches this backup: stored credentials will work.")
    elif env:
        print(f"The secret key in use differs from the one this backup was made with, so stored API "
              f"credentials and Microsoft 365 links won't decrypt. If this box lost its settings, put "
              f"the backed-up file back:\n"
              f"  sudo install -o root -g mnemerynne -m 640 {env} /etc/mnemerynne/mnemerynne.env")
    else:
        print("This backup has no settings file. Stored credentials only work with the secret key the "
              "backup was made with (MNEMERYNNE_SECRET_KEY): use your off-box copy.")
    print("Then start the services: sudo systemctl start mnemerynne-web mnemerynne-worker")


def cmd_forget_memories(args):
    settings = get_settings()
    conn = _connect()
    user = users.get_user(conn, args.username)
    if user is None:
        raise SystemExit(f"No user '{args.username}'.")
    count = users.forget_memories(settings.db_path, user["id"])
    print(f"Forgot {count} memory item(s) for '{user['username']}'.")


def run_migrate_microjames(argv: list[str]) -> None:
    """`mnemerynne migrate-microjames ...`: everything after the command goes to the script."""
    import importlib.util
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parent.parent / "scripts" / "migrate_microjames.py"
    spec = importlib.util.spec_from_file_location("migrate_microjames", script)
    module = importlib.util.module_from_spec(spec)
    sys.modules["migrate_microjames"] = module
    spec.loader.exec_module(module)
    sys.argv = ["mnemerynne migrate-microjames", *argv]
    module.main()


def cmd_gen_sft(args):
    import asyncio
    from pathlib import Path

    from mnemerynne.clients.embed import Embedder
    from mnemerynne.clients.llm import LLM
    from mnemerynne.evaluation import load_gold
    from mnemerynne.sft import generate

    settings = get_settings()
    conn = _connect()
    gold = load_gold([Path(p) for p in args.gold]) if args.gold else []

    async def run():
        teacher = LLM.teacher(settings, base_url=args.teacher_url)
        if args.budget:
            teacher.budget_usd = args.budget
        embedder = Embedder(settings)
        try:
            return await generate(conn, settings, embedder, teacher, gold, Path(args.out),
                                  concurrency=args.concurrency, rounds=args.rounds,
                                  n_answer=args.answer, n_near_miss=args.near_miss, n_offtopic=args.offtopic,
                                  n_condense=args.condense, n_memory=args.memory, n_general=args.general,
                                  router_messages=Path(args.router_messages))
        finally:
            embedder.close()
            await teacher.aclose()

    counts = asyncio.run(run())
    print(f"Appended to {args.out}: {counts}")


def cmd_eval_gate(args):
    import json
    from pathlib import Path

    from mnemerynne.evaluation.gate import compare

    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    candidate = json.loads(Path(args.candidate).read_text(encoding="utf-8"))
    ok, lines = compare(baseline, candidate, args.tolerance)
    print(f"baseline:  {baseline.get('config', {}).get('label') or args.baseline}")
    print(f"candidate: {candidate.get('config', {}).get('label') or args.candidate}")
    print("\n".join(lines))
    print("PASS: the candidate may be deployed." if ok else "FAIL: keep the current model.")
    raise SystemExit(0 if ok else 1)


def cmd_router_data(args):
    import asyncio
    from pathlib import Path

    from mnemerynne.clients.llm import LLM
    from mnemerynne.router_data import generate

    settings = get_settings()
    conn = _connect()

    async def run():
        llm = LLM.teacher(settings, base_url=args.teacher_url)
        try:
            return await generate(conn, llm, Path(args.out), per_route=args.per_route, settings=settings)
        finally:
            await llm.aclose()

    print(f"Wrote {args.out}: {asyncio.run(run())}")


def cmd_lumi_tales(args):
    """Write more dungeon dialogue for Lumi Pet with Claude, into files to read before committing (lumitales.py)."""
    import asyncio
    from pathlib import Path

    import anthropic

    from mnemerynne import lumidungeon, lumitales

    envs = list(lumidungeon._ENVS) if args.env == "all" else [args.env]
    if any(env not in lumidungeon._ENVS for env in envs):
        raise ValueError(f"No such environment. Choose one of: {', '.join(lumidungeon._ENVS)}, or all.")

    async def run():
        async with anthropic.AsyncAnthropic() as client:      # the key comes from ANTHROPIC_API_KEY, never the database
            return await lumitales.generate(client, envs, args.lines, Path(args.out), args.model, args.concurrency)

    try:
        gained = asyncio.run(run())
    except anthropic.AuthenticationError:
        raise ValueError("Claude didn't accept the key. Set ANTHROPIC_API_KEY and try again.") from None
    except anthropic.APIError as problem:
        raise ValueError(f"Claude couldn't be reached: {problem}") from None
    for env, count in gained.items():
        print(f"{env}: {count} new lines")
    print(f"Wrote {args.out}. Read the files, edit what you like, then restart the web service to use them.")


def cmd_train_router(args):
    import json
    from pathlib import Path

    from mnemerynne import router as router_mod
    from mnemerynne.clients.embed import Embedder
    from mnemerynne.router_data import load

    settings = get_settings()
    texts, labels = load(Path(args.data))
    embedder = Embedder(settings)
    try:
        vectors = embedder.embed_queries(texts)
    finally:
        embedder.close()
    thresholds = {label: args.threshold for label in set(labels) if label != router_mod.DEFAULT_ROUTE}
    model = router_mod.train(vectors, labels, embed_model=settings.embed_model, thresholds=thresholds)
    out = Path(settings.data_dir) / "router.json"
    model.save(out)
    print(json.dumps(model.metrics, indent=2))
    print(f"Saved {out}. Restart mnemerynne-web to use it.")


def cmd_serve(args):
    import uvicorn

    from mnemerynne.web.app import create_app

    settings = get_settings()
    # proxy_headers + FORWARDED_ALLOW_IPS let login throttling see real client
    # IPs behind nginx. timeout_graceful_shutdown: streamed answers and MCP
    # clients hold connections open, and uvicorn would otherwise wait for them
    # until systemd kills it (a 90 s stall on every restart and update).
    name = getattr(args, "service", None) or getattr(args, "role", None)
    if not name:                                   # the all-in-one web app: every feature in this one process
        uvicorn.run(create_app(settings), host=settings.host, port=getattr(args, "port", None) or settings.port,
                    proxy_headers=True, timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS)
        return
    # One service of its own (mnemerynne/services): its port and process count come from its row in the
    # registry and MNEMERYNNE_PROFILE, unless given here. Several processes need the app as an import path
    # (each builds its own), so the service's name goes to them in the environment.
    import os

    from mnemerynne.services import factory, registry

    service = registry.get(name)
    workers = getattr(args, "workers", None) or service.processes()
    if service.single and workers > 1:
        raise SystemExit(f"The {name} service keeps live state in one process: --workers 1 for it.")
    os.environ[factory.ENV_SERVICE] = name
    uvicorn.run("mnemerynne.services.factory:service_app", factory=True, workers=workers, host=settings.host,
                port=getattr(args, "port", None) or service.port, proxy_headers=True,
                timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mnemerynne", description="Mnemerynne administration")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Create or migrate the database").set_defaults(func=cmd_init_db)
    sub.add_parser("check-orphans", help="Remove feature rows whose user or file is gone").set_defaults(
        func=cmd_check_orphans)
    p = sub.add_parser("move-back", help="Put a feature's tables back into core, for older code (stop the services first)")
    p.add_argument("feature", choices=sorted(db.FEATURE_DBS), help="Which feature file, e.g. games")
    p.set_defaults(func=cmd_move_back)
    p = sub.add_parser("tasklists-move", help="Move task lists and hit lists (by file ID) into tasks.db as live lists")
    p.add_argument("--user", required=True, help="Who moves them (their permissions; the hit lists become theirs)")
    p.add_argument("--list", type=int, action="append", help="A task list file's ID (repeat; COMPLETE/CHANGELOG too)")
    p.add_argument("--hit-list", type=int, action="append", help="A hit list file's ID (repeat)")
    p.add_argument("--dry-run", action="store_true", help="Only check each file reads in and back out unchanged")
    p.set_defaults(func=cmd_tasklists_move)
    p = sub.add_parser("worklogs-move", help="Move change logs and app work logs (by file or folder ID) into "
                                             "tasks.db as live logs (MN-26)")
    p.add_argument("--user", required=True, help="Who moves them (their permissions)")
    p.add_argument("--file", type=int, action="append", help="A log file's ID (repeat)")
    p.add_argument("--folder", type=int, action="append", help="Every change/work log in this folder and below")
    p.add_argument("--daily", type=int, help="Also a day's daily log file (<yyyy-mm-dd>.md) by ID")
    p.add_argument("--prefix", action="append", metavar="NAME=PREFIX[,PREFIX]",
                   help="Task prefixes for a log whose list isn't found by name, e.g. MAILWATCH=MW (repeat)")
    p.add_argument("--dry-run", action="store_true", help="Only check each file reads in and back out unchanged")
    p.set_defaults(func=cmd_worklogs_move)
    p = sub.add_parser("worklogs-repair", help="Fix the entries the first work-log import read in (MN-26): split-off "
                                               "Tested/Next entries, times, names; the logs' text stays the same")
    p.add_argument("--book", type=int, action="append", help="Only this log book's ID (repeat); default every log")
    p.add_argument("--dry-run", action="store_true", help="Repair a copy in memory and change nothing")
    p.set_defaults(func=cmd_worklogs_repair)
    p = sub.add_parser("tasklists-tidy", help="Tidy the task lists' holdovers: done items into ✅ Done, Change "
                                             "logs and old CHANGELOG/COMPLETE files into the lists, stubs out")
    p.add_argument("--user", required=True, help="Who does it (the files are saved as theirs)")
    p.add_argument("--list", action="append", help="Only this list's prefix (repeat); default every list")
    p.add_argument("--archive", action="append", metavar="PREFIX:COMPLETE_ID:CHANGELOG_ID",
                   help="Fold these old files into the list with this prefix, e.g. W:7357:7358 (repeat)")
    p.add_argument("--retire", action="store_true", help="Make the --archive files read-only afterwards")
    p.add_argument("--out", help="A folder for each list's text before and after, to compare")
    p.add_argument("--dry-run", action="store_true", help="Tidy a copy in memory and change nothing")
    p.set_defaults(func=cmd_tasklists_tidy)
    p = sub.add_parser("serve", help="Run the web app (or, with --service, one feature of it as its own process)")
    p.add_argument("--service", help="Serve only this feature (mnemerynne/services/registry.py); see "
                                     "deploy/linux/README.md")
    p.add_argument("--role", help=argparse.SUPPRESS)      # its first name (sync, games): same as --service
    p.add_argument("--port", type=int, help="Port to listen on (default: the service's, or MNEMERYNNE_PORT)")
    p.add_argument("--workers", type=int, help="Processes (default: the service's for MNEMERYNNE_PROFILE)")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("worker", help="Run the ingestion worker")
    p.add_argument("--once", action="store_true", help="Exit when no jobs are due")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser("import", help="Add a folder of files (subfolders kept)")
    p.add_argument("path")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--library", help="Library name")
    target.add_argument("--user", help="Import into this user's inbox")
    p.add_argument("--flat", action="store_true", help="Put every file at the top level, ignoring subfolders")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("purge-trash", help="Empty recycle-bin items older than the retention period")
    p.add_argument("--days", type=int, default=None, help="Default: MNEMERYNNE_TRASH_DAYS (30)")
    p.set_defaults(func=cmd_purge_trash)

    p = sub.add_parser("sync-status", help="Desktop backup: who backs up what, and when it last synced")
    p.add_argument("user", nargs="?", help="Only this person")
    p.set_defaults(func=cmd_sync_status)

    p = sub.add_parser("draft-gold", help="Draft evaluation questions with the teacher model")
    p.add_argument("--out", default="eval/gold/dev.jsonl")
    p.add_argument("--n", type=int, default=150, help="Answerable questions")
    p.add_argument("--offtopic", type=int, default=30)
    p.add_argument("--scope", type=int, default=20, help="Scope-excluded (permission) negatives")
    p.add_argument("--as-user", default="rob", help="User the answerable questions are asked as")
    p.add_argument("--outsider", default="test", help="User without access, for scope negatives ('' = none)")
    p.add_argument("--teacher-url", default=None, help="Teacher llama-server (default MNEMERYNNE_LLM_URL)")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_draft_gold)

    p = sub.add_parser("eval-retrieval", help="Measure retrieval against a gold set")
    p.add_argument("gold", nargs="+")
    p.add_argument("--split", default=None, help="dev or test (default: all)")
    p.add_argument("--verified-only", action="store_true")
    p.add_argument("--rerank-url", default="")
    p.add_argument("--no-gate", action="store_true", help="Disable the not-found shortcut")
    p.add_argument("--out", default=None, help="Write the full JSON report here")
    p.set_defaults(func=cmd_eval_retrieval)

    sub.add_parser("migrate-microjames", add_help=False,
                   help="Import users, libraries, grants (and files) from MicroJames; see --help")

    p = sub.add_parser("router-data", help="Draft labelled messages for the router with the teacher")
    p.add_argument("--out", default="data/router/messages.jsonl")
    p.add_argument("--per-route", type=int, default=400)
    p.add_argument("--teacher-url", default=None)
    p.set_defaults(func=cmd_router_data)

    p = sub.add_parser("lumi-tales", help="Write more dungeon dialogue for Lumi Pet with Claude (needs ANTHROPIC_API_KEY)")
    p.add_argument("--env", default="all", help="an environment id from lumipet_data/dungeon.json, or all")
    p.add_argument("--lines", type=int, default=8, help="lines to ask for per scenario")
    p.add_argument("--out", default="mnemerynne/lumipet_data/tales", help="folder of <environment>.json files to add to")
    p.add_argument("--model", default="claude-opus-5-5")
    p.add_argument("--concurrency", type=int, default=3)
    p.set_defaults(func=cmd_lumi_tales)

    p = sub.add_parser("train-router", help="Train the message router (search / smalltalk / general / ...)")
    p.add_argument("--data", default="data/router/messages.jsonl")
    p.add_argument("--threshold", type=float, default=0.85,
                   help="Probability a non-search route needs before it wins (cautious by default)")
    p.set_defaults(func=cmd_train_router)

    p = sub.add_parser("eval-gate", help="Pass/fail a candidate model's answer report against a baseline")
    p.add_argument("baseline")
    p.add_argument("candidate")
    p.add_argument("--tolerance", type=float, default=0.02)
    p.set_defaults(func=cmd_eval_gate)

    p = sub.add_parser("gen-sft", help="Generate fine-tuning data with the teacher model")
    p.add_argument("--out", default="training/out/sft.jsonl", help="Appended to, so runs can resume")
    p.add_argument("--gold", nargs="*", default=["eval/gold/dev.jsonl"],
                   help="Gold sets whose source chunks are excluded")
    p.add_argument("--teacher-url", default=None)
    p.add_argument("--answer", type=int, default=2000)
    p.add_argument("--near-miss", type=int, default=500)
    p.add_argument("--offtopic", type=int, default=200)
    p.add_argument("--condense", type=int, default=400)
    p.add_argument("--memory", type=int, default=300)
    p.add_argument("--general", type=int, default=400, help="Small-talk / general-help replies")
    p.add_argument("--router-messages", default="data/router/messages.jsonl",
                   help="Labelled messages (from router-data) used for the general examples")
    p.add_argument("--budget", type=float, default=0,
                   help="Stop cleanly once a remote teacher has cost this many USD (0 = no limit)")
    p.add_argument("--concurrency", type=int, default=2, help="Parallel teacher calls (remote APIs: 8-16)")
    p.add_argument("--rounds", type=int, default=4,
                   help="Passes over all tasks; stopping early still leaves a balanced set")
    p.set_defaults(func=cmd_gen_sft)

    p = sub.add_parser("backup", help="Snapshot the database and copy new files")
    p.add_argument("--dest", help="The backup folder (default: MNEMERYNNE_BACKUP_DIR)")
    p.add_argument("--keep", type=int, default=14, help="Daily database snapshots to keep")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("restore", help="Put a backup back (stop the services first)")
    p.add_argument("--from", dest="source", help="The backup folder (default: MNEMERYNNE_BACKUP_DIR)")
    p.add_argument("--date", help="YYYY-MM-DD of the snapshot (default: the newest)")
    p.add_argument("--list", action="store_true", help="List the snapshots and stop")
    p.add_argument("--force", action="store_true",
                   help="Replace an existing database (it is moved aside, not deleted)")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("forget-memories", help="Delete everything Erynne remembers about a user")
    p.add_argument("username")
    p.set_defaults(func=cmd_forget_memories)

    p = sub.add_parser("eval-answers", help="End-to-end answer evaluation against a gold set")
    p.add_argument("gold", nargs="+")
    p.add_argument("--generator", default=None, help="Model being evaluated (default MNEMERYNNE_LLM_URL)")
    p.add_argument("--generator-openai", action="store_true",
                   help="Evaluate the OpenAI API model from the MNEMERYNNE_TEACHER_* settings; only questions answered by MNEMERYNNE_TEACHER_ALLOWED_LIBRARIES are used")
    p.add_argument("--generator-model", default=None, help="Override MNEMERYNNE_TEACHER_MODEL for this run")
    p.add_argument("--judge", default=None, help="Judge model, e.g. the teacher (default MNEMERYNNE_LLM_URL)")
    p.add_argument("--no-judge", action="store_true")
    p.add_argument("--label", default="")
    p.add_argument("--split", default=None)
    p.add_argument("--verified-only", action="store_true")
    p.add_argument("--rerank-url", default="")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--out", default=None)
    p.add_argument("--agent", action="store_true",
                   help="Evaluate what chat answers with: the tool-using agent (read-only; nothing is proposed)")
    p.add_argument("--as", dest="as_user", default=None,
                   help="With --agent: ask every question as this user (default: each item's as_user)")
    p.add_argument("--agent-url", default=None,
                   help="With --agent: this model server only, instead of the balancer nodes and MNEMERYNNE_LLM_URL")
    p.set_defaults(func=cmd_eval_answers)

    sub.add_parser(
        "reembed", help="Rebuild all vectors after changing the embedding model (MNEMERYNNE_EMBED_*)"
    ).set_defaults(func=cmd_reembed)

    p = sub.add_parser("reindex", help="Re-chunk and re-embed files from their stored text")
    p.add_argument("--file", type=int, help="Only this file id (default: all files)")
    p.add_argument("--reextract", action="store_true",
                   help="Also re-read the files (after extraction changes); slower")
    p.set_defaults(func=cmd_reindex)
    sub.add_parser("reclassify", help="Make stored-only files searchable that this version can read "
                                      "(e.g. Office or code files from before they were supported)"
                   ).set_defaults(func=cmd_reclassify)
    sub.add_parser("list-users", help="List users").set_defaults(func=cmd_list_users)

    p = sub.add_parser("create-user", help="Create a user (prompts for the password)")
    p.add_argument("username")
    p.add_argument("--role", choices=users.ROLES, default="user")
    p.add_argument("--password-stdin", action="store_true")
    p.set_defaults(func=cmd_create_user)

    p = sub.add_parser("reset-password", help="Set a new password (prompts for it)")
    p.add_argument("username")
    p.add_argument("--password-stdin", action="store_true")
    p.set_defaults(func=cmd_reset_password)

    p = sub.add_parser("set-role", help="Make a user an admin or a regular user")
    p.add_argument("username")
    p.add_argument("role", choices=users.ROLES)
    p.set_defaults(func=cmd_set_role)

    sub.add_parser("share-init", help="Prepare the SMB share (MNEMERYNNE_SHARE_ROOT) for libraries and inboxes"
                   ).set_defaults(func=cmd_share_init)
    sub.add_parser("share-scan", help="Sync with the share now (the worker also does this every minute)"
                   ).set_defaults(func=cmd_share_scan)
    p = sub.add_parser("share-export", help="Move inboxes and libraries stored inside Mnemerynne onto the share")
    p.add_argument("--library", action="append", default=[], metavar="NAME", help="A library (repeatable)")
    p.add_argument("--user", action="append", default=[], metavar="NAME", help="A user's inbox (repeatable)")
    p.add_argument("--all", action="store_true", help="Every inbox and library not on the share yet")
    p.add_argument("--dry-run", action="store_true", help="Only show what would happen")
    p.set_defaults(func=cmd_share_export)

    p = sub.add_parser("delete-user", help="Delete a user with their inbox (asks to confirm)")
    p.add_argument("username")
    p.add_argument("--yes", action="store_true", help="Don't ask")
    p.set_defaults(func=cmd_delete_user)

    p = sub.add_parser("create-library", help="Create a shared library")
    p.add_argument("name")
    p.set_defaults(func=cmd_create_library)

    p = sub.add_parser("grant", help="Give a user access to a library")
    p.add_argument("library")
    p.add_argument("username")
    p.add_argument("--write", action="store_true", help="Also allow uploading to the library")
    p.set_defaults(func=cmd_grant)

    p = sub.add_parser("revoke-tokens", help="Revoke all of a user's Claude (API) tokens")
    p.add_argument("username")
    p.set_defaults(func=cmd_revoke_tokens)
    return parser


def main(argv: list[str] | None = None) -> None:
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # httpx logs every request's full URL at INFO; SharePoint download links carry a
    # temporary access token (tempauth=…), which must never reach the journal.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["migrate-microjames"]:
        run_migrate_microjames(argv[1:])
        return
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except ValueError as exc:
        raise SystemExit(f"Error: {exc}") from exc
