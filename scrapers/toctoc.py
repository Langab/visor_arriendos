"""
Scraper de TocToc.com con `requests` (sin navegador).

TocToc es un sitio Next.js: la página de listado trae los avisos ya resueltos
en el JSON `__NEXT_DATA__` (props.pageProps.propiedades.results), con precio,
dormitorios, baños, superficie y coordenadas. No hace falta tocar su reCAPTCHA
ni su API interna: basta leer el HTML que entrega el servidor.

Cada consulta devuelve como máximo ~260 avisos (no hay paginación en el HTML),
así que pedimos la comuna completa y además cada uno de sus barrios
(`/arriendo/departamento/metropolitana/<comuna>/<barrio>`), y deduplicamos.

Uso:  python scrapers/toctoc.py
"""
from __future__ import annotations

import json
import os
import re
import time

import requests

import base
from base import Listing, get, log, parse_precio
import config

FUENTE = "toctoc"
HOME = "https://www.toctoc.com"
_HEADERS = {"User-Agent": config.USER_AGENT, "Accept-Language": "es-CL,es;q=0.9"}
_RE_NEXT = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def _datos(url: str) -> dict | None:
    # 404 = barrio sin avisos: no insistir. Cualquier otra falla (timeout,
    # 429, 5xx) se reintenta: el 18-12 un error pasajero dejó fuera todos los
    # barrios y TocToc trajo 701 avisos en vez de ~1.570.
    r = None
    for intento in range(3):
        try:
            r = requests.get(url, headers=_HEADERS, timeout=40)
        except requests.RequestException as e:
            log(f"  error de red ({e.__class__.__name__}) en {url}")
            r = None
        if r is not None and r.status_code in (200, 404):
            break
        if r is not None:
            log(f"  HTTP {r.status_code} en {url}")
        time.sleep(5 * (intento + 1))
    if r is None or r.status_code != 200:
        return None
    m = _RE_NEXT.search(r.text)
    if not m:
        return None
    try:
        return json.loads(m.group(1))["props"]["pageProps"]
    except (ValueError, KeyError):
        return None


def _barrios(pp: dict) -> list[str]:
    for f in (pp.get("estructuraPrincipal") or {}).get("filtros", []):
        if f.get("id") == "barrio":
            return [str(v.get("id")) for v in f.get("values", []) if v.get("id")]
    return []


def _num(lista) -> int | None:
    vals = []
    for v in lista or []:
        m = re.search(r"\d+", str(v))
        if m:
            vals.append(int(m.group()))
    return min(vals) if vals else None   # proyectos con varias tipologías: la menor


_RE_GC = re.compile(r"gastos?\s+comunes?[^$\d]{0,25}\$?\s*([\d.]{4,9})", re.I)


def _gastos_comunes(texto: str) -> int | None:
    m = _RE_GC.search(texto or "")
    if not m:
        return None
    try:
        v = int(m.group(1).replace(".", ""))
    except ValueError:
        return None
    return v if 10_000 <= v <= 400_000 else None


def _parse(x: dict, comuna: str, barrio: str) -> Listing | None:
    if (x.get("tipoOperacion") or "").lower() != "arriendo":
        return None
    url = x.get("urlFicha") or ""
    if not url:
        return None
    precios = {p.get("prefix"): p.get("value") for p in x.get("precios") or [] if p.get("value")}
    if precios.get("$"):
        precio, original = parse_precio("$ " + precios["$"])
    elif precios.get("UF"):
        precio, original = parse_precio("UF " + precios["UF"])
    else:
        return None
    sup = None
    for s in x.get("superficie") or []:
        try:
            sup = float(str(s).replace(",", "."))
            break
        except ValueError:
            pass
    lst = Listing(
        fuente=FUENTE,
        url=url,
        titulo=(x.get("titulo") or "").strip(),
        precio_clp=precio,
        precio_original=original,
        gastos_comunes_clp=_gastos_comunes(x.get("description") or ""),
        dormitorios=_num(x.get("dormitorios")),
        banos=_num(x.get("bannos")),
        superficie_m2=sup,
        direccion=(x.get("titulo") or "").strip(),
        comuna=comuna,
        barrio=barrio.replace("-", " ").title() if barrio else "",
        corredor=(x.get("idClientType") != 1) if x.get("idClientType") is not None else None,
        imagen=((x.get("imagenPrincipal") or {}).get("src") or ""),
        lat=x.get("latitud") or None,
        lng=x.get("longitud") or None,
        extraido_en=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    return lst.fill_id()


def scrape() -> list[Listing]:
    tipo = os.environ.get("TT_TIPO", os.environ.get("CP_TIPO", "departamento"))
    resultados: dict[str, Listing] = {}
    for comuna in config.COMUNAS:
        base_url = f"{HOME}/arriendo/{tipo}/metropolitana/{comuna}"
        log(f"\n› TocToc — {comuna}")
        pp = _datos(base_url)
        if pp is None:
            log("  ⚠ sin datos (la página no trajo __NEXT_DATA__)")
            continue
        consultas = [("", pp)]
        for barrio in _barrios(pp):
            time.sleep(max(config.PAUSA_ENTRE_REQUESTS, 2))
            d = _datos(f"{base_url}/{barrio}")
            if d is not None:
                consultas.append((barrio, d))
        for barrio, d in consultas:
            res = (d.get("propiedades") or {}).get("results") or []
            nuevos = 0
            for x in res:
                try:
                    lst = _parse(x, comuna, barrio)
                except Exception:
                    continue
                if not lst or not lst.precio_clp or lst.precio_clp > config.PRECIO_MAX_SCRAPE_CLP:
                    continue
                if lst.id not in resultados:
                    resultados[lst.id] = lst
                    nuevos += 1
                elif barrio and not resultados[lst.id].barrio:
                    resultados[lst.id].barrio = lst.barrio
            if res:
                log(f"  {barrio or '(comuna)'}: {len(res)} avisos, +{nuevos} bajo tope (total {len(resultados)})")
        time.sleep(config.PAUSA_ENTRE_REQUESTS)
    return list(resultados.values())


def main():
    base.guardar(FUENTE, scrape())


if __name__ == "__main__":
    main()
