"""
Gastos comunes de Portal Inmobiliario leídos de la DESCRIPCIÓN del aviso, por la
API oficial de Mercado Libre (25-12-2026).

La API niega buscar avisos y ver fichas ajenas (403), pero sí entrega
/items/{id}/description. Cerca de la mitad de los avisos sin gastos comunes los
dice ahí («Gastos comunes $120.000 aprox.»).

Lo encontrado va a data/gc_descripcion.json, aparte de detalle_cache.json: si se
mezclaran, enrich_pi creería que ya abrió esas fichas y no traería el resto
(antigüedad, piso, mascotas…). consolidate.py lo usa solo si la ficha no dio un valor.
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests

import base
import config
import pi_api

ARCHIVO = os.path.join(config.DATA_DIR, "gc_descripcion.json")
MAX_AVISOS = 400          # por corrida
MINIMO, MAXIMO = 20_000, 400_000

_GC = r"(?:gastos?\s+com[uú]n(?:es)?|\bgg?\.?\s?cc?\b\.?)"
_NUM = r"(\d{1,3}(?:[.,]\d{3})+|\d{2,6})(?![\d%])(?:[.,]?-)?\s*(mil\b)?"
# entre «gastos comunes» y el monto solo se aceptan palabras de relleno: así no
# se toma la garantía, la renta exigida ni otro monto que venga después
_RELLENO = (r"(?:[\s:;.,()\-–$~]|\b(?:de|del|son|es|a|el|entre|aprox(?:imad[oa]s?|imadamente)?|promedio|fijos?|base"
            r"|mensual(?:es)?|ascienden?|asciende|alrededor|solo|sólo|muy|bajos?|departamento|clp|pesos"
            r"|agua|caliente|fr[ií]a|electricidad|y|gas|que|suman|incluida|incluye)\b)*")
_RE_MONTO = re.compile(_GC + _RELLENO + r"\$?\s*" + _NUM +
                       r"(?:\s*(?:a|y|-|–|e)\s*\$?\s*" + _NUM + r")?", re.I)
_RE_UF = re.compile(_GC + r"[\s:.\-]*(?:de\s+)?(?:UF\s*(\d{1,2}(?:[.,]\d{1,2})?)|(\d{1,2}(?:[.,]\d{1,2})?)\s*UF)", re.I)
_RE_INCLUIDOS = re.compile(
    _GC + r"(?:\s+del\s+(?:condominio|edificio))?(?:\s+y\s+agua)?\s+(?:est[aá]n\s+|van\s+|ya\s+)*inclu[ií]d[oa]s?"
    r"(?!\s+(?:el|la|los|las)\b)", re.I)
_RE_NO = re.compile(r"\bno\s+(?:\w+\s+){0,2}$", re.I)


def _monto(num: str, mil) -> int:
    n = int(re.sub(r"\D", "", num))
    return n * 1000 if mil and n < 1000 else n


def leer(desc: str, uf: int) -> tuple[int | None, bool]:
    """(gastos comunes, incluidos en el arriendo). Si dan un rango, el valor alto."""
    t = re.sub(r"\s+", " ", desc or "")
    for m in _RE_MONTO.finditer(t):
        vals = [_monto(m.group(1), m.group(2))]
        if m.group(3):
            vals.append(_monto(m.group(3), m.group(4)))
        vals = [v for v in vals if MINIMO <= v <= MAXIMO]
        if vals:
            return max(vals), False
    for m in _RE_UF.finditer(t):
        v = int(round(float((m.group(1) or m.group(2)).replace(",", ".")) * uf))
        if MINIMO <= v <= MAXIMO:
            return v, False
    for m in _RE_INCLUIDOS.finditer(t):
        if not _RE_NO.search(t[:m.start()]):
            return None, True
    return None, False


def _cargar() -> dict:
    try:
        with open(ARCHIVO, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def actualizar(listings: list[dict]) -> None:
    if not pi_api.disponible():
        print("  enrich_ml: sin claves de Mercado Libre")
        return
    cache = _cargar()
    pend = [l for l in listings
            if l.get("fuente") == "portalinmobiliario" and l.get("gastos_comunes_estimado")
            and l.get("tipo_ok") and not l.get("zona_descartada") and l["id"] not in cache
            and re.search(r"MLC-?\d+", l.get("url") or "")][:MAX_AVISOS]
    if not pend:
        print("  enrich_ml: ningún aviso nuevo por revisar")
        return
    token = pi_api._token()
    if not token:
        return
    uf = base.uf_to_clp()

    def pedir(l):
        time.sleep(0.2)
        mlc = re.search(r"MLC-?(\d+)", l["url"]).group(1)
        try:
            r = requests.get(f"{pi_api.API}/items/MLC{mlc}/description", timeout=20,
                             headers={"Authorization": f"Bearer {token}"})
            return l["id"], (r.json().get("plain_text") or "") if r.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return l["id"], None

    leidos = con = 0
    with ThreadPoolExecutor(4) as ex:
        for i, desc in ex.map(pedir, pend):
            if desc is None:          # falló o ya no existe: se reintenta otro día
                continue
            leidos += 1
            gc, incluidos = leer(desc, uf)
            cache[i] = {"gc": gc, "incluidos": incluidos}
            con += bool(gc or incluidos)
    with open(ARCHIVO, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)
    print(f"  enrich_ml: {leidos} descripciones leídas de {len(pend)}, {con} con gastos comunes")
