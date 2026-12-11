from budget.core.db import migrate as mig
from budget.core.db.connection import connect


def test_fresh_migration(conn):
    assert mig.current_version(conn) == len(mig.discover())
    assert mig.pending(conn) == []
    names = {r["name"] for r in conn.execute("SELECT name FROM accounts")}
    assert names == {"MPS", "Contanti"}
    assert conn.execute("SELECT COUNT(*) FROM categories WHERE parent_id IS NULL AND kind != 'system'").fetchone()[0] == 17   # + Figli e scuola, Animali (17), Donazioni e associazioni (20), Rappresentante di classe (22), Trasferimenti di famiglia (23)
    assert conn.execute("SELECT id FROM categories WHERE slug='da-categorizzare'").fetchone()


def test_idempotent_and_backup(tmp_path):
    db = tmp_path / "t.sqlite3"
    c = connect(db)
    mig.migrate(c, backup_dir=tmp_path / "bk")
    assert mig.migrate(c, backup_dir=tmp_path / "bk") == []
    c.close()
    assert (db.stat().st_mode & 0o777) == 0o600


def test_dry_run_lists_without_applying():
    c = connect(":memory:")
    todo = mig.migrate(c, dry_run=True)
    assert len(todo) >= 2 and mig.current_version(c) == 0
