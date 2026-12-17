"""
Scraper de Yapo.cl.

En 2026 Yapo pasó a la plataforma de Encuentra24 (Next.js). La búsqueda por
comuna ya no va con `?q=<comuna>` (eso redirige con 308 al listado de todo
Chile): la comuna va en la ruta, la página en el sufijo de la categoría y el
tope de precio en `q` (Yapo convierte solo los avisos en UF):

  /bienes-raices-alquiler-apartamentos/region-metropolitana-providencia
  /bienes-raices-alquiler-apartamentos.2/region-metropolitana-providencia   (pág. 2)
  ?q=f_price.-850000&sort=f_added&dir=desc   (tope de precio, más recientes primero)

Los avisos vienen como JSON en el payload de Next (`self.__next_f.push(...)`,
clave "initialResults"): precio (CLP, o UF como "CLF"), gastos comunes,
dormitorios, baños, m², dirección, coordenadas, fotos y tipo de anunciante.
Si el JSON no aparece, se leen las tarjetas del HTML (`a.item-card-link`),
que traen menos datos (sin dirección ni coordenadas).

Hoy `requests` carga la página (~2 s). Si vuelve un muro anti-bot, Yapo se
salta ese día (no se usa navegador sigiloso para esquivarlo).
(17-12-2026) Hasta 60 páginas por comuna (antes 5 = solo los 100 más
recientes) y tipo «casa» vía CP_TIPO para mi_depto/buscar_casas.py.

Uso:  python scrapers/yapo.py
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata

import base
from base import Listing, get, log, uf_to_clp
import config

FUENTE = "yapo"
HOME = "https://www.yapo.cl"
CAT = "/bienes-raices-alquiler-apartamentos"
CAT_CASAS = "/bienes-raices-alquiler-casas"
MAX_PAGINAS = 60   # 20 avisos por página; corta antes según totalPages
PRECIO_MIN_CLP = 100_000  # bajo esto son arriendos diarios, oficinas o errores ($650)

_RSC = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return s.lower().strip()


def _slug(comuna: str) -> str:
    return "region-metropolitana-" + re.sub(r"[^a-z0-9]+", "-", _norm(comuna)).strip("-")


def _nombre_comuna(comuna: str) -> str:
    return comuna.replace("nunoa", "ñuñoa").title()


def _url(comuna: str, pagina: int) -> str:
    base_cat = CAT_CASAS if os.environ.get("CP_TIPO") == "casa" else CAT
    cat = base_cat if pagina == 1 else f"{base_cat}.{pagina}"
    tope = getattr(config, "PRECIO_MAX_SCRAPE_CLP", None)
    q = f"q=f_price.-{tope}&" if tope else ""
    return f"{HOME}{cat}/{_slug(comuna)}?{q}sort=f_added&dir=desc"


# ---------------------------------------------------------------------------
# Descarga
# ---------------------------------------------------------------------------
def _obtener(url: str) -> tuple[str | None, str]:
    """(HTML, URL final) con requests. Si Yapo devuelve otra cosa (muro
    anti-bot), se informa y se sigue sin Yapo."""
    r = get(url)
    if r is not None and ("initialResults" in r.text or "item-card-link" in r.text):
        return r.text, r.url
    log("  ⚠ Yapo no entregó avisos (¿bloqueo?): se salta esta búsqueda")
    return None, url


# ---------------------------------------------------------------------------
# Parseo
# ---------------------------------------------------------------------------
def _precio(valor, moneda: str) -> tuple[int | None, str]:
    """(CLP, texto publicado). 'CLF' es la UF. El texto va en formato chileno
    ('UF 18,95', '$ 460.000') porque consolidate.py lo relee para la moneda."""
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return None, ""
    if v <= 0:
        return None, ""
    if moneda in ("CLF", "UF"):
        return int(round(v * uf_to_clp())), "UF " + f"{v:g}".replace(".", ",")
    return int(round(v)), "$ " + f"{int(round(v)):,}".replace(",", ".")


def _gastos(valor, moneda: str) -> int | None:
    clp, _ = _precio(valor, moneda)
    return clp if clp and clp >= 1000 else None  # hay avisos con "130" (en miles)


def _int(v) -> int | None:
    m = re.search(r"\d+", str(v if v is not None else ""))
    return int(m.group()) if m else None


def _m2(*valores) -> float | None:
    for v in valores:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f >= 10:  # descarta basura tipo "3"
            return f
    return None


def _foto(src) -> str:
    src = str(src or "")
    # los avisos sin fotos traen un relleno genérico (/images/temp/img1.jpg)
    return src if src.startswith("http") and "/images/temp/" not in src else ""


def _barrio(texto: str) -> str:
    t = _norm(texto)
    for b in config.BARRIOS_OBJETIVO:
        if _norm(b) in t:
            return b
    return ""


def _avisos_json(html: str) -> tuple[list[dict], int] | None:
    """(avisos, total de páginas) desde el payload de Next, o None si no está."""
    try:
        s = "".join(json.loads(m.group(1)) for m in _RSC.finditer(html))
        i = s.find('"initialResults":')
        if i < 0:
            return None
        res, _ = json.JSONDecoder().raw_decode(s, i + len('"initialResults":'))
        meta = res.get("metadata") or {}
        return [a for a in res.get("data") or [] if isinstance(a, dict)], _int(meta.get("totalPages")) or 0
    except (ValueError, TypeError, AttributeError):
        return None


def _parse_aviso(a: dict, comuna: str) -> Listing | None:
    link = a.get("link") or ""
    if not re.search(r"/\d{6,}$", link):
        return None
    region = a.get("regionName") or ""
    if region and _norm(region) != _norm(comuna):  # destacados de otra comuna
        return None

    rent = a.get("rent") if isinstance(a.get("rent"), dict) else {}
    valor = (rent.get("amount") or {}).get("value") or a.get("price_value")
    moneda = (rent.get("currency") or {}).get("symbol") or (
        "CLF" if a.get("price_symbol") == "UF" else "CLP")
    precio_clp, precio_orig = _precio(valor, moneda)

    gc = None
    mc = a.get("maintenanceCost")
    if isinstance(mc, dict):
        gc = _gastos((mc.get("amount") or {}).get("value"),
                     (mc.get("currency") or {}).get("symbol") or "CLP")

    nombre = _nombre_comuna(comuna)
    calle = (a.get("exactAddress") or "").strip()
    direccion = calle if _norm(nombre) in _norm(calle) else ", ".join(x for x in (calle, nombre) if x)

    # Punto del mapa del aviso. Si el anunciante lo ocultó, no lo publicamos:
    # geocode.py lo ubica por la dirección o el centro de la comuna.
    lat = lng = None
    loc = a.get("location") if isinstance(a.get("location"), dict) else {}
    if str(a.get("hideMapMarker")).lower() not in ("true", "1"):
        try:
            la, lo = float(loc.get("lat")), float(loc.get("lon"))
            if -34.0 < la < -33.0 and -71.2 < lo < -70.3:  # dentro de Santiago
                lat, lng = la, lo
        except (TypeError, ValueError):
            pass

    tipo = _norm(a.get("advertiserType"))
    corredor = False if tipo in ("propietario", "particular") else (True if tipo else None)

    imagen = a.get("principalImage") or next(iter(a.get("images") or []), "")
    titulo = (a.get("title") or "").strip()

    lst = Listing(
        fuente=FUENTE, url=HOME + link, titulo=titulo[:160],
        precio_clp=precio_clp, precio_original=precio_orig,
        gastos_comunes_clp=gc,
        dormitorios=_int(a.get("rooms")), banos=_int(a.get("bathrooms")),
        superficie_m2=_m2(a.get("square"), a.get("lotSize")),
        direccion=direccion, comuna=nombre, barrio=_barrio(f"{titulo} {direccion}"),
        corredor=corredor, imagen=_foto(imagen),
        lat=lat, lng=lng, extraido_en=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    return lst.fill_id()


def _txt(t, sel: str) -> str:
    els = t.css(sel)
    return els[0].get_all_text(strip=True) if els else ""


def _precio_tarjeta(txt: str) -> tuple[str, str]:
    """'$ 1,050,000' / 'UF 18.95' (las tarjetas usan formato en-US) → (valor, moneda)."""
    num = re.sub(r"[^\d.]", "", (txt or "").replace(",", ""))
    return num, ("CLF" if "UF" in (txt or "").upper() else "CLP")


def _parse_tile(t, comuna: str) -> Listing | None:
    """Respaldo: una tarjeta del HTML (`a.item-card-link`) cuando no vino el JSON."""
    href = t.attrib.get("href", "")
    if not re.search(r"/\d{6,}$", href):
        return None
    sub = _txt(t, ".card_subtitle")  # "Región Metropolitana, Providencia"
    if sub and _norm(comuna) not in _norm(sub):
        return None

    precio_clp, precio_orig = _precio(*_precio_tarjeta(_txt(t, ".card_price")))
    gc = _gastos(*_precio_tarjeta(_txt(t, ".card_commonExpenses")))

    dorm = banos = m2 = None
    for s in t.css(".card_spec"):
        svg = s.css("svg")
        icono = svg[0].attrib.get("class", "") if svg else ""
        txt = s.get_all_text(strip=True)
        if "lucide-bed" in icono:
            dorm = _int(txt)
        elif "lucide-bath" in icono:
            banos = _int(txt)
        elif "m²" in txt:
            m2 = _m2(re.sub(r"[^\d.]", "", txt))

    img = t.css("img.card_image")
    titulo = _txt(t, ".card_title")
    nombre = _nombre_comuna(comuna)

    lst = Listing(
        fuente=FUENTE, url=href if href.startswith("http") else HOME + href,
        titulo=titulo[:160], precio_clp=precio_clp, precio_original=precio_orig,
        gastos_comunes_clp=gc, dormitorios=dorm, banos=banos, superficie_m2=m2,
        direccion=nombre, comuna=nombre, barrio=_barrio(titulo),
        imagen=_foto(img[0].attrib.get("src") if img else ""),
        extraido_en=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    return lst.fill_id()


def _leer_pagina(html: str, comuna: str) -> tuple[list[Listing], int, int]:
    """(avisos parseados, avisos en la página, total de páginas o 0)."""
    datos = _avisos_json(html)
    if datos is not None:
        crudos, paginas = datos
        parse = _parse_aviso
    else:
        try:
            from scrapling.parser import Selector
        except ImportError:
            return [], 0, 0
        crudos, paginas = Selector(html).css("a.item-card-link"), 0
        parse = _parse_tile
    out = []
    for c in crudos:
        try:
            lst = parse(c, comuna)
        except Exception:
            continue
        if lst:
            out.append(lst)
    return out, len(crudos), paginas


def scrape() -> list[Listing]:
    log("\n› Yapo.cl")
    resultados: dict[str, Listing] = {}
    for comuna in config.COMUNAS:
        for pagina in range(1, MAX_PAGINAS + 1):
            url = _url(comuna, pagina)
            log(f"  {comuna} pág.{pagina}  ({url})")
            html, final = _obtener(url)
            if not html:
                break
            if _slug(comuna) not in final:
                log(f"  redirigió a {final} (¿cambió la URL de búsqueda?)")
                break
            avisos, crudos, paginas = _leer_pagina(html, comuna)
            if not crudos:
                log("  sin avisos (¿cambió el sitio?)" if pagina == 1 else "  sin más avisos")
                break
            nuevos = 0
            for lst in avisos:
                if (lst.precio_clp or 0) >= PRECIO_MIN_CLP and lst.id not in resultados:
                    resultados[lst.id] = lst
                    nuevos += 1
            log(f"  +{nuevos} de {crudos} avisos (total {len(resultados)})")
            if paginas and pagina >= paginas:
                break
            time.sleep(config.PAUSA_ENTRE_REQUESTS)
    return list(resultados.values())


def main():
    base.guardar(FUENTE, scrape())


if __name__ == "__main__":
    main()
