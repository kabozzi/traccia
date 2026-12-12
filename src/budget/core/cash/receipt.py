"""Scontrini (documento commerciale) pagati in CONTANTI: dal testo riconosciuto sul telefono ai dati della spesa.

Arriva solo il testo (la foto resta sul telefono) e non viene mai salvato: se ne ricavano totale, data e ora,
esercente, partita IVA e metodo di pagamento. Serve solo per i contanti: un pagamento elettronico arriva già dalla
banca e registrarlo qui lo conterebbe due volte.

Riservatezza: prima di ogni uso il testo viene mascherato (codici fiscali, carte, codici di autorizzazione); i nomi
di persone non vengono mai estratti. All'AI vanno solo ragione sociale, partita IVA, città e totale arrotondato.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from budget.core.categorize.merchant_key import key_for_text, paypal_private_name
from budget.core.masking import mask_sensitive_text

CASH, ELECTRONIC, MIXED, UNKNOWN = "contanti", "elettronico", "misto", "sconosciuto"
SOURCE = "scontrino"
MAX_TEXT = 12000
ELECTRONIC_MESSAGE = ("Questo scontrino risulta pagato con carta o pagamento elettronico: la spesa arriverà dalla banca, "
                      "non va registrata nei contanti")

_AMOUNT = re.compile(r"(?<![\d,.])(-\s?)?(\d{1,3}(?:[.\s]\d{3})+|\d{1,6})\s?[,.]\s?(\d{2})(?![\d])(\s?-)?")
_CF = re.compile(r"\b[A-Z]{6}\d{2}[A-EHLMPRST]\d{2}[A-Z]\d{3}[A-Z]\b", re.I)          # codice fiscale di una persona
_CF_LABEL = re.compile(r"(?i)\b(C\.?\s?F\.?|COD(?:ICE)?\.?\s*FISC(?:ALE)?\.?)([ \t]*(?:CLIENTE|ACQUIRENTE)?[ \t]*[:.]?[ \t]*)([A-Z0-9]{11,16})\b")
_AUTH = re.compile(r"(?i)\b(AUT(?:ORIZZ(?:AZIONE)?)?\.?|COD(?:ICE)?\.?\s*AUT\w*\.?|AUTH(?:\.?\s*CODE)?|A\.?I\.?D\.?|T\.?I\.?D\.?|"
                   r"TERMINALE?|STAN|ESERCENTE\s*N\.?|PAN)([ \t]*[:.]?[ \t]*)([A-Z0-9*]{4,20})\b")
_MASKED_PAN = re.compile(r"(?<![A-Za-z])[*Xx#•]{2,}[ -]?[*Xx#•\d -]{0,16}\d{3,4}")
_LONG_NUMBER = re.compile(r"(?<![\d,.])\d(?:[ -]?\d){12,18}(?![\d,.])")       # numeri di carta (anche con spazi), codici lunghi
_PERSON_TAIL = re.compile(r"(?i)\s+di\s+[A-ZÀ-Ù][\w'À-ù]+(?:\s+[A-ZÀ-Ù][\w'À-ù]+){1,2}(?:\s*&\s*C\.?)?\s*$")
_VAT = re.compile(r"(?i)(?:P\.?\s?(?:ART(?:ITA)?\.?)?\s?[I1L]\.?\s?V\.?\s?A\.?|PARTITA\s+[I1L]VA|P\.?\s?I\.?)\s*[:.]?\s*(?:IT)?\s*((?:[\dOoIl]\s?){11})(?![\dOoIl])")
_DATE = re.compile(r"(?<!\d)(\d{1,2})\s?[-/.]\s?(\d{1,2})\s?[-/.]\s?(\d{4}|\d{2})(?!\d)(?:\D{0,6}?(\d{1,2})\s?[:.]\s?(\d{2})(?!\d))?")
_CITY = re.compile(r"(?<!\d)(\d{5})\s+([A-Za-zÀ-ù' .-]{2,40}?)\s*(?:\(?\b([A-Z]{2})\b\)?)?\s*$")
_ADDRESS = re.compile(r"(?i)^\s*(via|viale|v\.le|piazza|p\.zza|p\.za|corso|c\.so|largo|strada|s\.s\.|loc\.|localit|vicolo|contrada|"
                      r"borgo|galleria|lungo)\b")
_LEGAL = re.compile(r"(?i)\b(s\.?\s?r\.?\s?l\.?\s?s?\.?|s\.?\s?p\.?\s?a\.?|s\.?\s?n\.?\s?c\.?|s\.?\s?a\.?\s?s\.?|soc\.?\s*coop\.?|scarl|srls)(?=\s|$)")
_NOT_NAME = re.compile(r"(?i)documento\s+commerciale|di\s+vendita|prestazione|scontrino|descrizione|prezzo|ricevuta|"
                       r"p\.?\s?iva|partita\s+iva|c\.?\s?f\.?\b|tel\b|telefono|www\.|@|benvenut|grazie|arrivederci|cassa\b|"
                       r"operatore|cassier|euro\b|totale")

# parole che in testa a uno scontrino indicano un'attività e non una persona («Caffetteria delle Prove», «Il Fornaio»)
_SHOP_WORD = re.compile(r"(?i)\b(?:il|lo|la|i|gli|le|l'|del|dello|della|dei|degli|delle|al|allo|alla|ai|alle|da|dal|dalla|e|ed|in|"
                        r"\w+eria|\w+ificio|forno|fornaio|mercato|mercatino|supermercat[oi]|ipermercat[oi]|alimentari|"
                        r"ortofrutta|frutta|verdura|tabacchi|tabaccheria|edicola|chiosco|banco|bottega|antica|antico|"
                        r"nuov[oa]|centro|centrale|stazione|parafarmacia|erboristeria|ottica|fiorista|fiori|vini|vino|pane|"
                        r"carni|pesce|gastronomia|rosticceria|distributore|carburanti|lavasecco|parrucchier[ei]|"
                        r"estetica|benzina|market|minimarket|discount|brico|agraria|vivaio|giocattoli|profumi)\b")

# etichette (con gli scambi tipici dell'OCR: 0/O, 1/I/L)
_T = r"T[O0]T[A4][LI1]E"
_TOTAL_FULL = re.compile(rf"(?i)\b{_T}\s+C[O0]MP[LI1]ESS[I1]V[O0]\b")
_TOTAL = re.compile(rf"(?i)(?<![A-Z]){_T}\b(?:\s*(?:EUR[O0]?|€))?")
_TOTAL_SKIP = re.compile(rf"(?i)SUB\s?-?\s?{_T}|{_T}\s+(?:IVA|IMPOSTA|SC[O0]NT|PEZZ|ARTIC|PUNT|RISPARM|N\.|NUMERO|RESO)")
_PAID = re.compile(r"(?i)\bIMP[O0]RT[O0]\s+PAGAT[O0]\b")
_CASH = re.compile(r"(?i)\b(?:PAGAMENT[O0]\s+)?C[O0]NTANT[EI1]\b|\bCASH\b")
_CHANGE = re.compile(r"(?i)\bREST[O0]\b")
_ELEC = re.compile(r"(?i)\bPAGAMENT[O0]\s+E[LI1]ETTR[O0]N[I1]C[O0]\b|\bCARTA\b|\bBANC[O0]MAT\b|\bP[O0]S\b|\bSATISPAY\b|\bCREDIT[O0]\b|"
                   r"\bDEBIT[O0]\b|\bVISA\b|\bMASTERCARD\b|\bMAESTR[O0]\b|\bAMEX\b|\bAMERICAN\s+EXPRESS\b|\bNEXI\b|\bC[O0]NTACTLESS\b|"
                   r"\bAPPLE\s?PAY\b|\bG[O0]{2}GLE\s?PAY\b|\bPAYPAL\b|\bBUON[I1O0]\s+PAST[O0I1]\b|\bTICKET\b|\bELETTR[O0]N[I1]C[O0]\b")
_ELEC_SKIP = re.compile(r"(?i)FEDELT|CLUB|PUNTI|SOCI[O0]\b|TESSERA|CARTA\s+(?:REGAL|IGIEN|FORN|CUCIN|DA|STAGN)|SC[O0]NT[O0]\s+CARTA")
_UNPAID = re.compile(r"(?i)\bN[O0]N\s+R[I1]SC[O0]SS[O0]\b")
_RETURN = re.compile(r"(?i)\bRES[O0]\b(?!\s*:?\s*\d{1,2}\s?%)|\bRES[O0]\s+MERCE\b|D[I1]\s+RES[O0]\b|\bR[I1]MB[O0]RS[O0]\b")
_VOID = re.compile(r"(?i)\bANNULL[O0]\b|\bANNULLAMENT[O0]\b|\bANNULLAT[O0A]\b|\bSTORN[O0]\b")
_ITEM_SKIP = re.compile(rf"(?i){_T}|IVA\b|IMP[O0]STA|C[O0]NTANT|REST[O0]|PAGAMENT|PAGAT[O0]|R[I1]SC[O0]SS|CARTA|BANC[O0]MAT|P[O0]S\b|"
                        r"ELETTR|IMPONIBILE|ARROTOND|N\.\s*PEZZ|PUNTI|SALDO")


@dataclass
class Receipt:
    total_cents: int | None = None
    on_date: date | None = None
    at_time: str | None = None            # "HH:MM"
    merchant: str | None = None
    merchant_is_person: bool = False      # la prima riga sembra il nome di una persona: non viene compilata
    vat: str | None = None
    city: str | None = None
    payment: str = UNKNOWN
    cash_cents: int | None = None         # quota pagata in contanti (contante meno resto), se si legge
    warnings: list[dict] = field(default_factory=list)     # non riscosso, reso, annullo, totale non letto…

    @property
    def needs_confirmation(self) -> bool:
        return any(w["code"] in ("non_riscosso", "reso", "annullo") for w in self.warnings)


# ------------------------------------------------------------------ riservatezza

def mask_text(text: str | None) -> str:
    """Maschera codici fiscali (anche «C.F. cliente»), numeri di carta e codici di autorizzazione del POS."""
    t = mask_sensitive_text(text or "")
    t = _CF_LABEL.sub(lambda m: m.group(0) if _is_vat(m.group(3)) else f"{m.group(1)}{m.group(2)}***", t)
    t = _CF.sub("***", t)
    t = _AUTH.sub(lambda m: f"{m.group(1)}{m.group(2)}***", t)
    t = _MASKED_PAN.sub("****", t)
    return _LONG_NUMBER.sub("****", t)


def _is_vat(code: str) -> bool:
    """Partita IVA italiana: 11 cifre con la cifra di controllo giusta."""
    if not re.fullmatch(r"\d{11}", code or ""):
        return False
    s = 0
    for i, ch in enumerate(code[:10]):
        d = int(ch)
        if i % 2:
            d = d * 2
            d = d - 9 if d > 9 else d
        s += d
    return (10 - s % 10) % 10 == int(code[10])


def public_merchant(name: str | None) -> tuple[str | None, bool]:
    """Ragione sociale senza il nome del titolare («Ferramenta Verdi di Verdi Luca» → «Ferramenta Verdi»).
    Se l'intera riga sembra il nome di una persona non viene usata: (None, True)."""
    n = " ".join((name or "").split()).strip(" .,;:-*")
    if not n:
        return None, False
    cut = _PERSON_TAIL.sub("", n).strip(" .,;:-")
    if cut and cut != n:
        n = cut
    if paypal_private_name(n) and not _SHOP_WORD.search(n):
        return None, True          # nel dubbio vince la riservatezza: il nome lo scrive l'utente
    return n[:60], False


