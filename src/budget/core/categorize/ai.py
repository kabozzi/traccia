"""Livello 3: proposte AI per le chiavi esercente sconosciute.

- Una richiesta per gruppo di chiavi DISTINTE (mai una per movimento).
- All'AI vanno SOLO: chiave esercente, città, importo arrotondato, tipo di operazione (carta / addebito
  diretto). Mai IBAN, carte, nomi di persone (i bonifici non vengono mai inviati), saldi o dati del conto.
- Passaggio 1 senza ricerca web; passaggio 2 con ricerca Google (grounding) solo per le chiavi rimaste
  incerte (confidenza < soglia o categoria non valida), entro un tetto giornaliero di ricerche.
- Le proposte restano «da_rivedere» (salvo auto_apply_threshold) e non toccano MAI le regole manuali.
- Se l'AI non risponde, nulla viene salvato per quelle chiavi: si riprova al giro successivo.
- La chiave API resta sul server (BUDGET_GEMINI_API_KEY in .env): non arriva mai al browser.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

from budget.core.categorize import engine
from budget.core.categorize.merchant_key import AI_KINDS, CARD, SDD
from budget.core.masking import mask_sensitive_text

log = logging.getLogger(__name__)

DEFAULTS = {"enabled": False, "model": "gemini-3.8-flash", "grounding": False, "daily_calls": 50,
            "daily_searches": 100, "batch_size": 10, "grounded_batch_size": 5, "min_confidence": 0.7,
            "auto_apply_threshold": 0, "timeout_seconds": 60, "max_retries": 3}

KIND_LABEL = {CARD: "pagamento con carta", SDD: "addebito diretto"}

RESULT_SCHEMA = {
    "type": "object",
    "properties": {"risultati": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "brand_probabile": {"type": "string"},
            "ragione_sociale": {"type": "string"},
            "attivita": {"type": "string"},
            "categoria": {"type": "string"},
            "sottocategoria": {"type": "string"},
            "confidenza": {"type": "number"},
            "motivazione": {"type": "string"},
            "fonti": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["id", "brand_probabile", "attivita", "categoria", "sottocategoria", "confidenza", "motivazione"],
    }}},
    "required": ["risultati"],
}


class AIError(RuntimeError):
    pass


class AIRateLimited(AIError):
    pass


# ------------------------------------------------------------------ configurazione e uso

def ai_settings(settings) -> dict:
    cfg = dict(DEFAULTS)
    cfg.update(settings.section("ai") if settings is not None else {})
    for k in ("daily_calls", "daily_searches", "batch_size", "grounded_batch_size", "timeout_seconds", "max_retries"):
        cfg[k] = max(0, int(cfg[k]))
    for k in ("min_confidence", "auto_apply_threshold"):
        cfg[k] = float(cfg[k] or 0)
    return cfg


def _today() -> str:
    from budget.core.banking.quota import BANK_TZ
    return datetime.now(timezone.utc).astimezone(BANK_TZ).date().isoformat()


def usage(conn: sqlite3.Connection, day: str | None = None) -> dict:
    r = conn.execute("SELECT * FROM ai_usage WHERE day=?", (day or _today(),)).fetchone()
    return dict(r) if r else {"day": day or _today(), "calls": 0, "searches": 0, "errors": 0, "keys_done": 0}


def _add_usage(conn: sqlite3.Connection, calls=0, searches=0, errors=0, keys=0) -> None:
    """Fuori da ogni transazione lunga: il conteggio resta anche se poi qualcosa va storto."""
    conn.execute("INSERT INTO ai_usage(day, calls, searches, errors, keys_done) VALUES (?,?,?,?,?)"
                 " ON CONFLICT(day) DO UPDATE SET calls=calls+excluded.calls, searches=searches+excluded.searches,"
                 " errors=errors+excluded.errors, keys_done=keys_done+excluded.keys_done",
                 (_today(), calls, searches, errors, keys))   # connessione in autocommit: salvato subito


# ------------------------------------------------------------------ fornitori

@dataclass
class Reply:
    results: list[dict]
    searches: int = 0
    calls: int = 1
    sources: list[str] = field(default_factory=list)   # fonti della ricerca web (grounding)


class FakeProvider:
    """Fornitore FINTO per test e prove: risposte deterministiche da parole chiave, nessuna rete."""
    RULES = [
        (r"super|market|conad|coop|esselunga|lidl|eurospin|carrefour|despar", "Spesa alimentare", "Supermercato", 0.93),
        (r"farmac", "Salute", "Farmacia", 0.95), (r"benzin|carbur|q8|eni|esso|tamoil|ip ", "Trasporti", "Carburante", 0.9),
        (r"bar|caff", "Bar e ristoranti", "Bar e caffè", 0.8), (r"pizz|ristor|trattor|osteria", "Bar e ristoranti", "Ristoranti", 0.85),
        (r"enel|hera|a2a|iren|edison|energia", "Bollette e utenze", "Luce", 0.75), (r"tim|vodafone|wind|iliad|fastweb", "Bollette e utenze", "Internet e telefono", 0.9),
        (r"amzn|amazon", "Acquisti", "Online", 0.6), (r"veterin|pet|zoo", "Animali", "Cibo e accessori", 0.8),
    ]

    def __init__(self, fail: bool = False):
        self.fail, self.requests = fail, []

    def classify(self, items: list[dict], categories_text: str, grounding: bool) -> Reply:
        self.requests.append({"items": items, "grounding": grounding})
        if self.fail:
            raise AIError("fornitore finto: errore simulato")
        out = []
        for it in items:
            k = it["chiave"].lower()
            hit = next(((c, s, conf) for rx, c, s, conf in self.RULES if re.search(rx, k)), None)
            if hit:
                c, s, conf = hit
                out.append({"id": it["id"], "brand_probabile": it["chiave"].title(), "attivita": f"probabilmente {s.lower()}",
                            "categoria": c, "sottocategoria": s, "confidenza": min(0.99, conf + (0.05 if grounding else 0)),
                            "motivazione": "corrispondenza nel nome (fornitore finto)",
                            "fonti": ["https://esempio.invalid/fonte"] if grounding else []})
            else:
                out.append({"id": it["id"], "brand_probabile": it["chiave"].title(), "attivita": "sconosciuta",
                            "categoria": "Altro" if not grounding else "Acquisti", "sottocategoria": "" if not grounding else "Online",
                            "confidenza": 0.3 if not grounding else 0.55, "motivazione": "nessun indizio (fornitore finto)",
                            "fonti": []})
        # stessa validazione delle risposte vere
        return Reply(parse_results(json.dumps({"risultati": out})), searches=len(items) if grounding else 0)


class GeminiProvider:
    """Google Gemini via REST (nessuna libreria esterna). Chiamato SOLO dal server."""
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, model: str, timeout: int = 60, max_retries: int = 3, sleep=time.sleep):
        if not api_key:
            raise AIError("manca BUDGET_GEMINI_API_KEY in .env")
        self.key, self.model, self.timeout, self.max_retries, self.sleep = api_key, model, timeout, max_retries, sleep
        self.schema_with_grounding = True   # se la prima prova dice di no, si passa a due chiamate

    def _post(self, body: dict) -> dict:
        data = json.dumps(body).encode()
        req = urllib.request.Request(self.URL.format(model=self.model), data=data, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        delay = 2.0
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read() or b"{}")
            except urllib.error.HTTPError as exc:
                text = exc.read().decode("utf-8", "replace")[:500]
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    wait = float(exc.headers.get("Retry-After") or delay)
                    log.warning("Gemini HTTP %s: riprovo tra %.0f s", exc.code, wait)
                    self.sleep(min(wait, 60))
                    delay *= 2
                    continue
                if exc.code == 429:
                    raise AIRateLimited(f"HTTP 429: {text}") from exc
                raise AIError(f"HTTP {exc.code}: {text}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt < self.max_retries:
                    self.sleep(delay)
                    delay *= 2
                    continue
                raise AIError(f"rete: {exc}") from exc
        raise AIError("nessuna risposta")

    @staticmethod
    def _text(res: dict) -> str:
        try:
            return "".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError(f"risposta senza testo: {str(res)[:200]}") from exc

    @staticmethod
    def _grounding(res: dict) -> tuple[int, list[str]]:
        meta = ((res.get("candidates") or [{}])[0] or {}).get("groundingMetadata") or {}
        queries = meta.get("webSearchQueries") or []
        urls = [c.get("web", {}).get("uri") for c in meta.get("groundingChunks") or []]
        return len(queries), [u for u in urls if isinstance(u, str) and u.startswith("https://")]

    def classify(self, items: list[dict], categories_text: str, grounding: bool) -> Reply:
        prompt = build_prompt(items, categories_text, grounding)
        cfg = {"responseMimeType": "application/json", "responseSchema": RESULT_SCHEMA, "temperature": 0.1}
        if not grounding:
            res = self._post({"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": cfg})
            return Reply(parse_results(self._text(res)))
        tools = [{"google_search": {}}]
        if self.schema_with_grounding:
            try:
                res = self._post({"contents": [{"role": "user", "parts": [{"text": prompt}]}], "tools": tools,
                                  "generationConfig": cfg})
                n, urls = self._grounding(res)
                return Reply(parse_results(self._text(res)), searches=n, sources=urls)
            except AIError as exc:
                if "400" not in str(exc):
                    raise
                log.warning("grounding + schema JSON non accettati insieme (%s): passo a due chiamate", str(exc)[:120])
                self.schema_with_grounding = False
        # 1) ricerca web con risposta libera; 2) senza ricerca, trasformazione in JSON validato
        res = self._post({"contents": [{"role": "user", "parts": [{"text": prompt}]}], "tools": tools,
                          "generationConfig": {"temperature": 0.1}})
        n, urls = self._grounding(res)
        free = self._text(res)
        conv = self._post({"contents": [{"role": "user", "parts": [{"text":
            "Trasforma questa analisi in JSON secondo lo schema, senza aggiungere informazioni:\n\n" + free}]}],
            "generationConfig": cfg})
        return Reply(parse_results(self._text(conv)), searches=n, calls=2, sources=urls)


# ------------------------------------------------------------------ prompt e risposta

def build_prompt(items: list[dict], categories_text: str, grounding: bool) -> str:
    righe = "\n".join(json.dumps(i, ensure_ascii=False) for i in items)
    web = ("Usa la ricerca Google per capire che attività è davvero (nome commerciale, insegna, cosa vende) e "
           "indica gli URL usati in «fonti».") if grounding else "Non hai accesso al web: usa solo ciò che sai."
    return (
        "Sei un assistente per un budget familiare italiano. Per ogni esercente (ragione sociale come appare "
        "nell'estratto conto, città se nota, importo tipico arrotondato, tipo di operazione) indica il nome "
        "commerciale probabile, cosa fa davvero e la categoria.\n"
        f"{web}\n"
        "Scegli categoria e sottocategoria SOLO da questo elenco (scrivile esattamente così):\n"
        f"{categories_text}\n"
        "Se non sei ragionevolmente sicuro, metti confidenza bassa (sotto 0,7). Non inventare. "
        "Rispondi con un oggetto JSON {\"risultati\": [...]} con un elemento per ogni id.\n\n"
        f"Esercenti:\n{righe}")


def parse_results(text: str) -> list[dict]:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        data = json.loads(t)
    except ValueError as exc:
        raise AIError(f"risposta non in JSON: {t[:200]}") from exc
    res = data.get("risultati") if isinstance(data, dict) else None
    if not isinstance(res, list):
        raise AIError("JSON senza «risultati»")
    out = []
    for r in res:
        if not isinstance(r, dict) or not isinstance(r.get("id"), int):
            continue
        try:
            conf = float(r.get("confidenza"))
        except (TypeError, ValueError):
            conf = 0.0
        out.append({"id": r["id"], "brand": str(r.get("brand_probabile") or "")[:80] or None,
                    "ragione_sociale": str(r.get("ragione_sociale") or "")[:120] or None,
                    "activity": str(r.get("attivita") or "")[:160] or None,
                    "categoria": str(r.get("categoria") or "").strip(), "sottocategoria": str(r.get("sottocategoria") or "").strip(),
                    "confidence": max(0.0, min(1.0, conf)), "reason": str(r.get("motivazione") or "")[:300] or None,
                    "sources": [u for u in (r.get("fonti") or []) if isinstance(u, str) and u.startswith("https://")][:5]})
    return out


def category_catalog(conn: sqlite3.Connection) -> tuple[str, dict[tuple[str, str], int]]:
    """Elenco per il prompt («Categoria › Sottocategoria: aiuto») e mappa (categoria, sottocategoria) → id."""
    lines, idx = [], {}
    for r in conn.execute(
            "SELECT c.id, c.name, c.ai_hint, p.name pname FROM categories c JOIN categories p ON p.id=c.parent_id"
            " WHERE c.is_active=1 AND c.is_system=0 AND p.kind='expense' ORDER BY p.sort_order, c.sort_order"):
        lines.append(f"- {r['pname']} › {r['name']}" + (f": {r['ai_hint']}" if r["ai_hint"] else ""))
        idx[(r["pname"].casefold(), r["name"].casefold())] = r["id"]
    for r in conn.execute("SELECT id, name, ai_hint FROM categories c WHERE parent_id IS NULL AND is_system=0 AND kind='expense'"
                          " AND is_active=1 AND NOT EXISTS (SELECT 1 FROM categories x WHERE x.parent_id=c.id)"):
        lines.append(f"- {r['name']} › {r['name']}" + (f": {r['ai_hint']}" if r["ai_hint"] else ""))
        idx[(r["name"].casefold(), r["name"].casefold())] = r["id"]
    return "\n".join(lines), idx


def resolve_category(idx: dict, categoria: str, sotto: str) -> int | None:
    c, s = categoria.casefold().strip(), sotto.casefold().strip()
    if "›" in c and not s:
        c, s = (x.strip() for x in c.split("›", 1))
    return idx.get((c, s))


# ------------------------------------------------------------------ chiavi da inviare

def _items_for(conn: sqlite3.Connection, keys: list[str]) -> list[dict]:
    items = []
    for i, k in enumerate(keys, start=1):
        r = conn.execute(
            "SELECT MAX(location) city, MAX(op_kind) kind, AVG(ABS(amount_cents)) avg FROM transactions"
            " WHERE merchant_key=? AND op_kind IN (%s)" % ",".join("?" * len(AI_KINDS)), (k, *AI_KINDS)).fetchone()
        item = {"id": i, "chiave": mask_sensitive_text(k), "tipo": KIND_LABEL.get(r["kind"], "pagamento")}
        if r["city"]:
            item["citta"] = r["city"]
        if r["avg"]:
            item["importo"] = f"circa {max(1, round(r['avg'] / 100))} €"
        items.append(item)
    return items


def keys_new(conn: sqlite3.Connection, limit: int | None = None) -> list[str]:
    """Chiavi da rivedere, inviabili all'AI, senza alcuna regola o proposta: passaggio 1."""
    sql = ("SELECT t.merchant_key, COUNT(*) n FROM transactions t WHERE t.needs_review=1 AND t.source != 'system'"
           " AND t.merchant_key IS NOT NULL AND t.op_kind IN (%s)"
           " AND NOT EXISTS (SELECT 1 FROM merchant_rules m WHERE m.merchant_key=t.merchant_key)"
           " GROUP BY t.merchant_key ORDER BY n DESC, t.merchant_key" % ",".join("?" * len(AI_KINDS)))
    rows = conn.execute(sql + (f" LIMIT {int(limit)}" if limit else ""), AI_KINDS).fetchall()
    return [r[0] for r in rows]


