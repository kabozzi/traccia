"""Livello 3: proposte AI per le chiavi esercente sconosciute.

- Una richiesta per gruppo di chiavi DISTINTE (mai una per movimento).
- All'AI vanno SOLO: chiave esercente, città, importo arrotondato, tipo di operazione (carta / addebito
  diretto). Mai IBAN, carte, nomi di persone (i bonifici non vengono mai inviati), saldi o dati del conto.
- Passaggio 1 senza ricerca web; passaggio 2 con ricerca Google (grounding) solo per le chiavi rimaste
  incerte (confidenza < soglia o categoria non valida), entro un tetto giornaliero di ricerche.
- Le proposte restano «da_rivedere» (salvo auto_apply_threshold) e non toccano MAI le regole manuali.
- Se l'AI non risponde, nulla viene salvato per quelle chiavi: si riprova al giro successivo.
- La chiave API resta sul server (BUDGET_GEMINI_API_KEY in .env): non arriva mai al browser.
- Ogni chiamata passa dal guardiano comune (budget.core.ai_guard): sospensione, tetti, pausa, contatori.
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

from budget.core import ai_guard
from budget.core.ai_guard import AIBlocked, AIError, AIRateLimited, AITransient  # noqa: F401 (usati anche da chi importa questo modulo)
from budget.core.categorize import engine
import unicodedata

from budget.core.categorize.merchant_key import AI_KINDS, CARD, SDD, ai_exclusion, paypal_private_name
from budget.core.masking import mask_sensitive_text

log = logging.getLogger(__name__)

DEFAULTS = {"enabled": False, "model": "gemini-3.8-flash", "grounding": False, "daily_calls": 50,
            "daily_searches": 100, "batch_size": 10, "grounded_batch_size": 5, "min_confidence": 0.7,
            "auto_apply_threshold": 0, "timeout_seconds": 60, "max_retries": 3, "job_enabled": True,
            "fallback_model": "", **ai_guard.OVERLOAD_DEFAULTS, **ai_guard.FREE_DEFAULTS}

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


# ------------------------------------------------------------------ configurazione e uso

def ai_settings(settings) -> dict:
    """Impostazioni [ai] con i limiti DAVVERO applicati. Con free_only: niente ricerca web, tetto ridotto.
    I valori scritti in config.toml restano in `configured_*` (per mostrarli nella pagina «Uso AI»)."""
    cfg = dict(DEFAULTS)
    cfg.update(settings.section("ai") if settings is not None else {})
    for k in ("daily_calls", "daily_searches", "batch_size", "grounded_batch_size", "timeout_seconds", "max_retries",
              "free_daily_calls"):
        cfg[k] = max(0, int(cfg[k]))
    for k in ("min_confidence", "auto_apply_threshold", "free_min_interval_seconds"):
        cfg[k] = float(cfg[k] or 0)
    cfg["free_only"] = bool(cfg["free_only"])
    cfg["fallback_model"] = str(cfg.get("fallback_model") or "").strip()
    for k in ("overload_pause_minutes", "overload_max_pauses"):
        cfg[k] = max(1, int(cfg[k]))
    cfg["configured_daily_calls"], cfg["configured_grounding"] = cfg["daily_calls"], bool(cfg["grounding"])
    lim = ai_guard.limits(cfg)
    cfg["grounding"], cfg["daily_searches"], cfg["daily_calls"] = lim["grounding"], lim["daily_searches"], lim["daily_calls"]
    return cfg


def usage(conn: sqlite3.Connection, day: str | None = None) -> dict:
    """Uso di oggi (giorno della quota: ora del Pacifico)."""
    return ai_guard.usage(conn, day)


def usage_tokens(res: dict) -> tuple[int, int]:
    """(token inviati, token ricevuti) da usageMetadata della risposta Gemini; 0 se mancano."""
    meta = res.get("usageMetadata") if isinstance(res, dict) else None
    meta = meta if isinstance(meta, dict) else {}

    def n(key):
        try:
            return max(0, int(meta.get(key) or 0))
        except (TypeError, ValueError):
            return 0
    return n("promptTokenCount"), n("candidatesTokenCount")


# ------------------------------------------------------------------ fornitori

@dataclass
class Reply:
    results: list[dict]
    searches: int = 0
    calls: int = 1
    sources: list[str] = field(default_factory=list)   # fonti della ricerca web (grounding)
    tokens_in: int = 0      # usageMetadata.promptTokenCount (sommati se le chiamate sono più d'una)
    tokens_out: int = 0     # usageMetadata.candidatesTokenCount


class FakeProvider:
    """Fornitore FINTO per test e prove: risposte deterministiche da parole chiave, nessuna rete."""
    RULES = [
        (r"super|market|conad|coop|esselunga|lidl|eurospin|carrefour|despar", "Spesa alimentare", "Supermercato", 0.93),
        (r"farmac", "Salute", "Farmacia", 0.95), (r"benzin|carbur|q8|eni|esso|tamoil|ip ", "Trasporti", "Carburante", 0.9),
        (r"bar|caff", "Bar e ristoranti", "Bar e caffè", 0.8), (r"pizz|ristor|trattor|osteria", "Bar e ristoranti", "Ristoranti", 0.85),
        (r"enel|hera|a2a|iren|edison|energia", "Bollette e utenze", "Luce", 0.75), (r"tim|vodafone|wind|iliad|fastweb", "Bollette e utenze", "Internet e telefono", 0.9),
        (r"amzn|amazon", "Acquisti", "Online", 0.6), (r"veterin|pet|zoo", "Animali", "Cibo e accessori", 0.8),
    ]

    def __init__(self, fail: bool = False, rate_limit_after: int | None = None, usage_metadata: dict | None = None,
                 transient_failures: int = 0, overloaded_models: tuple = ()):
        """`rate_limit_after=N`: dalla richiesta N+1 risponde 429 (0 = subito). `usage_metadata`: il blocco
        usageMetadata che Gemini allegherebbe a ogni risposta (None = assente, token contati 0).
        `transient_failures=N`: le prime N richieste falliscono con un 503 simulato (-1 = sempre).
        `overloaded_models`: i modelli che rispondono sempre 503 (None = il modello principale)."""
        self.fail, self.requests = fail, []
        self.rate_limit_after, self.usage_metadata = rate_limit_after, usage_metadata
        self.transient_failures, self.overloaded_models = transient_failures, tuple(overloaded_models)

    def classify(self, items: list[dict], categories_text: str, grounding: bool, model: str | None = None) -> Reply:
        self.requests.append({"items": items, "grounding": grounding, "model": model})
        if self.rate_limit_after is not None and len(self.requests) > self.rate_limit_after:
            raise AIRateLimited("HTTP 429: fornitore finto, quota esaurita (simulata)")
        if (self.transient_failures < 0 or len(self.requests) <= self.transient_failures
                or model in self.overloaded_models):
            raise AITransient('HTTP 503: {\n  "error": {\n    "code": 503,\n    "message": "fornitore finto sovraccarico (simulato)",'
                              '\n    "status": "UNAVAILABLE"\n  }\n}', status=503)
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
        t_in, t_out = usage_tokens({"usageMetadata": self.usage_metadata})
        return Reply(parse_results(json.dumps({"risultati": out})), searches=len(items) if grounding else 0,
                     tokens_in=t_in, tokens_out=t_out)


class GeminiProvider:
    """Google Gemini via REST (nessuna libreria esterna). Chiamato SOLO dal server."""
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, model: str, timeout: int = 60, max_retries: int = 3, sleep=time.sleep,
                 free_only: bool = False, min_delay: float = 0.0):
        """`free_only`: nessun nuovo tentativo dopo un 429 (deciderà il guardiano: sospensione fino al reset).
        `min_delay`: attesa minima tra un tentativo e il successivo (per restare sotto il limite al minuto).
        build_provider() li imposta sempre dalla configurazione."""
        if not api_key:
            raise AIError("manca BUDGET_GEMINI_API_KEY in .env")
        self.key, self.model, self.timeout, self.max_retries, self.sleep = api_key, model, timeout, max_retries, sleep
        self.free_only, self.min_delay = free_only, max(0.0, float(min_delay))
        self.schema_with_grounding = True   # se la prima prova dice di no, si passa a due chiamate

    @staticmethod
    def _error_text(code: int, body: str) -> str:
        """«HTTP 503: messaggio di Google» su una riga sola (dal JSON d'errore, se c'è), al massimo 200 caratteri."""
        try:
            msg = json.loads(body)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = body
        return ai_guard.one_line(f"HTTP {code}: {msg}", 200)

    def _post(self, body: dict, model: str | None = None) -> dict:
        data = json.dumps(body).encode()
        name = urllib.parse.quote(model or self.model, safe="-._")
        req = urllib.request.Request(self.URL.format(model=name), data=data, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        delay = 2.0

        def fail(cls, text, attempt, cause, status=None):
            err = cls(text, status) if cls is AITransient else cls(text)
            err.calls = attempt + 1          # richieste davvero partite: contano tutte nel tetto
            raise err from cause

        transient = (500, 502, 503, 504)
        retry_codes = transient if self.free_only else (429, *transient)
        for attempt in range(self.max_retries + 1):
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    res = json.loads(resp.read() or b"{}")
                    res["_requests"] = attempt + 1
                    log.info("Gemini HTTP 200 in %.1f s (tentativo %s)", time.monotonic() - t0, attempt + 1)
                    return res
            except urllib.error.HTTPError as exc:
                text = exc.read().decode("utf-8", "replace")[:500]
                log.info("Gemini HTTP %s in %.1f s (tentativo %s)", exc.code, time.monotonic() - t0, attempt + 1)
                if exc.code in retry_codes and attempt < self.max_retries:
                    wait = max(float(exc.headers.get("Retry-After") or delay), self.min_delay)
                    log.warning("Gemini HTTP %s: riprovo tra %.0f s", exc.code, wait)
                    self.sleep(min(wait, 60))
                    delay *= 2
                    continue
                if exc.code == 429:
                    fail(AIRateLimited, self._error_text(429, text), attempt, exc)
                if exc.code in transient:
                    fail(AITransient, self._error_text(exc.code, text), attempt, exc, exc.code)
                fail(AIError, self._error_text(exc.code, text), attempt, exc)
            except (urllib.error.URLError, TimeoutError) as exc:
                log.info("Gemini errore di rete in %.1f s (tentativo %s): %s", time.monotonic() - t0, attempt + 1,
                         type(exc).__name__)
                if attempt < self.max_retries:
                    self.sleep(max(delay, self.min_delay))
                    delay *= 2
                    continue
                fail(AITransient, ai_guard.one_line(f"rete: {exc}"), attempt, exc)
        raise AIError("nessuna risposta")

    @staticmethod
    def _reply(results, *responses, **kw) -> Reply:
        """Reply con richieste HTTP e token sommati su tutte le risposte usate."""
        tok = [usage_tokens(r) for r in responses]
        return Reply(results, calls=sum(int(r.get("_requests", 1)) for r in responses),
                     tokens_in=sum(t[0] for t in tok), tokens_out=sum(t[1] for t in tok), **kw)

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

    def classify(self, items: list[dict], categories_text: str, grounding: bool, model: str | None = None) -> Reply:
        """`model`: usa questo modello al posto di quello principale (modello di riserva dopo un 503)."""
        prompt = build_prompt(items, categories_text, grounding)
        cfg = {"responseMimeType": "application/json", "responseSchema": RESULT_SCHEMA, "temperature": 0.1}
        if not grounding:
            res = self._post({"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": cfg}, model)
            return self._reply(parse_results(self._text(res)), res)
        tools = [{"google_search": {}}]
        if self.schema_with_grounding:
            try:
                res = self._post({"contents": [{"role": "user", "parts": [{"text": prompt}]}], "tools": tools,
                                  "generationConfig": cfg})
                n, urls = self._grounding(res)
                return self._reply(parse_results(self._text(res)), res, searches=n, sources=urls)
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
        return self._reply(parse_results(self._text(conv)), res, conv, searches=n, sources=urls)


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
        "Elenco delle categorie ammesse, una per riga nella forma «- Categoria › Sottocategoria» (dopo i due punti, "
        "quando c'è, c'è solo una spiegazione: NON fa parte del nome):\n"
        f"{categories_text}\n"
        "Regole per i campi (obbligatorie):\n"
        "- «categoria»: SOLO il nome della categoria principale, cioè il testo prima di «›», copiato esattamente.\n"
        "- «sottocategoria»: SOLO il nome della sottocategoria, cioè il testo dopo «›» e prima degli eventuali due "
        "punti, copiato esattamente. Mai il percorso intero, mai «›», mai la spiegazione.\n"
        "- Esempio corretto per la riga «- Trasporti › Parcheggi e pedaggi»: "
        "{\"categoria\": \"Trasporti\", \"sottocategoria\": \"Parcheggi e pedaggi\"}. "
        "Sbagliato: {\"categoria\": \"Trasporti\", \"sottocategoria\": \"Trasporti › Parcheggi e pedaggi\"}.\n"
        "- Usa solo coppie presenti nell'elenco: non inventare categorie o sottocategorie nuove.\n"
        "- Se non è chiaro che attività è, NON indovinare: metti «categoria»: \"Altro\", «sottocategoria»: \"\" e "
        "confidenza sotto 0,5 (la proposta resterà senza categoria e deciderà la persona).\n"
        "- Associazioni, gruppi di volontariato, parrocchie ed enti: se è chiaro cosa è stato pagato scegli quella "
        "voce (per esempio un corso sportivo → la voce dello sport); altrimenti usa la voce dell'elenco dedicata ad "
        "associazioni e volontariato o alle donazioni, se c'è. Spiega la scelta in «motivazione».\n"
        "- Negli altri casi, se non sei ragionevolmente sicuro metti confidenza sotto 0,7. «motivazione»: una frase breve.\n"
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
    """Elenco per il prompt («Categoria › Sottocategoria: aiuto») e mappa (categoria, sottocategoria) → id.
    Le categorie «fuori dai totali» non ci sono mai: le sceglie solo l'utente."""
    lines, idx = [], {}
    for r in conn.execute(
            "SELECT c.id, c.name, c.ai_hint, p.name pname FROM categories c JOIN categories p ON p.id=c.parent_id"
            " WHERE c.is_active=1 AND c.is_system=0 AND p.kind='expense' AND p.off_totals=0 AND c.off_totals=0"
            " ORDER BY p.sort_order, c.sort_order"):
        lines.append(f"- {r['pname']} › {r['name']}" + (f": {r['ai_hint']}" if r["ai_hint"] else ""))
        idx[(r["pname"].casefold(), r["name"].casefold())] = r["id"]
    for r in conn.execute("SELECT id, name, ai_hint FROM categories c WHERE parent_id IS NULL AND is_system=0 AND kind='expense'"
                          " AND off_totals=0 AND is_active=1 AND NOT EXISTS (SELECT 1 FROM categories x WHERE x.parent_id=c.id)"):
        lines.append(f"- {r['name']} › {r['name']}" + (f": {r['ai_hint']}" if r["ai_hint"] else ""))
        idx[(r["name"].casefold(), r["name"].casefold())] = r["id"]
    return "\n".join(lines), idx


