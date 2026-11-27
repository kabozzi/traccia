"""Pacchetto di trasloco con dati FINTI."""
import pytest

from budget.config import load_settings
from budget.core.db import migrate as mig
from budget.core.db.connection import connect
from budget.migration import BundleError, export_bundle, import_bundle

PW = "passphrase-finta-trasloco"


@pytest.fixture
def source(tmp_path):
    cfg = tmp_path / "src"
    (cfg / "secrets").mkdir(parents=True)
    (cfg / ".env").write_text("BUDGET_WEB_PORT=8766\nBUDGET_SMTP_PASSWORD='finta'\n")
    (cfg / "config.toml").write_text("[notify]\nalerts = [\"imessage\"]\n")
    (cfg / "secrets" / "chiave-finta.pem").write_text("-----BEGIN FINTA-----\n")
    s = load_settings(config_dir=cfg, overrides={"BUDGET_DATA_DIR": str(tmp_path / "data-src")})
    s.ensure_dirs()
    c = connect(s.db_path)
    mig.migrate(c)
    c.execute("INSERT INTO accounts(name, kind) VALUES ('Conto Finto', 'bank')")
    c.close()
    return s


def test_roundtrip(source, tmp_path):
    out = tmp_path / "trasloco.bundle.enc"
    res = export_bundle(source, out, PW)
    assert out.exists() and (out.stat().st_mode & 0o777) == 0o600
    blob = out.read_bytes()
    assert b"BUDGET_SMTP_PASSWORD" not in blob and b"BEGIN FINTA" not in blob   # cifrato
    assert "config/secrets/chiave-finta.pem" in res.files and "db/budget.sqlite3" in res.files
    dst_cfg, dst_data = tmp_path / "dst", tmp_path / "data-dst"
    dry = import_bundle(out, PW, dst_cfg, dst_data, dry_run=True)
    assert not dst_cfg.exists() and len(dry.written) == 4
    imp = import_bundle(out, PW, dst_cfg, dst_data)
    assert (dst_cfg / "secrets" / "chiave-finta.pem").read_text().startswith("-----BEGIN FINTA")
    assert ((dst_cfg / ".env").stat().st_mode & 0o777) == 0o600
    c = connect(dst_data / "budget.sqlite3")
    assert c.execute("SELECT 1 FROM accounts WHERE name='Conto Finto'").fetchone()
    assert imp.manifest["schema"] == len(mig.discover())
    # una seconda importazione salva copia di quanto sostituisce
    again = import_bundle(out, PW, dst_cfg, dst_data)
    assert any(".pre-import-" in x for x in again.saved_copies)


def test_wrong_passphrase_and_tamper(source, tmp_path):
    out = tmp_path / "b.enc"
    export_bundle(source, out, PW)
    with pytest.raises(BundleError):
        import_bundle(out, "passphrase-sbagliata", tmp_path / "x", tmp_path / "y")
    data = bytearray(out.read_bytes())
    data[-5] ^= 0xFF
    out.write_bytes(bytes(data))
    with pytest.raises(BundleError):
        import_bundle(out, PW, tmp_path / "x", tmp_path / "y")


def test_short_passphrase_rejected(source, tmp_path):
    with pytest.raises(BundleError):
        export_bundle(source, tmp_path / "b.enc", "corta")


def test_roundtrip_with_code(source, tmp_path, monkeypatch):
    import io, tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        data = b"print('ciao')\n"
        info = tarfile.TarInfo("src/app.py"); info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    monkeypatch.setattr("budget.migration._git_source", lambda repo: buf.getvalue())
    out = tmp_path / "c.enc"
    export_bundle(source, out, PW, with_code=True)
    import_bundle(out, PW, tmp_path / "cfg", tmp_path / "data", extract_code_to=tmp_path / "code")
    assert (tmp_path / "code" / "src" / "app.py").read_text() == "print('ciao')\n"