# ------------------------------------------------------------------ lettura

def _cents(m: re.Match) -> int:
    whole = re.sub(r"[.\s]", "", m.group(2))
    v = int(whole) * 100 + int(m.group(3))
    return -v if (m.group(1) or m.group(4)) else v


def _fix_digits(s: str) -> str:
    """Scambi tipici dell'OCR dentro i numeri: O→0, l/I→1, S→5 quando sono accanto a cifre o separatori."""
    while True:
        out = re.sub(r"(?<=[\d,.:/-])[OoIlS](?=[\d,.:/-]|[OoIl](?![A-Za-z])|$|\s)|(?<![A-Za-z])[OoIl](?=[,.:/-]?\d)",
                     lambda m: {"O": "0", "o": "0", "I": "1", "l": "1", "S": "5"}[m.group(0)], s)
        if out == s:
            return out
        s = out


def _lines(text: str) -> list[str]:
    t = unicodedata.normalize("NFKC", text or "")[:MAX_TEXT].replace("\r", "\n").replace("\t", "  ")
    return [" ".join(x.split()) for x in t.split("\n") if x.strip()]


def _amount(lines: list[str], i: int) -> int | None:
    """Importo della riga i: l'ultimo sulla riga; se manca, quello della riga dopo quando contiene solo l'importo
    (OCR che spezza etichetta e cifra su due righe)."""
    hits = list(_AMOUNT.finditer(_fix_digits(lines[i])))
    if hits:
        return _cents(hits[-1])
    if i + 1 < len(lines):
        nxt = _fix_digits(lines[i + 1])
        m = _AMOUNT.search(nxt)
        if m and not re.search(r"[A-Za-z]{3,}", nxt.replace("EUR", "").replace("EURO", "")):
            return _cents(m)
    return None


