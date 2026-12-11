"""Livello 1: chiave esercente.

Dalla descrizione della banca ricava una chiave stabile per raggruppare i movimenti dello stesso
esercente (stessa ragione sociale → stessa chiave), togliendo date, orari, carte, codici POS e
autorizzazione, prefissi («PAGAMENTO POS», «ADDEBITO SDD»…) e indirizzi. La città resta a parte.

Il tipo di operazione dice anche cosa può andare all'AI: solo pagamenti con carta e addebiti diretti
(aziende). Bonifici, entrate, prelievi e giroconti si gestiscono solo con regole (possono contenere
nomi di persone).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from budget.core.cleaning.mps import Cleaned, clean

# tipi di operazione
CARD, SDD, TRANSFER_IN, TRANSFER_OUT, ATM, CARD_BILL, OTHER = (
    "carta", "sdd", "bonifico_in", "bonifico_out", "prelievo", "saldo_carta", "altro")
AI_KINDS = (CARD, SDD)

# chiavi troppo generiche per imparare una categoria unica dai movimenti passati
GENERIC_KEYS = {"PAYPAL", "AMAZON", "AMZN", "SATISPAY", "SUMUP", "APPLE", "GOOGLE", "NEXI", "STRIPE",
                "MPS", "MOVIMENTO", "ZETTLE", "SQUARE", "KLARNA", "SCALAPAY", "EBAY"}

# chiavi da NON inviare all'AI: operazioni interne della banca (si gestiscono con le regole o restano da rivedere)
# e l'intermediario PayPal generico (l'addebito viene rinominato con l'esercente vero dal collegamento PayPal:
# l'AI lavora semmai su quel nome)
_BANK_INTERNAL = re.compile(
    r"\b(?:RAPPORTI INTERNI|SPORTELLO|GIROCONT[OI]|GIROFONDI|GIRO FONDI|COMMISSION[EI]|COMPETENZE|"
    r"SPESE (?:DI )?(?:TENUTA|GESTIONE|LIQUIDAZIONE)|TENUTA CONTO|CANONE (?:MENSILE )?(?:DEL )?CONTO|"
    r"IMPOSTA (?:DI )?BOLLO|INTERESSI|STORNO|RETTIFICA|MONTE DEI PASCHI|BANCA MPS)\b")


def ai_exclusion(key: str | None) -> str | None:
    """Motivo per cui una chiave non va all'AI («banca», «paypal»), oppure None se può andarci.
    Guarda solo la chiave: i pagamenti PayPal a privati si riconoscono con ai.exclusion (serve il database)."""
    k = (key or "").upper().strip()
    if not k:
        return None
    if k == "PAYPAL" or k.startswith("PAYPAL "):
        return "paypal"
    if k == "MPS" or _BANK_INTERNAL.search(k):
        return "banca"
    return None


# Pagamenti PayPal a persone private. PayPal (via Enable Banking) non dice se il destinatario è un'azienda o un
# privato né il tipo di pagamento («amici e familiari»): arriva solo il nome. Si considera privato un nome di 2–4
# parole fatte di sole lettere, senza forma societaria e senza parole commerciali. Nel dubbio vince la riservatezza:
# meglio un'azienda in più da rivedere a mano che il nome di una persona inviato all'AI.
_COMPANY_FORM = re.compile(
    r"\b(?:SRL|SRLS|SPA|SNC|SAS|SARL|SCA|SCARL|SCRL|LTD|LIMITED|INC|GMBH|LLC|LLP|BV|NV|AG|AB|SA|SE|PLC|CORP|CORPORATION|"
    r"CO|COMPANY|OU|SL|OY|PTE|KFT|SRO|UG|APS|ASD|SSD|ONLUS|ETS|ODV|COOP|COOPERATIVA|SOCIETA|ASSOCIAZIONE|FONDAZIONE|"
    r"GROUP|GRUPPO|HOLDING|INTERNATIONAL|EUROPE|ITALIA|ITALY|GLOBAL)\b")
_COMMERCIAL = re.compile(
    r"\b(?:SHOP|STORE|MARKET|MARKETPLACE|OUTLET|ONLINE|WEB|DIGITAL|SERVICES?|SERVIZI|SOLUTIONS?|SOFTWARE|GAMES?|GAMING|"
    r"MEDIA|STUDIO|STUDIOS|LAB|LABS|TECH|PAY|PAYMENTS?|TICKETS?|BIGLIETTI|TRAVEL|VIAGGI|HOTEL|ALBERGO|B&B|BAR|CAFFE|"
    r"RISTORANTE|PIZZERIA|TRATTORIA|OSTERIA|FARMACIA|NEGOZIO|BOTTEGA|EMPORIO|PRODOTTI|PRODUZIONI?|EDIZIONI|EDITORE|"
    r"LIBRERIA|CARTOLERIA|FERRAMENTA|OFFICINA|AUTO|MOTO|SPORT|FITNESS|PALESTRA|CLUB|ACADEMY|SCUOLA|ENERGIA|TELECOM|"
    r"MOBILE|EXPRESS|DELIVERY|FOOD|ABBIGLIAMENTO|MODA|FASHION|CASA|HOME|ELETTRONICA|ELECTRONICS|PHOTO|FOTO|MUSIC|MUSICA)\b")


def paypal_private_name(name: str | None) -> bool:
    """Il nome arrivato da PayPal sembra quello di una persona privata (vedi sopra)."""
    raw = " ".join((name or "").split())
    if not raw or re.search(r"[\d.*@&/_+#:]", raw):
        return False          # cifre, domini («Subito.it»), sigle puntate («S.p.A.»): un'attività
    words = _ascii(raw).upper().replace("-", " ").replace("'", "").split()
    if not 2 <= len(words) <= 4 or not all(w.isalpha() for w in words):
        return False          # una parola sola è un marchio; frasi lunghe non sono nomi
    text = " ".join(words)
    return not (_COMPANY_FORM.search(text) or _COMMERCIAL.search(text))


_PREFIXES = re.compile(
    r"^(?:pagamento\s+pos|pag\.?\s*pos|pagam\.?\s*pos|pagamento\s+(?:con\s+)?carta|pagamento|acquisto|pos|"
    r"addebito\s+(?:diretto\s+)?sdd|addebito\s+sdd|addebito\s+diretto|addebito|sdd|"
    r"bonifico\s+(?:sepa\s+)?(?:a\s+favore\s+di|a\s+favore|a|da|disposto\s+a)|bonifico|"
    r"giroconto|ricarica|operazione)\b[\s:.\-]*", re.I)
_PROCESSORS = re.compile(r"^(?:sumup|sq|zettle|ztl|iz|paypal|pp|satispay|nexi|smp|sp|stripe|klarna)\s*\*\s*", re.I)
_LEGAL = [(re.compile(p, re.I), r) for p, r in (
    (r"\bs\.?\s?r\.?\s?l\.?(?=\s|$)", "SRL"), (r"\bs\.?\s?p\.?\s?a\.?(?=\s|$)", "SPA"),
    (r"\bs\.?\s?n\.?\s?c\.?(?=\s|$)", "SNC"), (r"\bs\.?\s?a\.?\s?s\.?(?=\s|$)", "SAS"),
    (r"\bs\.?\s?a\.?\s?r\.?\s?l\.?(?=\s|$)", "SARL"), (r"\bs\.?\s?c\.?\s?a\.?(?=\s|$)", "SCA"),
    (r"\bs\.?\s?r\.?\s?l\.?\s?s\.?(?=\s|$)", "SRLS"))]
_NOISE = [re.compile(p, re.I) for p in (
    r"\b\d{1,2}[/.\-]\d{1,2}(?:[/.\-]\d{2,4})?\b",           # date
    r"\b\d{1,2}[:.]\d{2}(?:[:.]\d{2})?\b",                    # orari
    r"\b(?:carta|card|crd)\b\s*[*x#]*\s*\d{0,4}",             # «CARTA *1234»
    r"[*x]{2,}\s*\d{2,4}\b", r"\*\d{3,}\b",                   # numeri carta mascherati
    r"\b(?:aut(?:orizzazione)?|auth|cod(?:ice)?|rif|ref|trn|id|terminale|term|pos|tid|mid)\.?\s*[:n.]*\s*[a-z0-9]*\d[a-z0-9]*\b",
    r"\b(?:pv|p\.v\.|punto vendita|negozio n|store|filiale|n\.|nr\.?|num\.?)\s*\d+\b",
    r"#\s*\d+", r"\*[a-z0-9]{5,}\b",                           # «AMZN MKTP IT*1A2B3C»
    r"\b(?:imp\.?\s*in|div\.?\s*orig|com\.?\s*e)\b.*$",          # code MPS rimaste
    r"\b(?:eur|euro)\b\s*-?\d+[.,]?\d*",
)]
_ADDRESS = re.compile(r"\b(?:via|v\.le|viale|piazza|p\.zza|p\.za|corso|c\.so|largo|strada|str\.|loc\.|localita|vicolo)\b.*$", re.I)
_PREPOSITIONS = {"del", "della", "dello", "dei", "degli", "delle", "al", "alla", "allo", "di", "da", "in", "sul", "sulla", "nel", "nella"}
_TRAILING_OPS = {"ADDEBITO", "SDD", "PAGAMENTO", "POS", "BONIFICO", "CARTA", "ACQUISTO", "IT", "ITA", "ITALIA", "ITALY", "&", "'"}


def _strip_address(t: str) -> str:
    """Toglie «VIA ROMA 12 PADOVA» in fondo, ma non «Bar Del Corso» (dopo una preposizione è parte del nome)."""
    for m in _ADDRESS.finditer(t):
        before = t[:m.start()].split()
        if before and before[-1].lower() not in _PREPOSITIONS:
            return t[:m.start()]
    return t


_CODE_TOKEN = re.compile(r"^(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{5,}$|^\d{3,}$")   # codici misti o numeri lunghi


@dataclass
class KeyInfo:
    key: str | None
    kind: str
    city: str | None = None
    label: str | None = None        # nome leggibile da cui è nata la chiave

    @property
    def ai_eligible(self) -> bool:
        return bool(self.key) and self.kind in AI_KINDS


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def operation_kind(bank_category: str | None, description: str | None, amount_cents: int | None = None) -> str:
    t = f"{bank_category or ''} {description or ''}".lower()
    if re.search(r"prel\.?\s*cont|prelevamento contante|prelievo|\batm\b", t):
        return ATM
    if "addebito carta" in t:
        return CARD_BILL
    if re.search(r"mastercard|maestro|visa|pagam\.?\s*pos|pag\.?\s*pos|pagamento pos|pagamento carta|\bpos\b|esercente", t):
        return CARD
    if re.search(r"direct debit|\bsdd\b|addebito diretto|incasso", t):
        return SDD
    if re.search(r"versamento contant", t):
        return ATM
    if re.search(r"bonific|giroconto|accredito|emolumenti|disposizione impartita|causale\s*:\s*(?:acc|bon)\b|\bbon\.\s", t):
        if amount_cents is not None:
            return TRANSFER_IN if amount_cents > 0 else TRANSFER_OUT
        return TRANSFER_IN if re.search(r"a (?:tuo|vostro) favore|accredito|emolumenti", t) else TRANSFER_OUT
    return OTHER


def normalize_key(text: str | None, city: str | None = None) -> str | None:
    """«PAGAMENTO POS 12/11 ABC S.R.L. VIA ROMA PADOVA CARTA *1234» → «ABC SRL»."""
    if not text:
        return None
    t = " ".join(text.split())
    for _ in range(3):   # più prefissi di fila («PAGAMENTO POS ADDEBITO …»)
        t2 = _PREFIXES.sub("", t).strip()
        if t2 == t:
            break
        t = t2
    t = _PROCESSORS.sub("", t)
    for rx in _NOISE:
        t = rx.sub(" ", t)
    t = _strip_address(t)
    for rx, rep in _LEGAL:
        t = rx.sub(rep, t)
    t = _ascii(t).upper()
    t = re.sub(r"[^A-Z0-9&' ]+", " ", t)
    words = [w for w in t.split() if not _CODE_TOKEN.match(w)]
    if city:
        c = _ascii(city).upper().split()
        if c and len(words) > len(c) and words[-len(c):] == c:   # «BAR ROSSI SIENA» con città Siena
            words = words[:-len(c)]
    while words and words[-1] in _TRAILING_OPS:
        words = words[:-1]
    key = " ".join(words)[:60].strip()
    return key or None


def key_from_cleaned(c: Cleaned, bank_category: str | None, description: str | None,
                     amount_cents: int | None = None) -> KeyInfo:
    kind = operation_kind(bank_category, description, amount_cents)
    if kind in (ATM, CARD_BILL):
        return KeyInfo(None, kind, c.location)
    base = c.merchant if c.merchant and c.merchant != "Prelievo ATM" else c.counterparty
    if not base and kind in (CARD, SDD, OTHER):
        base = description          # formato sconosciuto: si normalizza la descrizione intera
    return KeyInfo(normalize_key(base, c.location), kind, c.location, (base or "")[:80] or None)


def key_for_text(bank_category: str | None, description: str | None, amount_cents: int | None = None) -> KeyInfo:
    return key_from_cleaned(clean(bank_category or "", description or ""), bank_category, description, amount_cents)


def key_for_tx(tx: dict, enriched_merchant: str | None = None) -> KeyInfo:
    """Chiave di un movimento salvato: dalla descrizione originale (o dal nome arrivato da PayPal)."""
    if tx.get("source") == "system" or tx.get("kind") == "adjustment":
        return KeyInfo(None, OTHER)
    info = key_for_text(tx.get("bank_category"), tx.get("description_raw"), tx.get("amount_cents"))
    if enriched_merchant:
        info.key, info.label = normalize_key(enriched_merchant), enriched_merchant
    elif not info.key and tx.get("source") == "manual":   # contanti: testo scritto a mano
        info.key, info.label = normalize_key(tx.get("description_clean")), tx.get("description_clean")
    return info
