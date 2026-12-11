"""Categorie da file (categorie.toml) → database. Aggiunge, aggiorna le descrizioni; non cancella né rinomina mai."""
from __future__ import annotations

import re
import sqlite3
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

KINDS = {"uscita": "expense", "entrata": "income"}


class CategoryFileError(ValueError):
    pass


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


@dataclass
class SyncReport:
    added: list[str] = field(default_factory=list)
    hints_updated: list[str] = field(default_factory=list)
    only_in_db: list[str] = field(default_factory=list)     # create dall'app: restano, ma non sono nel file


def load(path: Path) -> list[dict]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CategoryFileError(f"file non trovato: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise CategoryFileError(f"file non valido: {exc}") from exc
    out = []
    for i, c in enumerate(data.get("categoria") or [], start=1):
        name = (c.get("nome") or "").strip()
        if not name:
            raise CategoryFileError(f"categoria n. {i} senza nome")
        kind = KINDS.get((c.get("tipo") or "uscita").strip())
        if not kind:
            raise CategoryFileError(f"«{name}»: tipo deve essere «uscita» o «entrata»")
        subs = []
        for s in c.get("sottocategorie") or []:
            sn = (s.get("nome") or "").strip() if isinstance(s, dict) else str(s).strip()
            if not sn:
                raise CategoryFileError(f"«{name}»: sottocategoria senza nome")
            subs.append({"nome": sn, "aiuto": (s.get("aiuto") or "").strip() if isinstance(s, dict) else ""})
        out.append({"nome": name, "kind": kind, "aiuto": (c.get("aiuto") or "").strip(), "sottocategorie": subs,
                    "fuori_dai_totali": bool(c.get("fuori_dai_totali"))})
    if not out:
        raise CategoryFileError("nessuna categoria nel file")
    return out


def sync(conn: sqlite3.Connection, entries: list[dict]) -> SyncReport:
    """Da chiamare in una transazione (dry_run per l'anteprima)."""
    rep = SyncReport()
    order = conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM categories WHERE parent_id IS NULL AND is_system=0").fetchone()[0]
    seen = set()
    for e in entries:
        ps = slugify(e["nome"])
        row = conn.execute("SELECT id, ai_hint FROM categories WHERE parent_id IS NULL AND (slug=? OR name=?)", (ps, e["nome"])).fetchone()
        if row is None:
            order += 10
            pid = conn.execute("INSERT INTO categories(name, kind, slug, sort_order, ai_hint, off_totals) VALUES (?,?,?,?,?,?)",
                               (e["nome"], e["kind"], ps, order, e["aiuto"] or None, int(e.get("fuori_dai_totali", False)))).lastrowid
            rep.added.append(e["nome"])
        else:
            pid = row["id"]
            if e["aiuto"] and e["aiuto"] != (row["ai_hint"] or ""):
                conn.execute("UPDATE categories SET ai_hint=? WHERE id=?", (e["aiuto"], pid))
                rep.hints_updated.append(e["nome"])
        seen.add(pid)
        for i, s in enumerate(e["sottocategorie"], start=1):
            label = f"{e['nome']} › {s['nome']}"
            r = conn.execute("SELECT id, ai_hint FROM categories WHERE parent_id=? AND name=?", (pid, s["nome"])).fetchone()
            if r is None:
                slug = f"{conn.execute('SELECT slug FROM categories WHERE id=?', (pid,)).fetchone()[0]}/{slugify(s['nome'])}"
                cid = conn.execute("INSERT INTO categories(parent_id, name, kind, slug, sort_order, ai_hint, off_totals) VALUES (?,?,?,?,?,?,?)",
                                   (pid, s["nome"], e["kind"], slug, 100 + i, s["aiuto"] or None,
                                    int(e.get("fuori_dai_totali", False)))).lastrowid
                rep.added.append(label)
            else:
                cid = r["id"]
                if s["aiuto"] and s["aiuto"] != (r["ai_hint"] or ""):
                    conn.execute("UPDATE categories SET ai_hint=? WHERE id=?", (s["aiuto"], cid))
                    rep.hints_updated.append(label)
            seen.add(cid)
    for r in conn.execute("SELECT c.id, c.name, p.name pname FROM categories c LEFT JOIN categories p ON p.id=c.parent_id"
                          " WHERE c.is_system=0 AND c.is_active=1 ORDER BY c.id"):
        if r["id"] not in seen:
            rep.only_in_db.append(f"{r['pname']} › {r['name']}" if r["pname"] else r["name"])
    return rep


def export(conn: sqlite3.Connection) -> str:
    """Le categorie attuali del database in formato categorie.toml (per allineare il file dopo modifiche dall'app)."""
    lines = ["# Categorie esportate dal database. Vedi categorie.toml per le istruzioni.", ""]
    for p in conn.execute("SELECT * FROM categories WHERE parent_id IS NULL AND is_system=0 AND is_active=1 ORDER BY sort_order, id"):
        lines += ["[[categoria]]", f'nome = "{p["name"]}"', f'tipo = "{"entrata" if p["kind"] == "income" else "uscita"}"']
        if p["ai_hint"]:
            lines.append(f'aiuto = "{p["ai_hint"]}"')
        if p["off_totals"]:
            lines.append("fuori_dai_totali = true")
        lines.append("sottocategorie = [")
        for c in conn.execute("SELECT * FROM categories WHERE parent_id=? AND is_active=1 ORDER BY sort_order, id", (p["id"],)):
            hint = f', aiuto = "{c["ai_hint"]}"' if c["ai_hint"] else ""
            lines.append(f'  {{ nome = "{c["name"]}"{hint} }},')
        lines += ["]", ""]
    return "\n".join(lines)
