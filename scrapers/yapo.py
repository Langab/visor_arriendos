"""
Scraper de Yapo.cl con `requests` (sin navegador).

Yapo migró (2026) a la plataforma de Encuentra24: el listado por comuna
(`/bienes-raices-alquiler-apartamentos/region-metropolitana-<comuna>?page=N`)
se entrega renderizado en el servidor, 20 avisos por página, con tarjetas
`a.item-card-link` (título, precio, gastos comunes, dormitorios, baños, m²).
Las coordenadas vienen en el payload de React del mismo HTML
(`"location":{..."lat":..,"lon":..}`), así que no hace falta abrir cada ficha.

Uso:  python scrapers/yapo.py
"""
from __future__ import annotations

import os
import re
import time

from bs4 import BeautifulSoup

import base
from base import Listing, get, log, parse_precio
import config

FUENTE = "yapo"
HOME = "https://www.yapo.cl"
MAX_PAGINAS = 80          # ~20 avisos por página; se corta antes si no hay más
CATEGORIA = {"departamento": "bienes-raices-alquiler-apartamentos",
             "casa": "bienes-raices-alquiler-casas"}

# id del aviso … lat/lon, dentro del mismo objeto JSON (escapado en el HTML)
_RE_COORD = re.compile(
    r'\\"id\\":\\"(\d{6,})\\"(?:(?!\\"id\\":\\"\d{6,}).){0,8000}?'
    r'\\"lat\\":(-?\d+\.\d+),\\"lon\\":(-?\d+\.\d+)', re.S)


def _txt(el) -> str:
    return el.get_text(" ", strip=True) if el else ""


def _int(texto: str, patron: str) -> int | None:
    m = re.search(patron, texto, re.I)
    return int(m.group(1)) if m else None


def _parse_card(a, comuna: str, coords: dict) -> Listing | None:
    href = a.get("href") or ""
    m = re.search(r"/(\d{6,})$", href)
    if not m:
        return None
    aid = m.group(1)
    precio, original = parse_precio(_txt(a.select_one(".card_price")))
    if not precio:
        return None
    gc = None
    gc_txt = _txt(a.select_one(".card_commonExpenses"))
    if gc_txt:
        gc, _ = parse_precio(gc_txt.replace("+", "").replace("Gastos comunes", ""))
    specs = _txt(a.select_one(".card_specs"))
    sup = None
    ms = re.search(r"([\d.,]+)\s*m²", specs)
    if ms:
        try:
            sup = float(ms.group(1).replace(".", "").replace(",", "."))
        except ValueError:
            pass
    sub = _txt(a.select_one(".card_subtitle"))          # "Región Metropolitana, Providencia"
    titulo = _txt(a.select_one(".card_title"))
    img = a.select_one("img")
    lat, lng = coords.get(aid, (None, None))
    lst = Listing(
        fuente=FUENTE,
        url=HOME + href if href.startswith("/") else href,
        titulo=titulo[:160],
        precio_clp=precio,
        precio_original=original,
        gastos_comunes_clp=gc,
        dormitorios=_int(specs, r"(\d+)\s*Dormitorio"),
        banos=_int(specs, r"(\d+)\s*Baño"),
        superficie_m2=sup,
        direccion=titulo[:160],
        comuna=comuna,
        corredor=True if _txt(a.select_one(".card_companyName")) else None,
        imagen=(img.get("src") or "") if img else "",
        lat=lat,
        lng=lng,
        extraido_en=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    lst.id = ""
    lst.fill_id()
    # la comuna del aviso manda (Yapo a veces mezcla comunas vecinas)
    if sub and comuna not in base_norm(sub):
        return None
    return lst


def base_norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return s.replace(" ", "")


def scrape() -> list[Listing]:
    tipo = os.environ.get("CP_TIPO", "departamento")
    cat = CATEGORIA.get(tipo, CATEGORIA["departamento"])
    resultados: dict[str, Listing] = {}
    for comuna in config.COMUNAS:
        log(f"\n› Yapo — {comuna}")
        vistos: set[str] = set()
        for pagina in range(1, MAX_PAGINAS + 1):
            url = f"{HOME}/{cat}/region-metropolitana-{comuna}"
            if pagina > 1:
                url += f"?page={pagina}"
            r = get(url)
            if not r:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            cards = soup.select("a.item-card-link")
            ids = {c.get("href") for c in cards}
            if not cards or ids <= vistos:
                log(f"  pág.{pagina}: sin avisos nuevos, fin")
                break
            vistos |= ids
            coords = {m.group(1): (float(m.group(2)), float(m.group(3)))
                      for m in _RE_COORD.finditer(r.text)}
            nuevos = 0
            for a in cards:
                try:
                    lst = _parse_card(a, comuna, coords)
                except Exception:
                    continue
                if not lst or lst.precio_clp > config.PRECIO_MAX_SCRAPE_CLP:
                    continue
                if lst.id not in resultados:
                    resultados[lst.id] = lst
                    nuevos += 1
            log(f"  pág.{pagina}: {len(cards)} avisos, +{nuevos} bajo tope (total {len(resultados)})")
            time.sleep(max(config.PAUSA_ENTRE_REQUESTS, 2))
    return list(resultados.values())


def main():
    base.guardar(FUENTE, scrape())


if __name__ == "__main__":
    main()