def _squash(text: str) -> str:
    """Solo lettere e cifre, senza accenti né maiuscole: «Parcheggi e Pedaggi» e «parcheggi-e-pedaggi» coincidono."""
    t = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().casefold()
    return re.sub(r"[^a-z0-9]+", "", t)


def resolve_category(idx: dict, categoria: str, sotto: str) -> int | None:
    """Id della sottocategoria per la coppia (categoria, sottocategoria) dell'elenco, oppure None.
    Tollera ciò che i modelli scrivono davvero: percorso intero nella sottocategoria («Trasporti › Pedaggi»),
    separatori diversi (›, >, /, -), maiuscole, spazi, accenti, la spiegazione dopo i due punti.
    Vale solo una coppia ESISTENTE e una sola: altrimenti la proposta resta senza categoria."""
    a, b = (_squash(str(x or "").split(":", 1)[0]) for x in (categoria, sotto))
    if not a and not b:
        return None
    found = set()
    for (pname, cname), cid in idx.items():
        p, c = _squash(pname), _squash(cname)
        path = p + c
        if ((a == p and b == c)                              # il caso giusto
                or (b == path and a in ("", p, path))        # percorso intero nella sottocategoria
                or (a == path and b in ("", c, path))        # percorso intero nella categoria
                or (b == p + path and a in ("", p))          # «Trasporti › Trasporti › Pedaggi»
                or (p == c and a == p and b == "")):         # categoria senza sottocategorie
            found.add(cid)
    return found.pop() if len(found) == 1 else None


