"""Codici merceologici degli esercenti (ISO 18245): solo i più comuni, per dare un'indicazione leggibile."""
from __future__ import annotations

MCC_LABELS = {
    "4111": "trasporti locali", "4121": "taxi e noleggio con conducente", "4131": "autobus",
    "4511": "compagnie aeree", "4784": "pedaggi", "4789": "trasporti", "4812": "telefonia (apparecchi)",
    "4814": "telefonia", "4816": "servizi internet", "4899": "TV e streaming", "4900": "luce, gas, acqua",
    "5045": "informatica", "5200": "fai da te e casa", "5251": "ferramenta", "5261": "giardinaggio",
    "5300": "ingrosso", "5310": "discount", "5311": "grandi magazzini", "5331": "negozi di articoli vari",
    "5399": "merci varie", "5411": "supermercato", "5422": "macelleria", "5441": "dolciumi",
    "5451": "latticini", "5462": "panetteria e pasticceria", "5499": "alimentari", "5533": "ricambi auto",
    "5541": "carburante", "5542": "carburante (self-service)", "5611": "abbigliamento uomo",
    "5621": "abbigliamento donna", "5641": "abbigliamento bambini", "5651": "abbigliamento",
    "5655": "articoli sportivi", "5661": "calzature", "5691": "abbigliamento", "5699": "accessori moda",
    "5712": "arredamento", "5722": "elettrodomestici", "5732": "elettronica", "5734": "software",
    "5735": "musica", "5811": "catering", "5812": "ristorante", "5813": "bar e locali", "5814": "fast food",
    "5815": "contenuti digitali", "5816": "giochi digitali", "5817": "app e software digitali",
    "5818": "servizi digitali", "5912": "farmacia", "5921": "enoteca", "5941": "articoli sportivi",
    "5942": "libreria", "5943": "cartoleria", "5944": "gioielleria", "5945": "giocattoli",
    "5947": "articoli da regalo", "5964": "vendita per corrispondenza", "5968": "abbonamenti",
    "5977": "cosmetica", "5992": "fiorista", "5993": "tabaccheria", "5994": "edicola",
    "5995": "animali", "5999": "negozio", "7011": "hotel", "7230": "parrucchiere ed estetica",
    "7298": "centro benessere", "7399": "servizi alle imprese", "7512": "noleggio auto",
    "7523": "parcheggio", "7538": "officina auto", "7542": "autolavaggio", "7832": "cinema",
    "7922": "teatro e biglietteria", "7941": "sport", "7991": "attrazioni turistiche",
    "7997": "palestra e club", "8011": "medico", "8021": "dentista", "8042": "ottico",
    "8043": "ottica", "8062": "ospedale", "8071": "laboratorio analisi", "8099": "servizi sanitari",
    "8211": "scuola", "8220": "università", "8299": "corsi e formazione", "8398": "beneficenza",
    "8999": "servizi professionali", "9311": "tasse", "9399": "pubblica amministrazione",
}


def mcc_label(code: str | None) -> str | None:
    if not code:
        return None
    return MCC_LABELS.get(code.strip())
