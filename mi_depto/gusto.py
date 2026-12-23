"""
«A tu gusto» (23-12-2026): qué tan parecido es cada aviso a los que le han
gustado a Benjamín (sus 9 favoritos + los 2 avisos que mandó ese día).

Puntaje 0-100 = ubicación (40) + tamaño (25) + fotos (15) + precio (15) + vacío (5).

Fotos: se compara la foto de portada con las de los ejemplos usando Vision, el
análisis de imágenes que trae macOS (gusto_fotos.swift; no se instala nada ni se
sube nada a ningún servicio). Solo se comparan interiores: una fachada, una
plaza o un aviso sin foto quedan en puntaje neutro. Pesan solo 15 porque la señal
es modesta: sacando cada favorito de los ejemplos, sus fotos quedan en promedio en
el percentil 67 (50 sería azar; medido el 23-12-2026 con 7 fotos).

Los ejemplos viven en gusto_ejemplos.json. Para cambiarlos:
    python3 gusto.py --ejemplos ID ID ID …     (ids de data/master.json)
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
EJEMPLOS = os.path.join(HERE, "gusto_ejemplos.json")
CACHE = os.path.join(HERE, "data", "gusto_fotos.json")
FUENTE_SWIFT = os.path.join(HERE, "gusto_fotos.swift")
TMP = os.path.expanduser("~/Library/Caches/visor_arriendos")

GUSTO_MAX_CLP = 870_000   # los ejemplos llegan a $845.000 con gastos comunes
GUSTO_MIN = 75            # desde acá es «a tu gusto»
FOTO_NEUTRA = 8           # de 15: sin foto, o foto que no muestra el interior
EXTERIOR = ("outdoor", "sky", "land", "grass", "vehicle", "fence", "building")

_ej = None
_cache = None


def _ejemplos() -> dict:
    global _ej
    if _ej is None:
        _ej = json.load(open(EJEMPLOS, encoding="utf-8")) if os.path.exists(EJEMPLOS) else {}
    return _ej


def _fotos() -> dict:
    """{clave de la foto: puntos 0-15}; se bota si cambiaron los ejemplos."""
    global _cache
    if _cache is None:
        _cache = {}
        if os.path.exists(CACHE):
            d = json.load(open(CACHE, encoding="utf-8"))
            if d.get("version") == _ejemplos().get("version"):
                _cache = d.get("fotos", {})
    return _cache


def _clave(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def _rampa(x, x0, x1, y0, y1):
    """Lineal entre (x0,y0) y (x1,y1), plana afuera."""
    t = max(0.0, min(1.0, (x - x0) / (x1 - x0)))
    return y0 + t * (y1 - y0)


def candidato(l: dict) -> bool:
    total = l.get("total_estimado_clp")
    return bool(l.get("zona_ideal") and l.get("tipo_ok") and total and total <= GUSTO_MAX_CLP)


def puntuar(l: dict) -> None:
    """Deja en el aviso: gusto (0-100 o None), gusto_foto (0-15 o None) y a_tu_gusto."""
    l["gusto"], l["gusto_foto"], l["a_tu_gusto"] = None, None, False
    if not candidato(l):
        return
    ubic = _rampa(l["zona_dist_m"], 150, 600, 40, 12)
    m2 = l.get("superficie_m2")
    if not m2 or m2 < 20:
        tam = 13                                   # sin dato
    elif m2 <= 90:
        tam = _rampa(m2, 40, 65, 3, 25)
    else:
        tam = _rampa(m2, 90, 150, 25, 12)
    precio = _rampa(l["total_estimado_clp"], 700_000, GUSTO_MAX_CLP, 15, 5)
    vacio = 0 if l.get("amoblado") is True else 5
    foto = _fotos().get(_clave(l["imagen"])) if l.get("imagen") else None
    l["gusto_foto"] = foto
    l["gusto"] = int(round(ubic + tam + precio + vacio + (FOTO_NEUTRA if foto is None else foto)))
    l["a_tu_gusto"] = l["gusto"] >= GUSTO_MIN


# --- fotos ------------------------------------------------------------------
def _analizador() -> str:
    """Compila gusto_fotos.swift la primera vez (o si cambió)."""
    os.makedirs(TMP, exist_ok=True)
    binario = os.path.join(TMP, "gusto_fotos")
    if not os.path.exists(binario) or os.path.getmtime(binario) < os.path.getmtime(FUENTE_SWIFT):
        subprocess.run(["/usr/bin/swiftc", "-O", FUENTE_SWIFT, "-o", binario],
                       check=True, capture_output=True, timeout=300)
    return binario


def _huellas(urls: list[str]) -> dict:
    """{url: (huella normalizada, etiquetas)} de las fotos que se pudieron leer."""
    import tempfile

    import numpy as np
    import requests
    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        def bajar(url):
            try:
                r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                try:
                    im = Image.open(io.BytesIO(r.content)).convert("RGB")
                except Exception:          # AVIF (Yapo): Pillow no lo abre, macOS sí
                    if "image/" not in r.headers.get("content-type", ""):
                        return None
                    p = os.path.join(tmp, _clave(url) + ".avif")
                    open(p, "wb").write(r.content)
                    return p, url
                im.thumbnail((900, 900))
                p = os.path.join(tmp, _clave(url) + ".jpg")
                im.save(p, quality=90)
                return p, url
            except Exception:
                return None

        with ThreadPoolExecutor(6) as ex:
            rutas = dict(x for x in ex.map(bajar, urls) if x)
        if not rutas:
            return {}
        r = subprocess.run([_analizador()], input="\n".join(rutas) + "\n",
                           capture_output=True, text=True, timeout=600)
    out = {}
    for linea in r.stdout.splitlines():
        d = json.loads(linea)
        v = np.array(d["huella"])
        out[rutas[d["ruta"]]] = (v / np.linalg.norm(v), d["etiquetas"])
    return out


def _parecido(v, ej, base) -> float:
    """Parecido medio a los 3 ejemplos más cercanos, menos el parecido a una foto cualquiera."""
    import numpy as np
    return float(np.sort(ej @ v)[-3:].mean() - base @ v)


def _es_interior(etiquetas: dict) -> bool:
    return max((etiquetas.get(e, 0) for e in EXTERIOR), default=0) < 0.5


def actualizar(listings: list[dict]) -> None:
    """Analiza las fotos nuevas de los candidatos y guarda sus puntos en data/."""
    import numpy as np

    ref = _ejemplos()
    if not ref:
        return
    fotos = _fotos()
    vivas = {l["imagen"] for l in listings if candidato(l) and l.get("imagen")}
    nuevas = [u for u in vivas if _clave(u) not in fotos]
    ej, base = np.array(ref["huellas"]), np.array(ref["base"])
    n = 0
    for url, (v, et) in _huellas(nuevas).items():
        n += 1
        if et.get("swimming_pool", 0) > 0.3 or et.get("pool", 0) > 0.3:
            pts = 2                                # portada = la piscina del edificio
        elif not _es_interior(et):
            pts = None
        else:
            pts = round(_rampa(_parecido(v, ej, base), ref["bajo"], ref["alto"], 3, 15), 1)
        fotos[_clave(url)] = pts
    claves = {_clave(u) for u in vivas}
    json.dump({"version": ref["version"],
               "fotos": {k: v for k, v in sorted(fotos.items()) if k in claves}},
              open(CACHE, "w", encoding="utf-8"), indent=0)
    print(f"  A tu gusto: {n} fotos nuevas analizadas de {len(nuevas)} "
          f"({len(vivas)} avisos con foto en la zona).")


def armar_ejemplos(ids: list[str]) -> None:
    import datetime as dt

    import numpy as np

    data = json.load(open(os.path.join(HERE, "data", "master.json"), encoding="utf-8"))
    por_id = {l["id"]: l for l in data}
    faltan = [i for i in ids if i not in por_id]
    if faltan:
        sys.exit(f"No están en master.json: {faltan}")
    ejemplos = [por_id[i] for i in ids]
    h = _huellas([l["imagen"] for l in ejemplos if l.get("imagen")])
    # solo interiores: una puerta, una iglesia o una plaza no dicen cómo es el depto
    usa = {u: v for u, (v, et) in h.items()
           if _es_interior(et) and not et.get("extinguisher")}
    otros = [l["imagen"] for l in data if l.get("zona_ideal") and l.get("tipo_ok")
             and l.get("imagen") and l["id"] not in ids][:200]
    hp = {u: v for u, (v, et) in _huellas(otros).items() if _es_interior(et)}
    ej, pob = np.array(list(usa.values())), np.array(list(hp.values()))
    base = pob.mean(0)
    s = np.array([_parecido(v, ej, base) for v in pob])
    json.dump({
        "version": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "ejemplos": [{k: l.get(k) for k in ("id", "titulo", "url", "total_estimado_clp",
                     "dormitorios", "banos", "superficie_m2", "zona_ref", "zona_dist_m")}
                     | {"foto_usada": l.get("imagen") in usa} for l in ejemplos],
        "bajo": round(float(np.percentile(s, 10)), 4),
        "alto": round(float(np.percentile(s, 90)), 4),
        "base": [round(float(x), 4) for x in base],
        "huellas": [[round(float(x), 4) for x in v] for v in ej],
    }, open(EJEMPLOS, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"{len(ejemplos)} ejemplos, {len(usa)} con foto de interior; base de {len(pob)} fotos.")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--ejemplos":
        armar_ejemplos(sys.argv[2:])
    else:
        sys.exit(__doc__)