def parse(text: str, today: date | None = None) -> Receipt:
    today = today or date.today()
    lines = _lines(mask_text(text))
    r = Receipt()
    if not lines:
        r.warnings.append({"code": "vuoto", "message": "Non ho riconosciuto nessun testo nello scontrino."})
        return r
    up = [unicodedata.normalize("NFKD", ln).encode("ascii", "ignore").decode().upper() for ln in lines]

    # --- esercente (prime righe), partita IVA, città
    for i, ln in enumerate(lines[:6]):
        if _NOT_NAME.search(ln) or _ADDRESS.search(ln) or _CITY.search(ln) or _AMOUNT.search(ln) or _DATE.search(ln):
            if r.merchant or r.merchant_is_person:
                break
            continue
        if len(re.sub(r"[^A-Za-zÀ-ù]", "", ln)) < 3:
            continue
        r.merchant, r.merchant_is_person = public_merchant(ln)
        break
    for ln in lines:
        m = _VAT.search(ln)
        if m:
            code = re.sub(r"\s", "", m.group(1)).translate(str.maketrans("OoIl", "0011"))
            if _is_vat(code):
                r.vat = code
                break
    for ln in lines[:10]:
        m = _CITY.search(ln)
        if m and not _VAT.search(ln):
            r.city = " ".join(m.group(2).split()).strip(" .-").title() or None
            if r.city:
                break

    # --- data e ora del documento
    best = None
    for ln in lines:
        for m in _DATE.finditer(_fix_digits(ln)):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            y += 2000 if y < 100 else 0
            try:
                cand = date(y, mo, d)
            except ValueError:
                continue
            if not (date(2015, 1, 1) <= cand <= today + timedelta(days=1)):
                continue
            hhmm = None
            if m.group(4) and int(m.group(4)) < 24 and int(m.group(5)) < 60:
                hhmm = f"{int(m.group(4)):02d}:{m.group(5)}"
            if best is None or (hhmm and not best[1]):
                best = (cand, hhmm)
    if best:
        r.on_date, r.at_time = best

    # --- pagamento: conta solo ciò che ha un importo diverso da zero (gli scontrini stampano anche le voci a 0,00)
    cash = elec = change = 0
    cash_seen = elec_seen = False
    for i, u in enumerate(up):
        amt = _amount(lines, i)
        if _UNPAID.search(u):
            if amt is None or amt != 0:
                r.warnings.append({"code": "non_riscosso", "message": "Lo scontrino riporta un importo «non riscosso»: "
                                   "controlla quanto hai pagato davvero prima di salvare."})
            continue
        if _CHANGE.search(u):
            if amt:
                change += abs(amt)
                cash_seen = True
            continue
        if _CASH.search(u) and amt != 0:
            cash_seen = True
            cash += abs(amt or 0)
        elif _ELEC.search(u) and not _ELEC_SKIP.search(u) and not _TOTAL.search(u) and amt != 0:
            elec_seen = True
            elec += abs(amt or 0)
    r.payment = MIXED if cash_seen and elec_seen else CASH if cash_seen else ELECTRONIC if elec_seen else UNKNOWN
    if cash > 0:
        r.cash_cents = max(0, cash - change) or None

    if any(_VOID.search(u) for u in up):
        r.warnings.append({"code": "annullo", "message": "Sembra un documento di annullo: non è una spesa da registrare."})
    if any(_RETURN.search(u) for u in up):
        r.warnings.append({"code": "reso", "message": "Sembra un documento di reso: non è una spesa da registrare."})

    # --- totale: prima «TOTALE COMPLESSIVO», poi «TOTALE»; con più valori vince quello coerente con righi e pagamenti
    strong, plain, paid, items, first_total = [], [], [], 0, None
    for i, u in enumerate(up):
        amt = _amount(lines, i)
        if _TOTAL_SKIP.search(u):
            continue
        if _TOTAL_FULL.search(u):
            first_total = i if first_total is None else first_total
            if amt is not None:
                strong.append(amt)
        elif _TOTAL.search(u):
            first_total = i if first_total is None else first_total
            if amt is not None:
                plain.append(amt)
        elif _PAID.search(u) and amt is not None:
            paid.append(amt)
    for i, u in enumerate(up[:first_total if first_total is not None else 0]):
        hits = list(_AMOUNT.finditer(_fix_digits(lines[i])))
        if hits and not _ITEM_SKIP.search(u) and not _DATE.search(lines[i]) and not _VAT.search(lines[i]):
            items += _cents(hits[-1])
    checks = {v for v in (items, elec + max(0, cash - change), (paid[0] - change) if paid else 0) if v > 0}
    for cands in (strong, plain):
        distinct = sorted({abs(c) for c in cands if c})
        if not distinct:
            continue
        if len(distinct) == 1:
            r.total_cents = distinct[0]
        else:
            ok = [c for c in distinct if c in checks]
            r.total_cents = ok[0] if len(ok) == 1 else None
        break
    if r.total_cents is None:
        r.warnings.append({"code": "totale", "message": "Non ho letto il totale con sicurezza: inseriscilo tu."})
    if r.payment == MIXED and r.cash_cents and r.total_cents and r.cash_cents >= r.total_cents:
        r.cash_cents = None          # quota in contanti non plausibile: la indica l'utente
    return r


