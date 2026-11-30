"""Livello 5: categorie da file. Solo dati finti."""
from pathlib import Path

import pytest

from budget.core.categorize.category_file import CategoryFileError, export, load, sync
from budget.core.db.connection import transaction

REPO_FILE = Path(__file__).resolve().parents[2] / "categorie.toml"


def test_repo_file_matches_database_after_migrations(conn):
    entries = load(REPO_FILE)
    names = {e["nome"] for e in entries}
    assert {"Figli e scuola", "Animali", "Spesa alimentare"} <= names
    with transaction(conn, dry_run=True):
        rep = sync(conn, entries)
    assert set(rep.added) <= {"Tabacchi"} and rep.only_in_db == []      # allineati (Tabacchi: creata dall'utente nell'app)
    assert conn.execute("SELECT COUNT(*) FROM categories WHERE slug='animali/veterinario'").fetchone()[0] == 1


def test_sync_adds_and_updates_hints_but_never_deletes(conn, tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('[[categoria]]\nnome = "Spesa alimentare"\ntipo = "uscita"\n'
                 'sottocategorie = [{ nome = "Supermercato", aiuto = "super finti" }, { nome = "Enoteca finta" }]\n', encoding="utf-8")
    with transaction(conn):
        rep = sync(conn, load(f))
    assert rep.added == ["Spesa alimentare › Enoteca finta"] and "Spesa alimentare › Supermercato" in rep.hints_updated
    assert "Trasporti › Carburante" in rep.only_in_db                     # non nel file: resta
    assert conn.execute("SELECT ai_hint FROM categories WHERE slug='spesa-alimentare/supermercato'").fetchone()[0] == "super finti"
    assert conn.execute("SELECT COUNT(*) FROM categories WHERE slug='trasporti/carburante'").fetchone()[0] == 1


@pytest.mark.parametrize("text", ['[[categoria]]\ntipo = "uscita"\n', '[[categoria]]\nnome = "X"\ntipo = "boh"\n', "non toml ["])
def test_invalid_files(tmp_path, text):
    f = tmp_path / "c.toml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(CategoryFileError):
        load(f)


def test_export_roundtrip(conn, tmp_path):
    f = tmp_path / "e.toml"
    f.write_text(export(conn), encoding="utf-8")
    with transaction(conn, dry_run=True):
        rep = sync(conn, load(f))
    assert rep.added == [] and rep.only_in_db == []