def split_raw_category(raw: str | None) -> tuple[str, str]:
    """Il testo grezzo salvato in merchant_rules.ai_category («categoria › sottocategoria») nelle sue due parti."""
    c, _, s2 = str(raw or "").partition(" › ")
    return c.strip(), s2.strip()


def relink_proposals(conn: sqlite3.Connection) -> list[dict]:
    """Ricollega alla categoria le proposte AI rimaste senza, usando il testo grezzo già salvato.
    NESSUNA chiamata all'AI. Tocca solo proposte con source='ai' e stato da_rivedere."""
    _, idx = category_catalog(conn)
    out = []
    rows = conn.execute("SELECT merchant_key, brand, ai_category, confidence, category_id FROM merchant_rules"
                        " WHERE source='ai' AND status='da_rivedere' AND ai_category IS NOT NULL ORDER BY merchant_key").fetchall()
    for r in rows:
        cat = r["category_id"]
        linked = False
        if cat is None:
            cat = resolve_category(idx, *split_raw_category(r["ai_category"]))
            if cat is not None:
                conn.execute("UPDATE merchant_rules SET category_id=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')"
                             " WHERE merchant_key=? AND source='ai' AND status='da_rivedere' AND category_id IS NULL",
                             (cat, r["merchant_key"]))
                linked = True
        out.append({"key": r["merchant_key"], "brand": r["brand"], "raw": r["ai_category"], "confidence": r["confidence"],
                    "category_id": cat, "linked_now": linked})
    return out