# ------------------------------------------------------------------ doppioni, esercente, categoria

def duplicates(conn: sqlite3.Connection, total_cents: int | None, on_date: date | None) -> list[dict]:
    """Movimenti (banca o contanti) con lo stesso importo nello stesso giorno: possibile doppione."""
    if not total_cents or not on_date:
        return []
    return [{"id": r["id"], "account": r["account"], "description": (r["description_clean"] or "")[:60],
             "amount_cents": r["amount_cents"], "booking_date": r["booking_date"]}
            for r in conn.execute(
                "SELECT t.id, t.amount_cents, t.booking_date, t.description_clean, a.name account FROM transactions t"
                " JOIN accounts a ON a.id = t.account_id WHERE t.amount_cents = ? AND t.source != 'system'"
                " AND (t.booking_date = ? OR substr(COALESCE(t.operation_at, ''), 1, 10) = ?) ORDER BY t.id DESC LIMIT 5",
                (-abs(total_cents), on_date.isoformat(), on_date.isoformat()))]


def merchant_key(name: str | None, total_cents: int | None = None) -> str | None:
    """La stessa chiave esercente che avrà il movimento in contanti salvato con questo nome."""
    return key_for_text(None, name, -abs(total_cents or 1)).key if name else None


def known_category(conn: sqlite3.Connection, r: Receipt) -> dict | None:
    """Categoria già nota: prima la partita IVA (più affidabile), poi la regola dell'esercente."""
    from budget.core.categorize.engine import merchant_rule

    row = None
    if r.vat:
        row = conn.execute("SELECT category_id, name FROM receipt_vat_rules WHERE vat = ?", (r.vat,)).fetchone()
        how = "partita IVA"
    if row is None:
        mr = merchant_rule(conn, merchant_key(r.merchant, r.total_cents))
        row, how = (mr, "esercente") if mr is not None and mr["category_id"] else (None, None)
    if row is None:
        return None
    lab = conn.execute("SELECT CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END label FROM categories c"
                       " LEFT JOIN categories p ON p.id = c.parent_id WHERE c.id = ?", (row["category_id"],)).fetchone()
    if lab is None:
        return None
    name = row["name"] if how == "partita IVA" else row["brand"]
    return {"category_id": row["category_id"], "category": lab["label"], "source": "regola", "how": how, "name": name,
            "confidence": None}


