"""
Scraper de GoPlaceIt.com con `requests` (sin navegador).

GoPlaceIt es una SPA React, pero la propia página de comuna
(`/cl/departamento/arriendo/comuna/297-providencia`) pide sus avisos a una API
pública sin autenticación:

  GET https://api.goplaceit.com/api/v4/search/all_properties
      ?country=1&mode=2&type=2&commune=<id>&page=N&per_page=100&id_currency_rent=1
  GET https://api.goplaceit.com/api/v4/properties/<id>      (ficha: lat/lng, GC)

El listado no trae coordenadas: pedimos la ficha (lat/lng, gastos comunes) de
cada aviso bajo el tope con 2+ habitaciones. Los de 1 habitación se descartan:
ningún visor los muestra y geocodificarlos por el título sería lento e impreciso.

Uso:  python scrapers/goplaceit.py
"""
from __future__ import annotations

import os
import re
import time
import unicodedata

import requests

import base
from base import Listing, log, uf_to_clp
import config

FUENTE = "goplaceit"
API = "https://api.goplaceit.com/api/v4"
WEB = "https://www.goplaceit.com/cl/propiedad/arriendo"
COMUNA_ID = {"providencia": 297, "santiago": 275, "nunoa": 294}
TIPO_ID = {"departamento": 2, "casa": 1}
DORM_MIN = 2          # los de 1 hab. no se guardan: ningún visor los muestra
MAX_FICHAS = 1500

_S = requests.Session()
_S.headers.update({
    "User-Agent": config.USER_AGENT,
    "Accept": "application/json",
    "Accept-Language": "es-CL,es;q=0.9",
    "Origin": "https://www.goplaceit.com",
    "Referer": "https://www.goplaceit.com/",
})


def _json(url: str, params: dict | None = None):
    for intento in range(3):
        try:
            r = _S.get(url, params=params, timeout=config.REQUEST_TIMEOUT)
            if r.status_code == 200:
                return r.json()
            log(f"  HTTP {r.status_code} en {r.url}")
            if r.status_code in (401, 403, 404):
                return None
        except (requests.RequestException, ValueError) as e:
            log(f"  error {e.__class__.__name__} en {url}")
        time.sleep(2 * (intento + 1))
    return None


def _slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def _precio(monto, moneda: str) -> tuple[int | None, str]:
    if not monto:
        return None, ""
    if (moneda or "").upper() == "UF":
        return int(round(float(monto) * uf_to_clp())), f"UF {monto:g}".replace(".", ",")
    return int(round(float(monto))), f"$ {int(monto):,}".replace(",", ".")


def scrape() -> list[Listing]:
    tipo = os.environ.get("CP_TIPO", "departamento")
    tipo_id = TIPO_ID.get(tipo, 2)
    resultados: dict[str, Listing] = {}
    fichas = 0
    for comuna in config.COMUNAS:
        cid = COMUNA_ID.get(comuna)
        if not cid:
            continue
        log(f"\n› GoPlaceIt — {comuna}")
        pagina, paginas = 1, 1
        while pagina <= paginas:
            d = _json(f"{API}/search/all_properties", {
                "country": 1, "mode": 2, "type": tipo_id, "commune": cid,
                "page": pagina, "per_page": 100, "id_currency_rent": 1})
            if not d:
                break
            paginas = ((d.get("meta") or {}).get("pagination") or {}).get("pages") or 1
            nuevos = 0
            for x in d.get("response") or []:
                if x.get("entidad_type") != "Property":
                    continue
                moneda = ((x.get("moneda") or {}).get("codigo_moneda") or "")
                precio, original = _precio(x.get("precio"), moneda)
                if not precio or precio > config.PRECIO_MAX_SCRAPE_CLP:
                    continue
                hab = x.get("habitaciones")
                if (hab or 0) < DORM_MIN:
                    continue
                titulo = (x.get("titulo") or "").strip()
                lst = Listing(
                    fuente=FUENTE,
                    url=f"{WEB}/{tipo}/{comuna}/{x['id']}-{_slug(titulo)}",
                    titulo=titulo[:160],
                    precio_clp=precio,
                    precio_original=original,
                    dormitorios=hab,
                    banos=x.get("banos"),
                    superficie_m2=x.get("dimension_propiedad") or None,
                    direccion=titulo[:160],
                    comuna=comuna,
                    imagen=x.get("imagen") or "",
                    extraido_en=time.strftime("%Y-%m-%dT%H:%M:%S"),
                ).fill_id()
                if lst.id in resultados:
                    continue
                if fichas < MAX_FICHAS:
                    f = _json(f"{API}/properties/{x['id']}")
                    fichas += 1
                    time.sleep(0.5)
                    if f:
                        u = f.get("ubicacion") or {}
                        lst.lat, lst.lng = u.get("lat"), u.get("lng")
                        gc = f.get("gastos_comunes")
                        if gc and f.get("id_moneda_gastos") == 1 and 5_000 <= gc <= 500_000:
                            lst.gastos_comunes_clp = int(gc)
                        lst.corredor = not bool(f.get("por_dueno"))
                        barrio = (f.get("neighborhood") or {}) if isinstance(f.get("neighborhood"), dict) else {}
                        lst.barrio = barrio.get("nombre") or ""
                resultados[lst.id] = lst
                nuevos += 1
            log(f"  pág.{pagina}/{paginas}: +{nuevos} bajo tope (total {len(resultados)}, fichas {fichas})")
            pagina += 1
            time.sleep(config.PAUSA_ENTRE_REQUESTS)
    return list(resultados.values())


def main():
    base.guardar(FUENTE, scrape())


if __name__ == "__main__":
    main()
