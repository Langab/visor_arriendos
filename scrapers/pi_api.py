"""
Portal Inmobiliario por la API oficial de Mercado Libre (21-12-2026).

Portal Inmobiliario es de Mercado Libre: sus avisos son ítems «MLC-…» de la
categoría Inmuebles. La API pública de búsqueda pide un token desde 2025, y la
página web pone un muro anti-bot a los programas. Con una aplicación registrada
en developers.mercadolibre.cl la API entrega los mismos avisos sin muro.

Claves: un archivo FUERA del repositorio (no se sube a GitHub ni a iCloud):

    ~/.config/visor_arriendos/mercadolibre.json
    {"client_id": "...", "client_secret": "..."}

    (opcional) "refresh_token": "..."  si la cuenta no permite client_credentials

El token de acceso (dura ~6 h) se guarda en el mismo directorio.
Si no hay archivo de claves, disponible() es False y el scraper web sigue igual.

Uso de prueba:  python3 scrapers/pi_api.py --probar
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import base  # noqa: E402
from base import Listing, log  # noqa: E402

import requests  # noqa: E402

FUENTE = "portalinmobiliario"
API = "https://api.mercadolibre.com"
DIR_CLAVES = os.path.expanduser("~/.config/visor_arriendos")
ARCH_CLAVES = os.path.join(DIR_CLAVES, "mercadolibre.json")
ARCH_TOKEN = os.path.join(DIR_CLAVES, "mercadolibre_token.json")

# Categorías (GET /categories/MLC1472 y MLC1466, 21-12-2026)
CAT_DEPTOS_ARRIENDO = "MLC6407"
CAT_CASAS_ARRIENDO = "MLC6406"
# Ubicaciones (GET /classified_locations/states/TUxDUE1FVEExM2JlYg)
ESTADO_RM = "TUxDUE1FVEExM2JlYg"
CIUDADES = {
    "providencia": "TUxDQ1BST2NhYjU3",
    "santiago": "TUxDQ1NBTjk4M2M",
    "nunoa": "TUxDQ9FV0WU0MmM2",
}
LIMITE = 50        # máximo por página de la API
OFFSET_MAX = 1000  # la búsqueda no pagina más allá


# ---------------------------------------------------------------------------
# Claves y token
# ---------------------------------------------------------------------------
def _leer(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _guardar_privado(path, data):
    os.makedirs(DIR_CLAVES, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)


def disponible() -> bool:
    c = _leer(ARCH_CLAVES) or {}
    vals = [str(c.get("client_id") or ""), str(c.get("client_secret") or "")]
    return all(v and not v.startswith("PEGA_AQUI") for v in vals)


def _token() -> str | None:
    t = _leer(ARCH_TOKEN) or {}
    if t.get("access_token") and t.get("vence", 0) > time.time() + 120:
        return t["access_token"]
    c = _leer(ARCH_CLAVES) or {}
    intentos = [{"grant_type": "client_credentials"}]
    if c.get("refresh_token"):
        intentos.append({"grant_type": "refresh_token", "refresh_token": c["refresh_token"]})
    for extra in intentos:
        datos = {"client_id": c.get("client_id"), "client_secret": c.get("client_secret"), **extra}
        try:
            r = requests.post(f"{API}/oauth/token", data=datos, timeout=20,
                              headers={"Accept": "application/json"})
        except requests.RequestException as e:
            log(f"  API ML: no se pudo pedir token ({e})")
            return None
        if r.status_code == 200:
            j = r.json()
            _guardar_privado(ARCH_TOKEN, {"access_token": j["access_token"],
                                          "vence": time.time() + int(j.get("expires_in", 21600))})
            if j.get("refresh_token"):   # el refresh token rota: guardar el nuevo
                c["refresh_token"] = j["refresh_token"]
                _guardar_privado(ARCH_CLAVES, c)
            return j["access_token"]
        log(f"  API ML: token con {extra['grant_type']} → {r.status_code} {r.text[:160]}")
    return None


# ---------------------------------------------------------------------------
# Búsqueda
# ---------------------------------------------------------------------------
def _buscar(token, params) -> dict | None:
    for intento in range(3):
        try:
            r = requests.get(f"{API}/sites/MLC/search", params=params, timeout=25,
                             headers={"Authorization": f"Bearer {token}"})
        except requests.RequestException as e:
            log(f"  API ML: error de red ({e}); reintento")
            time.sleep(3 * (intento + 1))
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429:
            time.sleep(10 * (intento + 1))
            continue
        log(f"  API ML: búsqueda → {r.status_code} {r.text[:200]}")
        return None
    return None


def _attr(item, *ids):
    for a in item.get("attributes") or []:
        if a.get("id") in ids:
            return a
    return None


def _num(a):
    if not a:
        return None
    vs = a.get("value_struct") or {}
    if isinstance(vs.get("number"), (int, float)):
        return vs["number"]
    return base.parse_float(a.get("value_name") or "")


def _url(item) -> str:
    """Misma forma que guarda el scraper web (portalinmobiliario.com/MLC-…-_JM),
    para que el id de un aviso no cambie al pasar de la web a la API."""
    u = (item.get("permalink") or "").split("?")[0].split("#")[0]
    return u.replace("://www.portalinmobiliario.com", "://portalinmobiliario.com")


def _a_listing(item, comuna: str, uf: int) -> Listing | None:
    u = _url(item)
    if not u:
        return None
    precio, moneda = item.get("price"), item.get("currency_id")
    if precio is None:
        return None
    if moneda == "CLF":     # UF
        precio_clp, original = int(round(precio * uf)), f"UF {precio:g}"
    else:
        precio_clp, original = int(round(precio)), f"$ {int(precio):,}".replace(",", ".")
    dorm = _num(_attr(item, "BEDROOMS"))
    banos = _num(_attr(item, "FULL_BATHROOMS", "BATHROOMS"))
    sup = _num(_attr(item, "COVERED_AREA", "TOTAL_AREA"))
    gc = _num(_attr(item, "MAINTENANCE_FEE"))
    loc = item.get("location") or {}
    barrio = ((loc.get("neighborhood") or {}).get("name")) or ""
    ciudad = ((loc.get("city") or {}).get("name")) or comuna.replace("nunoa", "ñuñoa").title()
    direccion = ", ".join(x for x in [loc.get("address_line") or "", barrio, ciudad] if x)
    lat, lng = loc.get("latitude"), loc.get("longitude")
    lst = Listing(
        fuente=FUENTE, url=u, titulo=(item.get("title") or "")[:160],
        precio_clp=precio_clp, precio_original=original,
        gastos_comunes_clp=int(gc) if gc else None,
        dormitorios=int(dorm) if dorm is not None else None,
        banos=int(banos) if banos is not None else None,
        superficie_m2=float(sup) if sup else None,
        direccion=direccion, comuna=ciudad, barrio=barrio,
        imagen=(item.get("thumbnail") or "").replace("http://", "https://"),
        lat=float(lat) if isinstance(lat, (int, float)) and lat else None,
        lng=float(lng) if isinstance(lng, (int, float)) and lng else None,
        extraido_en=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    return lst.fill_id()


def _recorrer(token, params, comuna, uf, tope, out, etiqueta) -> int:
    """Pagina una búsqueda; devuelve el total que informa la API."""
    total = None
    for offset in range(0, OFFSET_MAX, LIMITE):
        j = _buscar(token, {**params, "offset": offset, "limit": LIMITE})
        if not j:
            break
        if total is None:
            total = (j.get("paging") or {}).get("total", 0)
            log(f"  {etiqueta}: {total} avisos según la API")
        res = j.get("results") or []
        for it in res:
            lst = _a_listing(it, comuna, uf)
            if lst and lst.precio_clp <= tope and lst.id not in out:
                out[lst.id] = lst
        if len(res) < LIMITE or offset + LIMITE >= (total or 0):
            break
        time.sleep(0.4)
    return total or 0


def scrape(categoria: str = CAT_DEPTOS_ARRIENDO, comunas=None) -> list[Listing] | None:
    """None si la API no está disponible o no responde (el llamador usa la web)."""
    import config
    if not disponible():
        return None
    token = _token()
    if not token:
        return None
    uf = base.uf_to_clp()
    tope = config.PRECIO_MAX_SCRAPE_CLP
    out: dict[str, Listing] = {}
    for comuna in comunas or config.COMUNAS:
        cid = CIUDADES.get(comuna)
        if not cid:
            continue
        log(f"\n› API Mercado Libre — comuna: {comuna}")
        params = {"category": categoria, "state": ESTADO_RM, "city": cid,
                  "price": f"*-{tope}", "sort": "price_asc"}
        total = _recorrer(token, params, comuna, uf, tope, out, comuna)
        if total > OFFSET_MAX:
            # más de 1.000: se divide por barrio para no perder la cola
            try:
                barrios = requests.get(f"{API}/classified_locations/cities/{cid}",
                                       timeout=20).json().get("neighborhoods") or []
            except (requests.RequestException, ValueError):
                barrios = []
            for b in barrios:
                _recorrer(token, {**params, "neighborhood": b["id"]}, comuna, uf, tope, out,
                          f"{comuna} / {b['name']}")
        log(f"  total acumulado: {len(out)}")
    return list(out.values())


def main():
    log("=== Portal Inmobiliario por API de Mercado Libre ===")
    res = scrape()
    if res is None:
        log("API no disponible (sin claves o sin token).")
        return
    base.guardar(FUENTE, res)


if __name__ == "__main__":
    if "--probar" in sys.argv:
        if not disponible():
            print(f"Falta {ARCH_CLAVES} con client_id y client_secret.")
            sys.exit(1)
        tok = _token()
        print("token:", "OK" if tok else "NO")
        if tok:
            j = _buscar(tok, {"category": CAT_DEPTOS_ARRIENDO, "state": ESTADO_RM,
                              "city": CIUDADES["providencia"], "limit": 3})
            if j:
                print("total Providencia:", (j.get("paging") or {}).get("total"))
                for it in j.get("results") or []:
                    l = _a_listing(it, "providencia", base.uf_to_clp())
                    print(" ", l and (l.titulo, l.precio_clp, l.dormitorios, l.banos, l.lat, l.url))
                    print("   atributos:", [a.get("id") for a in it.get("attributes") or []][:20])
    else:
        main()
