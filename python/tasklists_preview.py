"""Disposable loopback preview of the Tasklists page: alice with the test Work list and a hit-list row."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
ROOT = Path(r"C:\Scripts\erinne")
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import uvicorn
from fakes import FakeEmbedder
from mnemerynne import db, users, tasklists_store as S, hitlists as H
from mnemerynne.config import Settings
from mnemerynne.web.app import Services, create_app
from test_tasklists_format import WORK

with TemporaryDirectory(prefix="tl-preview-") as d:
    settings = Settings(_env_file=None, data_dir=Path(d), embed_dim=4, secret_key="tl-local-preview-only-secret")
    db.migrate_all(settings.db_path, settings.embed_dim)
    conn = db.connect(settings.db_path)
    alice = users.create_user(conn, "alice", "preview-password")
    conn.close()
    t = S.connection(settings.db_path)
    lid = S.import_text(t, WORK, title="Work", user_id=alice)
    for i in range(5):
        S.add_step(t, lid, "W-58", f"Step number {i + 1}.", who="alice", user_id=alice)
    S.set_field(t, lid, "W-58", "criticality", "high", who="alice")
    S.set_field(t, lid, "W-41", "waiting", "Rob", who="alice")
    S.claim(t, lid, "W-57", agent="work-lumi:sy23")
    S.set_field(t, lid, "W-58", "board", "w-58-set-up-three-computers", who="alice")
    day = S.today_in("America/Los_Angeles")
    H.add_row(t, alice, day, "W-57 finish the merge", time="09:00")
    H.add_row(t, alice, day, "Call the printer people", time="11:00")
    t.close()
    from mnemerynne import scratchpad
    c2 = db.connect(settings.db_path)
    scratchpad.write(c2, alice, "w-58-set-up-three-computers", "Joseph's laptop is on the domain; next the spare.", "work-lumi:pc-setup", "test")
    c2.close()
    uvicorn.run(create_app(settings, Services(llm=None, embedder=FakeEmbedder())), host="127.0.0.1", port=8787, log_level="warning")