def ai_item(r: Receipt) -> dict | None:
    """I SOLI dati che possono andare all'AI: ragione sociale, partita IVA, città, totale arrotondato."""
    if not r.merchant:
        return None
    item = {"id": 1, "chiave": mask_text(r.merchant), "tipo": "acquisto in negozio (scontrino)"}
    if r.vat:
        item["partita_iva"] = r.vat
    if r.city:
        item["citta"] = r.city
    if r.total_cents:
        item["importo"] = f"circa {max(1, round(r.total_cents / 100))} €"
    return item


def ai_category(conn: sqlite3.Connection, r: Receipt, cfg: dict, provider, guard=None) -> dict | None:
    """Una sola richiesta all'AI, attraverso il guardiano (tetti, pausa, sospensione, solo gratuito). Ritorna la
    proposta (da confermare a mano) oppure {"source": None, "note": perché no}. Non salva nulla."""
    from budget.core import ai_guard
    from budget.core.categorize import ai

    item = ai_item(r)
    if item is None or provider is None:
        return None
    text, idx = ai.category_catalog(conn)
    g = guard or ai_guard.Guard(conn, cfg)
    try:
        reply = g.call(lambda: provider.classify([item], text, grounding=False), feature="scontrino")
    except ai_guard.AIBlocked as exc:
        return {"source": None, "note": str(exc)}
    except ai_guard.AITransient as exc:
        if g.limits["free_only"] and getattr(exc, "status", None) == 503:
            ai_guard.pause_overload(conn, cfg, g.now())       # come nel giro normale: pausa salvata, niente tentativi a raffica
        return {"source": None, "note": "L'AI non ha risposto: scegli tu la categoria."}
    except ai_guard.AIError:
        return {"source": None, "note": "L'AI non ha risposto: scegli tu la categoria."}
    res = next((x for x in reply.results if x["id"] == 1), None)
    cat = ai.resolve_category(idx, res["categoria"], res["sottocategoria"]) if res else None
    if not cat:
        return {"source": None, "note": "L'AI non ha riconosciuto l'esercente: scegli tu la categoria."}
    label = conn.execute("SELECT CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END FROM categories c"
                         " LEFT JOIN categories p ON p.id = c.parent_id WHERE c.id = ?", (cat,)).fetchone()[0]
    return {"category_id": cat, "category": label, "source": "ai", "how": "proposta dell'AI", "name": res["brand"],
            "confidence": res["confidence"]}


