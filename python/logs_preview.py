"""Disposable loopback preview of the Logs page (MN-26): alice (admin) in IT-OPS with daily logs set up, an app log,
a change log read in from the test sample, and a few entries (one a planned change, one not saying if tested)."""
import io
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(r"C:\Scripts\erinne")
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import uvicorn                                                              # noqa: E402
from fakes import FakeEmbedder                                              # noqa: E402
from mnemerynne import db, fs, permissions, users, tasklists_store as S, worklogs_files as F, \
    worklogs_store as L                                                     # noqa: E402
from mnemerynne.config import Settings                                     # noqa: E402
from mnemerynne.ingest import store                                        # noqa: E402
from mnemerynne.web.app import Services, create_app                        # noqa: E402
from test_tasklists_format import WORK                                     # noqa: E402
from test_worklogs_format import APP, CHANGE                               # noqa: E402

with TemporaryDirectory(prefix="lg-preview-") as d:
    settings = Settings(_env_file=None, data_dir=Path(d), embed_dim=4, secret_key="lg-local-preview-only-secret")
    db.migrate_all(settings.db_path, settings.embed_dim)
    conn = db.connect(settings.db_path)
    alice = users.create_user(conn, "alice", "preview-password", role="admin")   # signs in as alice
    ops = permissions.create_library(conn, "IT-OPS")
    permissions.grant_user(conn, ops, alice, can_write=True)
    daily = fs.ensure_path(conn, ops, None, ["Work Logs", "Daily Work Logs"], alice)   # the side's daily folder
    apps = fs.ensure_path(conn, ops, None, ["Work Logs", "App Work Logs"], alice)
    changes = fs.ensure_path(conn, ops, None, ["Changelogs", "Infrastructure"], alice)
    app_file = store.add_file(conn, settings, store.receive(io.BytesIO(APP.encode()), "000 - MNEMERYNNE WORK LOG.md",
                                                            settings), ops, alice, folder_id=apps)[0]
    net_file = store.add_file(conn, settings, store.receive(io.BytesIO(CHANGE.encode()), "000 - NETWORK CHANGE LOG.md",
                                                            settings), ops, alice, folder_id=changes)[0]
    t = S.connection(settings.db_path)
    S.import_text(t, WORK, title="Work", user_id=alice)                    # W- tasks for the ref chips
    S.import_text(t, "# MN\n## 🟠 This week\n- 🟧 **MN-26 Work logs.**\n- ✅ **MN-25 Tasklists.** *(done 2026-12-01, "
                     "Lumi, was 🟧)*\n", title="MN", user_id=alice)
    L.set_side(t, ops, daily_folder_id=daily)
    L.import_text(t, APP, kind="app", title="000 - MNEMERYNNE WORK LOG", file_id=app_file, folder_id=apps,
                  library_id=ops, prefixes=["MN"], aliases=["Erynne"], user_id=alice)
    L.import_text(t, CHANGE, kind="change", title="000 - NETWORK CHANGE LOG", file_id=net_file, folder_id=changes,
                  library_id=ops, prefixes=["NW"], user_id=alice)
    L.add_entry(t, title="Work logs Phase 3: the Logs page", text="A page like Tasklists: days, app logs, change "
                "logs, **Health**, and *my work logs* vs everyone's.\nFiles: `web/worklogs.py`, `static/logs.js`.",
                library_id=ops, refs=["MN-26", "MN-25"], tested="yes", tested_note="page tests pass; browser preview",
                links=["4918c11"], who="Lumi", user_id=alice)
    L.add_entry(t, title="Port 7 tagged for the cameras", library_id=ops, refs=["W-58"], who="Lumi",
                user_id=alice, change={"system": "NW", "status": "planned", "old": "untagged", "new": "VLAN 50",
                                       "undo": "untag port 7", "why": "camera VLAN"})
    L.add_entry(t, title="Checked the hit list", library_id=ops, refs=["W-57"], who="Edith", by_edith=True)
    for book in L.unwritten(t):                                             # give today's log its file
        F.write_book(conn, settings, t, book["id"], force=True)
    t.close()
    conn.close()
    uvicorn.run(create_app(settings, Services(llm=None, embedder=FakeEmbedder())), host="127.0.0.1", port=8789,
                log_level="warning")