PAYPAL_PRIVATE = "privato PayPal"
EXCLUSION_LABELS = {"banca": "operazioni interne della banca", "paypal": "PayPal generico",
                    PAYPAL_PRIVATE: "pagamenti PayPal a privati"}


def exclusion(conn: sqlite3.Connection, key: str | None) -> str | None:
    """Motivo per cui una chiave non va all'AI: «banca», «paypal» (dalla sola chiave) oppure «privato PayPal»,
    cioè una chiave nata dal nome arrivato da PayPal quando il pagamento è verso una persona privata.
    Le chiavi da carta o addebito diretto (anche con nome e cognome: ditte individuali) non sono toccate."""
    why = ai_exclusion(key)
    if why or not key:
        return why
    for (name,) in conn.execute(
            "SELECT DISTINCT e.merchant FROM enrichments e JOIN transactions t ON t.id = e.matched_tx_id"
            " WHERE t.merchant_key = ? AND e.merchant IS NOT NULL", (key,)):
        if paypal_private_name(name):
            return PAYPAL_PRIVATE
    return None


def purge_excluded(conn: sqlite3.Connection) -> list[dict]:
    """Cancella le proposte AI (source='ai', stato da_rivedere) delle chiavi che all'AI non devono andare.
    Mai regole manuali, mai proposte già confermate."""
    out = []
    for r in conn.execute("SELECT merchant_key, brand, ai_category FROM merchant_rules"
                          " WHERE source='ai' AND status='da_rivedere' ORDER BY merchant_key").fetchall():
        why = exclusion(conn, r["merchant_key"])
        if why:
            conn.execute("DELETE FROM merchant_rules WHERE merchant_key=? AND source='ai' AND status='da_rivedere'",
                         (r["merchant_key"],))
            out.append({"key": r["merchant_key"], "brand": r["brand"], "raw": r["ai_category"], "why": why})
    return out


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
    keys = [r[0] for r in conn.execute(sql, AI_KINDS).fetchall() if not exclusion(conn, r[0])]
    return keys[:int(limit)] if limit else keys