def keys_uncertain(conn: sqlite3.Connection, min_conf: float, limit: int | None = None) -> list[str]:
    """Proposte AI senza ricerca web rimaste incerte (o con categoria non valida): passaggio 2."""
    rows = conn.execute(
        "SELECT m.merchant_key FROM merchant_rules m WHERE m.source='ai' AND m.status='da_rivedere' AND m.grounded=0"
        " AND (m.category_id IS NULL OR COALESCE(m.confidence,0) < ?)"
        " AND EXISTS (SELECT 1 FROM transactions t WHERE t.merchant_key=m.merchant_key AND t.needs_review=1)"
        " ORDER BY m.confidence, m.merchant_key" + (f" LIMIT {int(limit)}" if limit else ""), (min_conf,)).fetchall()
    return [r[0] for r in rows]


# ------------------------------------------------------------------ giro AI

@dataclass
class AIRun:
    pass1_keys: int = 0
    pass2_keys: int = 0
    saved: int = 0
    auto_applied: int = 0
    calls: int = 0
    searches: int = 0
    errors: list[str] = field(default_factory=list)
    stopped: str | None = None        # motivo dello stop (tetto raggiunto…)
    plan: dict = field(default_factory=dict)   # dry-run: cosa verrebbe inviato


def _save_batch(conn, keys, results, idx, cfg, grounded, extra_sources) -> tuple[int, int]:
    saved = auto = 0
    by_id = {r["id"]: r for r in results}
    from budget.core.db.connection import transaction
    with transaction(conn):
        for i, key in enumerate(keys, start=1):
            r = by_id.get(i)
            if r is None:
                continue          # niente risposta per questa chiave: si riproverà
            cat = resolve_category(idx, r["categoria"], r["sottocategoria"])
            sources = r["sources"] or (extra_sources[:3] if grounded else [])
            raw = f"{r['categoria']} › {r['sottocategoria']}".strip(" ›")
            if engine.save_ai_proposal(conn, key, brand=r["brand"], activity=r["activity"], category_id=cat,
                                       ai_category=raw or None, confidence=r["confidence"], reason=r["reason"],
                                       sources_json=json.dumps(sources), grounded=grounded):
                saved += 1
                thr = cfg["auto_apply_threshold"]
                if thr and cat and r["confidence"] >= thr:       # spento per impostazione predefinita
                    conn.execute("UPDATE merchant_rules SET status='confermata', updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')"
                                 " WHERE merchant_key=? AND source='ai'", (key,))
                    engine.apply_merchant_rule(conn, key)
                    auto += 1
    return saved, auto