def analyse(conn: sqlite3.Connection, text: str, *, cfg: dict | None = None, provider=None, guard=None,
            today: date | None = None) -> dict:
    """Tutto ciò che serve alla schermata di verifica. Non salva nulla (a parte i contatori d'uso dell'AI)."""
    r = parse(text, today)
    proposal = known_category(conn, r)
    note = None
    if proposal is None and cfg and cfg.get("enabled") and provider is not None and r.payment != ELECTRONIC \
            and not r.needs_confirmation:
        ai_res = ai_category(conn, r, cfg, provider, guard)
        if ai_res and ai_res.get("source"):
            proposal = ai_res
        elif ai_res:
            note = ai_res["note"]
    blocked = r.payment == ELECTRONIC
    return {
        "total_cents": r.total_cents, "date": r.on_date.isoformat() if r.on_date else None, "time": r.at_time,
        "merchant": (proposal or {}).get("name") or r.merchant if (proposal or {}).get("source") == "regola" else r.merchant,
        "merchant_read": r.merchant, "merchant_is_person": r.merchant_is_person, "vat": r.vat, "city": r.city,
        "payment": r.payment, "cash_cents": r.cash_cents, "blocked": blocked,
        "block_message": ELECTRONIC_MESSAGE if blocked else None,
        "needs_confirmation": r.needs_confirmation, "warnings": r.warnings,
        "duplicates": [] if blocked else duplicates(conn, r.cash_cents if r.payment == MIXED and r.cash_cents else r.total_cents,
                                                    r.on_date),
        "category_id": (proposal or {}).get("category_id"), "category": (proposal or {}).get("category"),
        "category_source": (proposal or {}).get("source"), "category_how": (proposal or {}).get("how"),
        "confidence": (proposal or {}).get("confidence"), "ai_note": note,
    }