def keys_excluded(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Chiavi da rivedere che NON vanno all'AI, per motivo («banca», «paypal», «privato PayPal»)."""
    out: dict[str, list[str]] = {}
    for (k,) in conn.execute("SELECT DISTINCT merchant_key FROM transactions WHERE needs_review=1 AND source != 'system'"
                             " AND merchant_key IS NOT NULL AND op_kind IN (%s) ORDER BY merchant_key"
                             % ",".join("?" * len(AI_KINDS)), AI_KINDS):
        why = exclusion(conn, k)
        if why:
            out.setdefault(why, []).append(k)
    return out


def excluded_counts(conn: sqlite3.Connection) -> list[dict]:
    """Per la pagina «Uso AI»: quanti esercenti da rivedere non vengono inviati all'AI, per motivo. Mai i nomi."""
    return [{"reason": why, "label": EXCLUSION_LABELS.get(why, why), "count": len(ks)}
            for why, ks in sorted(keys_excluded(conn).items())]


def keys_uncertain(conn: sqlite3.Connection, min_conf: float, limit: int | None = None) -> list[str]:
    """Proposte AI senza ricerca web rimaste incerte (o con categoria non valida): passaggio 2."""
    rows = conn.execute(
        "SELECT m.merchant_key FROM merchant_rules m WHERE m.source='ai' AND m.status='da_rivedere' AND m.grounded=0"
        " AND (m.category_id IS NULL OR COALESCE(m.confidence,0) < ?)"
        " AND EXISTS (SELECT 1 FROM transactions t WHERE t.merchant_key=m.merchant_key AND t.needs_review=1)"
        " ORDER BY m.confidence, m.merchant_key", (min_conf,)).fetchall()
    keys = [r[0] for r in rows if not exclusion(conn, r[0])]
    return keys[:int(limit)] if limit else keys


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


def run_ai(conn: sqlite3.Connection, provider, cfg: dict, dry_run: bool = False, guard: ai_guard.Guard | None = None,
           max_requests: int | None = None) -> AIRun:
    """`max_requests`: al massimo N richieste all'API in QUESTO giro (comprese quelle fallite), sempre entro il
    guardiano e il tetto giornaliero. None = nessun limite per giro (vale solo il tetto giornaliero)."""
    out = AIRun()
    if max_requests is not None:
        max_requests = max(0, int(max_requests))
    text, idx = category_catalog(conn)
    g = guard or ai_guard.Guard(conn, cfg)
    lim = g.limits                          # limiti davvero applicati (con free_only: niente ricerca web)
    new = keys_new(conn)
    if dry_run:
        bs = max(1, cfg["batch_size"])
        need, cap = -(-len(new) // bs), lim["daily_calls"]
        covered = sum(conn.execute("SELECT COUNT(*) FROM transactions WHERE needs_review=1 AND merchant_key=?", (k,)).fetchone()[0]
                      for k in new)
        out.plan = {"chiavi_nuove": len(new), "richieste_passaggio_1": need, "movimenti_coperti": covered,
                    "esercenti_per_richiesta": bs, "giorni_stimati": (-(-need // cap) if cap > 0 else None),
                    "max_richieste_giro": max_requests,
                    "escluse": {why: len(ks) for why, ks in keys_excluded(conn).items()},
                    "chiavi_incerte_ora": len(keys_uncertain(conn, cfg["min_confidence"])),
                    "ricerca_web": lim["grounding"], "solo_gratuito": lim["free_only"],
                    "tetto_richieste": lim["daily_calls"], "uso_oggi": g.used(),
                    "esempio_dati_inviati": _items_for(conn, new[:2])}
        return out

    def batches(keys, size):
        for i in range(0, len(keys), max(1, size)):
            yield keys[i:i + max(1, size)]

    done = 0          # richieste all'API partite in questo giro (anche quelle finite in errore)

    def one_pass(all_keys, size, grounding) -> None:
        nonlocal done
        for keys in batches(all_keys, size):
            retried, model = False, None       # model: None = principale; dopo un 503 il modello di riserva, se impostato
            while True:
                if max_requests is not None and done >= max_requests:      # vale anche per i nuovi tentativi
                    out.stopped = f"limite di {max_requests} richieste per questo giro raggiunto"
                    return
                reply = None
                try:  # il guardiano controlla sospensione, tetti e pausa PRIMA, e registra l'esito DOPO: OGNI tentativo
                    extra = {"model": model} if model else {}
                    reply = g.call(lambda: provider.classify(_items_for(conn, keys), text, grounding=grounding, **extra),
                                   feature="categorizzazione" + (f" [{model}]" if model else ""), grounding=grounding,
                                   searches=len(keys) if grounding else 0)
                except AIBlocked as exc:
                    out.stopped = str(exc)
                    return
                except AIRateLimited as exc:
                    done += max(1, exc.calls)
                    out.errors.append(ai_guard.one_line(exc))
                    until = ai_guard.suspended_until(conn, g.now())
                    out.stopped = (f"limite di richieste dell'AI: sospesa fino alle {ai_guard.local_str(until)} (ora italiana)"
                                   if until else "limite di richieste dell'AI: riprovo al prossimo giro")
                    return
                except AITransient as exc:
                    done += max(1, exc.calls)
                    out.errors.append(ai_guard.one_line(exc))
                    overloaded = getattr(exc, "status", None) == 503
                    if lim["free_only"] and not retried:       # solo gratuito: al massimo UN nuovo tentativo, dal guardiano
                        retried = True
                        if overloaded and cfg.get("fallback_model") and not grounding:
                            model = cfg["fallback_model"]      # il nuovo tentativo usa il modello di riserva
                        if max_requests is None or done < max_requests:
                            try:
                                g.check(grounding, len(keys) if grounding else 0)
                            except AIBlocked:
                                pass                           # tetto raggiunto: niente nuovo tentativo (vedi sotto)
                            else:
                                continue
                    if lim["free_only"] and overloaded:        # 503 definitivo per questa richiesta: pausa salvata nel database
                        ai_guard.pause_overload(conn, cfg, g.now())
                        out.stopped = f"AI {ai_guard.block_label(conn, g.now())} (ora italiana)"
                        return
                except AIError as exc:
                    done += max(1, exc.calls)
                    out.errors.append(ai_guard.one_line(exc))
                break
            if reply is None:
                continue          # gruppo non riuscito: quelle chiavi si riprovano al prossimo giro
            done += reply.calls
            out.calls += reply.calls; out.searches += reply.searches
            s, a = _save_batch(conn, keys, reply.results, idx, cfg, grounding, reply.sources if grounding else [])
            ai_guard.add_usage(conn, keys=s, now=g.now())
            out.saved += s; out.auto_applied += a
            if grounding:
                out.pass2_keys += len(keys)
            else:
                out.pass1_keys += len(keys)

    one_pass(new, cfg["batch_size"], False)                       # passaggio 1: senza ricerca web
    if lim["grounding"] and not out.stopped:                      # passaggio 2: ricerca web solo per le chiavi incerte
        one_pass(keys_uncertain(conn, cfg["min_confidence"]), cfg["grounded_batch_size"], True)
    return out


def build_provider(settings, cfg: dict):
    lim = ai_guard.limits(cfg)
    # solo gratuito: il fornitore NON riprova da solo. Ogni tentativo (anche dopo un 503) riparte da run_ai e passa
    # dal guardiano, così conta nel tetto giornaliero e in --max-richieste
    retries = 0 if lim["free_only"] else cfg["max_retries"]
    return GeminiProvider(settings.get("BUDGET_GEMINI_API_KEY") or "", cfg["model"], cfg["timeout_seconds"], retries,
                          free_only=lim["free_only"], min_delay=lim["min_interval"])