def run_ai(conn: sqlite3.Connection, provider, cfg: dict, dry_run: bool = False) -> AIRun:
    out = AIRun()
    text, idx = category_catalog(conn)
    u = usage(conn)
    calls_left = max(0, cfg["daily_calls"] - u["calls"])
    searches_left = max(0, cfg["daily_searches"] - u["searches"]) if cfg["grounding"] else 0
    new = keys_new(conn)
    if dry_run:
        bs = max(1, cfg["batch_size"])
        out.plan = {"chiavi_nuove": len(new), "richieste_passaggio_1": -(-len(new) // bs),
                    "chiavi_incerte_ora": len(keys_uncertain(conn, cfg["min_confidence"])),
                    "ricerca_web": bool(cfg["grounding"]), "uso_oggi": u,
                    "esempio_dati_inviati": _items_for(conn, new[:2])}
        return out

    def batches(keys, size):
        for i in range(0, len(keys), max(1, size)):
            yield keys[i:i + max(1, size)]

    # passaggio 1: senza ricerca web
    for keys in batches(new, cfg["batch_size"]):
        if calls_left <= 0:
            out.stopped = f"tetto giornaliero di {cfg['daily_calls']} richieste raggiunto"
            break
        try:
            reply = provider.classify(_items_for(conn, keys), text, grounding=False)
        except AIRateLimited as exc:
            _add_usage(conn, calls=1, errors=1)
            out.errors.append(str(exc)[:200]); out.stopped = "limite di richieste dell'AI: riprovo al prossimo giro"
            break
        except AIError as exc:
            _add_usage(conn, calls=1, errors=1)
            out.errors.append(str(exc)[:200])
            continue
        calls_left -= reply.calls; out.calls += reply.calls
        s, a = _save_batch(conn, keys, reply.results, idx, cfg, False, [])
        _add_usage(conn, calls=reply.calls, keys=s)
        out.pass1_keys += len(keys); out.saved += s; out.auto_applied += a

    # passaggio 2: ricerca web solo per le chiavi incerte
    if cfg["grounding"] and not out.stopped:
        for keys in batches(keys_uncertain(conn, cfg["min_confidence"]), cfg["grounded_batch_size"]):
            if calls_left <= 0:
                out.stopped = f"tetto giornaliero di {cfg['daily_calls']} richieste raggiunto"
                break
            if searches_left < len(keys):      # stima prudente: almeno una ricerca per chiave
                out.stopped = f"tetto giornaliero di {cfg['daily_searches']} ricerche raggiunto"
                break
            try:
                reply = provider.classify(_items_for(conn, keys), text, grounding=True)
            except AIRateLimited as exc:
                _add_usage(conn, calls=1, errors=1)
                out.errors.append(str(exc)[:200]); out.stopped = "limite di richieste dell'AI: riprovo al prossimo giro"
                break
            except AIError as exc:
                _add_usage(conn, calls=1, errors=1)
                out.errors.append(str(exc)[:200])
                continue
            calls_left -= reply.calls; searches_left -= reply.searches
            out.calls += reply.calls; out.searches += reply.searches
            s, a = _save_batch(conn, keys, reply.results, idx, cfg, True, reply.sources)
            _add_usage(conn, calls=reply.calls, searches=reply.searches, keys=s)
            out.pass2_keys += len(keys); out.saved += s; out.auto_applied += a
    return out


def build_provider(settings, cfg: dict):
    return GeminiProvider(settings.get("BUDGET_GEMINI_API_KEY") or "", cfg["model"], cfg["timeout_seconds"], cfg["max_retries"])