# ------------------------------------------------------------------ salvataggio (dopo la conferma nell'app)

class ReceiptError(ValueError):
    pass


def check_save(info: dict) -> dict:
    """Controlli sui dati dello scontrino che accompagnano la spesa da salvare. ReceiptError se non si può."""
    paid = str(info.get("paid_with") or "")
    if paid == ELECTRONIC:
        raise ReceiptError(ELECTRONIC_MESSAGE + ".")
    if paid not in (CASH, MIXED, UNKNOWN):
        raise ReceiptError("Metodo di pagamento dello scontrino non valido.")
    if paid == UNKNOWN and info.get("cash_confirmed") is not True:
        raise ReceiptError("Conferma di aver pagato in contanti prima di salvare.")
    vat = re.sub(r"\s", "", str(info.get("vat") or ""))
    name, _ = public_merchant(mask_text(str(info.get("merchant") or "")))
    return {"paid_with": paid, "vat": vat if _is_vat(vat) else None, "merchant": name,
            "city": (" ".join(str(info.get("city") or "").split())[:40] or None),
            "note": (mask_text(" ".join(str(info.get("note") or "").split()))[:200] or None)}


def attach(conn: sqlite3.Connection, tx_id: int, info: dict, occurred_at: str | None) -> None:
    """Completa la spesa in contanti appena registrata con i dati dello scontrino (già controllati da check_save) e,
    se la categoria è stata confermata, la ricorda per la partita IVA e per l'esercente. Mai foto né testo."""
    from budget.core.categorize.engine import merchant_rule, save_merchant_rule

    tx = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if info["merchant"] or info["city"] or info["note"]:
        conn.execute("UPDATE transactions SET merchant = COALESCE(?, merchant), location = COALESCE(?, location),"
                     " note = COALESCE(?, note) WHERE id = ?", (info["merchant"], info["city"], info["note"], tx_id))
    conn.execute("INSERT OR REPLACE INTO receipts(tx_id, merchant, vat, city, paid_with, occurred_at) VALUES (?,?,?,?,?,?)",
                 (tx_id, info["merchant"], info["vat"], info["city"], info["paid_with"], occurred_at))
    if tx["category_source"] != "user" or not tx["category_id"]:
        return
    if info["vat"]:
        conn.execute("INSERT INTO receipt_vat_rules(vat, name, category_id) VALUES (?,?,?) ON CONFLICT(vat) DO UPDATE SET"
                     " name = COALESCE(excluded.name, receipt_vat_rules.name), category_id = excluded.category_id,"
                     " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')", (info["vat"], info["merchant"], tx["category_id"]))
    key = tx["merchant_key"]
    if key and info["merchant"] and merchant_rule(conn, key, confirmed_only=False) is None:
        save_merchant_rule(conn, key, category_id=tx["category_id"], brand=info["merchant"])
