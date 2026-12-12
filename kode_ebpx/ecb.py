"""Taux de change de référence de la Banque centrale européenne (BCE).

La BCE publie ses taux de référence (1 EUR = x devise) une fois par jour
ouvré, vers 16 h, heure de Francfort. L'ERP interroge son service à
intervalle régulier (``ECB_SYNC_MINUTES``, 30 minutes par défaut) et
enregistre chaque nouvelle publication ; les business plans dont une cellule
est liée à un taux (paramètre ``market_links`` du modèle) sont recalculés
avec le dernier taux publié dès leur prochain affichage.
"""
from __future__ import annotations

import csv
import io
import logging
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from typing import NamedTuple

from .extensions import db
from .models import MarketRate

log = logging.getLogger(__name__)

DAILY_XML = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
DATA_API = ("https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A"
            "?lastNObservations=1&format=csvdata")
SOURCE = "BCE"


class ECBError(Exception):
    pass


def _get(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Kode-eBPx/1.0", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (URL fixe https)
        return r.read()


def parse_daily_xml(data: bytes) -> tuple[date, dict]:
    """Fichier eurofxref-daily.xml -> (date, {devise: taux})."""
    root = ET.fromstring(data)
    for el in root.iter():
        if el.tag.endswith("Cube") and el.get("time"):
            rates = {c.get("currency"): float(c.get("rate")) for c in el
                     if c.get("currency") and c.get("rate")}
            return date.fromisoformat(el.get("time")), rates
    raise ECBError("Réponse de la BCE sans taux.")


def parse_data_api_csv(data: bytes) -> tuple[date, dict]:
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    rates, day = {}, None
    for r in rows:
        try:
            d = date.fromisoformat(r["TIME_PERIOD"])
            v = float(r["OBS_VALUE"])
        except (KeyError, ValueError):
            continue
        cur = r.get("CURRENCY")
        if cur:
            rates[cur] = v
            day = max(day, d) if day else d
    if not rates:
        raise ECBError("Réponse de la BCE sans taux.")
    return day, rates


def fetch() -> tuple[date, dict]:
    """Dernière publication de la BCE (fichier quotidien, puis API de données en secours)."""
    errors = []
    for url, parser in ((DAILY_XML, parse_daily_xml), (DATA_API, parse_data_api_csv)):
        try:
            return parser(_get(url))
        except Exception as e:  # réseau, format…
            errors.append(f"{url.split('/')[2]} : {e}")
    raise ECBError("Service de la BCE injoignable (" + " ; ".join(errors) + ").")


def store(day: date, rates: dict) -> int:
    """Enregistre une publication ; renvoie le nombre de taux nouveaux ou modifiés."""
    existing = {m.quote: m for m in MarketRate.query.filter_by(source=SOURCE, rate_date=day)}
    n = 0
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for quote, rate in rates.items():
        m = existing.get(quote)
        if m is None:
            db.session.add(MarketRate(source=SOURCE, base="EUR", quote=quote, rate=rate, rate_date=day,
                                      fetched_at=now))
            n += 1
        elif abs(m.rate - rate) > 1e-12:
            m.rate, m.fetched_at = rate, now
            n += 1
    db.session.commit()
    _LATEST.clear()
    return n


def sync() -> tuple[date, int]:
    day, rates = fetch()
    return day, store(day, rates)


# ---------------------------------------------------------------------------
# Lecture du dernier taux (petit cache, vidé à chaque nouvelle publication)
# ---------------------------------------------------------------------------
_LATEST: dict = {}


class Quote(NamedTuple):
    quote: str
    rate: float
    rate_date: date
    fetched_at: datetime


def latest(quote: str, source: str = SOURCE) -> Quote | None:
    key = (source, quote)
    hit = _LATEST.get(key)
    if hit is not None and time.monotonic() - hit[0] < 60:
        return hit[1]
    m = (MarketRate.query.filter_by(source=source, quote=quote)
         .order_by(MarketRate.rate_date.desc()).first())
    q = Quote(m.quote, m.rate, m.rate_date, m.fetched_at) if m is not None else None
    _LATEST[key] = (time.monotonic(), q)
    return q


def last_publication(source: str = SOURCE):
    m = MarketRate.query.filter_by(source=source).order_by(MarketRate.rate_date.desc()).first()
    if m is None:
        return None, []
    rates = MarketRate.query.filter_by(source=source, rate_date=m.rate_date).order_by(MarketRate.quote).all()
    return m.rate_date, rates


def pair_value(pair: str, inverse: bool = False):
    """« EUR/USD » -> (valeur, Quote). ``inverse`` : euros pour 1 unité de devise."""
    base, _, quote = (pair or "").upper().partition("/")
    if base != "EUR" or not quote:
        return None, None
    m = latest(quote)
    if m is None or not m.rate:
        return None, None
    return (1 / m.rate if inverse else m.rate), m


# ---------------------------------------------------------------------------
# Actualisation automatique
# ---------------------------------------------------------------------------
_thread_started = False
_thread_lock = threading.Lock()
state = {"last_check": None, "last_error": None, "last_date": None}


def start_background_sync(app):
    """Lance (une seule fois) la tâche qui interroge la BCE toutes les N minutes."""
    global _thread_started
    minutes = float(app.config.get("ECB_SYNC_MINUTES") or 0)
    if minutes <= 0:
        return
    with _thread_lock:
        if _thread_started:
            return
        _thread_started = True

    def loop():
        while True:
            with app.app_context():
                try:
                    day, n = sync()
                    state.update(last_date=day, last_error=None)
                    if n:
                        log.info("BCE : %s taux enregistrés pour le %s", n, day)
                except Exception as e:  # on réessaie au prochain cycle
                    state["last_error"] = str(e)
                    log.warning("BCE : %s", e)
                    db.session.rollback()
                finally:
                    state["last_check"] = datetime.now()
                    db.session.remove()
            time.sleep(minutes * 60)

    threading.Thread(target=loop, name="bce-sync", daemon=True).start()
