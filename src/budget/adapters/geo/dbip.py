"""Localizzazione IP → Paese con il database gratuito «DB-IP IP to Country Lite» (CC BY 4.0, https://db-ip.com).

Il CSV mensile viene convertito in un piccolo SQLite (intervalli di indirizzi come blob da 16 byte),
così la ricerca usa pochissima memoria. Usato solo se il blocco geografico è attivo.
"""
from __future__ import annotations

import csv
import gzip
import io
import ipaddress
import sqlite3
import urllib.request
from datetime import date
from pathlib import Path

ATTRIBUTION = "IP Geolocation by DB-IP (db-ip.com), licenza CC BY 4.0"
URL = "https://download.db-ip.com/free/dbip-country-lite-{ym}.csv.gz"
# solo le reti locali vere (non le altre reti "speciali" che Python considera private)
LOCAL_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")]


def _key(ip: str) -> bytes:
    a = ipaddress.ip_address(ip)
    if a.version == 4:
        a = ipaddress.IPv6Address("::ffff:" + str(a))
    return a.packed


class DbIpGeo:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def available(self) -> bool:
        return self.path.exists()

    def lookup(self, ip: str) -> str | None:
        if not self.available():
            return None
        try:
            k = _key(ip)
        except ValueError:
            return None
        a = ipaddress.ip_address(ip)
        if a.is_loopback or a.is_link_local or any(a in n for n in LOCAL_NETS if n.version == a.version):
            return "LAN"
        c = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            row = c.execute("SELECT end_ip, cc FROM ranges WHERE start_ip <= ? ORDER BY start_ip DESC LIMIT 1", (k,)).fetchone()
        finally:
            c.close()
        return row[1] if row and row[0] >= k else None

    def build(self, csv_gz: bytes) -> int:
        tmp = self.path.with_suffix(".tmp")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.unlink(missing_ok=True)
        c = sqlite3.connect(tmp)
        c.execute("CREATE TABLE ranges (start_ip BLOB PRIMARY KEY, end_ip BLOB NOT NULL, cc TEXT NOT NULL) WITHOUT ROWID")
        n = 0
        with gzip.open(io.BytesIO(csv_gz), "rt", encoding="utf-8") as fh:
            batch = []
            for start, end, cc in csv.reader(fh):
                try:
                    batch.append((_key(start), _key(end), cc.upper()))
                except ValueError:
                    continue
                if len(batch) >= 5000:
                    c.executemany("INSERT OR REPLACE INTO ranges VALUES (?,?,?)", batch)
                    n += len(batch)
                    batch = []
            c.executemany("INSERT OR REPLACE INTO ranges VALUES (?,?,?)", batch)
            n += len(batch)
        c.commit()
        c.close()
        tmp.replace(self.path)
        return n

    def download(self, today: date | None = None, opener=urllib.request.urlopen) -> int:
        today = today or date.today()
        last_err = None
        for d in (today, today.replace(day=1) - __import__("datetime").timedelta(days=1)):   # mese corrente o precedente
            req = urllib.request.Request(URL.format(ym=d.strftime("%Y-%m")), headers={"User-Agent": "budget-personale/0.1"})
            try:
                with opener(req, timeout=60) as resp:
                    return self.build(resp.read())
            except Exception as exc:   # il file del mese nuovo può non essere ancora pubblicato
                last_err = exc
        raise RuntimeError(f"download del database geografico non riuscito: {last_err}")
