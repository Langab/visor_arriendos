"""
Configuración del visor MI DEPTO (la búsqueda propia de Benjamín).

Lo pedido (14-11-2026):
    «en los mismos barrios que hemos visto en los otros visores, idealmente
     Lastarria o Diagonal Paraguay, en los que pague 600 máximo con gastos
     comunes»

Traducido a criterios:
  - tope $600.000 TOTAL (arriendo + gastos comunes)
  - mismos barrios de los otros visores (Lastarria, Bellas Artes, Santa
    Isabel, San Borja, Portugal, Parque Bustamante, Barrio Italia, Salvador,
    Manuel Montt, Pedro de Valdivia, Los Leones…)
  - lo ideal: cerca de calle Lastarria o de Diagonal Paraguay (distancia en
    línea recta a esos dos trazados de OpenStreetMap)
  - (14-11-2026, después) «quiero que tenga living y dos piezas» → 2
    dormitorios o más. El living no viene como dato en los portales: todo
    depto de 2D lo tiene salvo rarezas (loft, «2 ambientes»), así que se
    exige 2D y se avisa en la tarjeta si el título dice loft/sin living.
  - amoblado: no se pidió, no se filtra (el visor tiene el filtro a mano)
  - (08-12-2026) nuevo ejemplo: «estoy buscando algo así con esos márgenes
    de precios y por esa ubicación» → Portal Inmobiliario MLC-4653480650,
    Padre Luis de Valdivia 346 (Lastarria): 1D, 1B, 35 m², piso 5,
    $500.000 + GC $75.000. Se baja a 1 dormitorio CON living (studios y
    lofts no) de 30 m² o más, y la zona ideal pasa a ser solo Lastarria.

  - (10-12-2026) «necesito que la búsqueda tenga como mínimo dos piezas y
    un baño» → vuelve a 2+ dormitorios y 1+ baño (se mantiene Lastarria).
  - (14-12-2026) «súbele máximo a 700» → tope $700.000 TOTAL (antes 600).
  - (15-12-2026) «agrega al match parque bustamante» → la zona ideal es calle
    Lastarria O el eje del Parque Bustamante (≤ 600 m de cualquiera).

  - (23-12-2026) mandó dos avisos y pidió enfocar la búsqueda en eso y en sus
    favoritos, y descartar Santa Isabel / Marín (al poniente de Vicuña Mackenna
    y al sur de Diagonal Paraguay) → zona_descartada() y gusto.py.

Match  = 2+ dormitorios y 1+ baño, ≤ $700.000 total y a ≤ 600 m de
         calle Lastarria o del Parque Bustamante.
Plan B = lo mismo en otro de los barrios de siempre.

El pipeline completo se comparte con la raíz del proyecto (../scrapers,
../consolidate.py, etc.): run_all.py de esta carpeta lo importa con ESTE
config y todas las salidas quedan dentro de mi_depto/.
"""
import math as _math
import os
import re as _re

import gusto

# ---------------------------------------------------------------------------
# Criterios de búsqueda
# ---------------------------------------------------------------------------
COMUNAS = ["providencia", "santiago", "nunoa"]

BARRIOS_OBJETIVO = [
    "Lastarria",
    "José Victorino Lastarria",
    "Diagonal Paraguay",
    "Paraguay",
    "Bellas Artes",
    "Santa Lucía",
    "San Borja",
    "Portugal",
    "Santa Isabel",
    "Parque Bustamante",
    "Bustamante",
    "Barrio Italia",
    "Salvador",
    "Manuel Montt",
    "Pedro de Valdivia",
    "Los Leones",
    "Providencia",
    "Condell",
]

# (no aplica: el formato no es criterio en esta búsqueda)
SUPERFICIE_MIN_2D_M2 = 999

PRESUPUESTO_MAX_CLP = 700_000       # 600.000 hasta el 14-12-2026

# Margen sobre el tope (los GC se suman después y el precio se negocia).
PRECIO_MAX_SCRAPE_CLP = 900_000   # 750.000 hasta el 18-12 («plan loco»)

# Arriendos sobre esto se descartan al consolidar (aliviana el visor).
PRECIO_DESCARTE_CLP = 900_000     # 800.000 hasta el 18-12

DORMITORIOS_MIN = 2          # «como mínimo dos piezas y un baño» (10-12)
DORMITORIOS_OBJETIVO = 2
BANOS_MIN = 1

# «Plan loco» (18-12-2026): 3+ dormitorios y 2+ baños, hasta $900.000 TOTAL
# (con gastos comunes), en la misma zona ideal (≤ 600 m) que el match.
PLAN_LOCO_MAX_CLP = 900_000
PLAN_LOCO_DORM = 3
PLAN_LOCO_BANOS = 2
SUPERFICIE_MIN_M2 = 30       # menos que esto es un studio aunque diga 1D

# Gastos comunes estimados cuando el aviso no los publica (2D en la zona).
GASTOS_COMUNES_ESTIMADO_CLP = 100_000

# ---------------------------------------------------------------------------
# Zona ideal: calle Lastarria y Diagonal Paraguay
# ---------------------------------------------------------------------------
# Trazados de OpenStreetMap (Overpass, 14-11-2026). Lastarria desde la
# Alameda (Metro U. Católica) hasta el Parque Forestal; Diagonal Paraguay
# desde Santa Rosa hasta Vicuña Mackenna (borde de Plaza Italia).
ZONA_IDEAL = {
    "Lastarria": [
        (-33.44021, -70.64068), (-33.43981, -70.64117), (-33.43947, -70.64119),
        (-33.43902, -70.64115), (-33.43823, -70.64108), (-33.43751, -70.64100),
        (-33.43715, -70.64108),
    ],
    # Eje del parque (polígono OSM way 41989182, 15-12-2026): de Av. Providencia
    # (Metro Baquedano) al sur hasta Rancagua/Santa Isabel.
    "Parque Bustamante": [
        (-33.43747, -70.63325), (-33.43861, -70.63282), (-33.43975, -70.63200),
        (-33.44088, -70.63175), (-33.44202, -70.63179), (-33.44316, -70.63143),
        (-33.44430, -70.63110),
    ],
    # (16-12-2026) «ese sector que va desde Lastarria hacia Baquedano»: el borde
    # del Parque Forestal, de Metro Bellas Artes a Plaza Baquedano (Nominatim).
    "Parque Forestal": [
        (-33.43641, -70.64424), (-33.43560, -70.64150), (-33.43590, -70.63900),
        (-33.43630, -70.63650), (-33.43669, -70.63412),
    ],
    # (16-12-2026) «lo mismo por Salvador y cerca de la Clínica Santa María,
    # hay casas atrás»: Población León XIII → clínica → Metro Salvador.
    "Salvador / C. Santa María": [
        (-33.43157, -70.63005), (-33.43261, -70.62868), (-33.43446, -70.62600),
    ],
    # (21-12-2026) «agrega a vaticano chico como punto de interés»: el barrio
    # entre el Parque Bustamante y Salvador (Providencia). OSM lo tiene solo como
    # punto (-33.43765, -70.62933, Nominatim); se usa un tramo corto por Condell
    # que pasa por ese punto.
    "Vaticano Chico": [
        (-33.43665, -70.62925), (-33.43865, -70.62941),
    ],
}
# (hasta 07-12 también era zona ideal; queda de referencia)
DIAGONAL_PARAGUAY = {
    "Diagonal Paraguay": [
        (-33.44226, -70.64391), (-33.44244, -70.64305), (-33.44267, -70.64246),
        (-33.44285, -70.64170), (-33.44300, -70.64101), (-33.44326, -70.63904),
        (-33.44278, -70.63699), (-33.44192, -70.63410), (-33.44184, -70.63382),
    ],
}
# (23-12-2026) «No me interesan esas en Santa Isabel, Marín o toda esa zona que
# queda bajo Vicuña Mackenna; máximo algo cerca de Diagonal Paraguay, más al sur
# no. Para el sector de Parque Bustamante, como la de Alarife Gamboa, sí».
# Se descarta lo que está al poniente de Vicuña Mackenna Y a más de una cuadra al
# sur de Diagonal Paraguay. Eje de Vicuña Mackenna: OpenStreetMap (23-12-2026).
VICUNA_MACKENNA = [
    (-33.4360, -70.63542), (-33.4380, -70.63507), (-33.4400, -70.63442),
    (-33.4420, -70.63387), (-33.4440, -70.63322), (-33.4460, -70.63271),
    (-33.4480, -70.63210), (-33.4500, -70.63141), (-33.4520, -70.63090),
    (-33.4550, -70.63002), (-33.4600, -70.62870), (-33.4650, -70.62728),
]
VICUNA_MARGEN_M = 20        # media calzada: lo que da a la avenida cuenta como poniente
DIAGONAL_MARGEN_M = 100     # «cerca de Diagonal Paraguay»: una cuadra

ZONA_IDEAL_M = 600      # "en la zona": unas 5–6 cuadras de radio

# El aviso de referencia (Padre Luis de Valdivia 346)
EJEMPLO = {"lat": -33.4392663, "lng": -70.6416372,
           "url": "https://portalinmobiliario.com/MLC-4653480650-departamento-en-arriendo-en-pleno-centro-de-santiago-_JM"}
EJEMPLO_RADIO_M = 400

# Torres San Borja (Remodelación San Borja, años 70): «puede ser cualquier
# torre San Borja» (10-12-2026). Centros de las torres de 19+ pisos que
# OpenStreetMap tiene al sur de la Alameda entre Lira y Vicuña Mackenna.
# OSM no las tiene todas: el título/dirección «Torres San Borja» también marca.
TORRES_SAN_BORJA = [
    (-33.44276, -70.64072),  # Torre 11
    (-33.44349, -70.64060),  # Torre 14 Diagonal Paraguay 390
    (-33.44290, -70.63990),  # Torre 10 Diagonal Paraguay 361
    (-33.44375, -70.63979),  # Torre 25 Diagonal Paraguay
    (-33.44229, -70.63961),  # Torre 9 Marcoleta
    (-33.44026, -70.63931),  # Torre 3
    (-33.44053, -70.63879),  # Torre 4
    (-33.44098, -70.63875),  # Torre 5
    (-33.44139, -70.63869),  # Torre 6
    (-33.44251, -70.63864),  # Torre 7
    (-33.44291, -70.63860),  # Torre 8 Avenida Portugal 87
    (-33.44196, -70.63489),  # Diagonal Paraguay 55
]
TORRE_RADIO_M = 45
ZONA_CERCA_M = 1200     # "cerca": unos 15 minutos caminando

META_EXTRA = {
    "zona_ideal": {k: [list(p) for p in v] for k, v in ZONA_IDEAL.items()},
    "zona_ideal_m": ZONA_IDEAL_M,
    "zona_cerca_m": ZONA_CERCA_M,
    "ejemplo": EJEMPLO,
    "gusto_min": gusto.GUSTO_MIN,
    "gusto_max_clp": gusto.GUSTO_MAX_CLP,
    "vicuna_mackenna": [list(p) for p in VICUNA_MACKENNA[:8]],
    "torres_san_borja": [list(p) for p in TORRES_SAN_BORJA],
}

# ---------------------------------------------------------------------------
# Conversión UF -> CLP
# ---------------------------------------------------------------------------
UF_TO_CLP_FALLBACK = 39_500

# ---------------------------------------------------------------------------
# Scraping (idéntico al visor principal)
# ---------------------------------------------------------------------------
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = 25
PAUSA_ENTRE_REQUESTS = 1.5
MAX_PAGINAS_POR_COMUNA = 5
MAX_PAGINAS_POR_BARRIO = 8

BARRIOS_PI = [
    ("barrio-lastarria-santiago-santiago-metropolitana", "santiago"),
    ("plaza-italia-providencia-santiago-metropolitana", "providencia"),
    ("bellavista-providencia-santiago-metropolitana", "providencia"),
    ("barrio-italia-providencia-santiago-metropolitana", "providencia"),
    ("pedro-de-valdivia-providencia-santiago-metropolitana", "providencia"),
    ("los-leones-providencia-santiago-metropolitana", "providencia"),
    ("manuel-montt-providencia-santiago-metropolitana", "providencia"),
    ("salvador-providencia-santiago-metropolitana", "providencia"),
]

# ---------------------------------------------------------------------------
# Rutas (todo dentro de mi_depto/)
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
RAW_DIR = os.path.join(DATA_DIR, "raw")
GEOCODE_CACHE = os.path.join(DATA_DIR, "geocode_cache.json")
MASTER_JSON = os.path.join(DATA_DIR, "master.json")
MASTER_CSV = os.path.join(DATA_DIR, "master.csv")
VIEWER_DATA_JS = os.path.join(BASE_DIR, "viewer", "data.js")
HISTORIA_DIR = os.path.join(BASE_DIR, "viewer", "historia")
HISTORIA_MAX_DIAS = 30


# ---------------------------------------------------------------------------
# Hook de match (consolidate.py lo llama por cada aviso)
# ---------------------------------------------------------------------------
def _dist_segmento_m(lat, lng, a, b) -> float:
    """Distancia en metros de un punto a un segmento (proyección local)."""
    k = 111_320.0
    kx = k * _math.cos(_math.radians(lat))
    ax, ay = (a[1] - lng) * kx, (a[0] - lat) * k
    bx, by = (b[1] - lng) * kx, (b[0] - lat) * k
    dx, dy = bx - ax, by - ay
    largo2 = dx * dx + dy * dy
    t = 0.0 if largo2 == 0 else max(0.0, min(1.0, (-ax * dx - ay * dy) / largo2))
    return _math.hypot(ax + t * dx, ay + t * dy)


def distancia_zona_ideal(lat, lng):
    """(nombre de la referencia más cercana, metros) o (None, None)."""
    if lat is None or lng is None:
        return None, None
    mejor = (None, None)
    for nombre, puntos in ZONA_IDEAL.items():
        for a, b in zip(puntos, puntos[1:]):
            d = _dist_segmento_m(lat, lng, a, b)
            if mejor[1] is None or d < mejor[1]:
                mejor = (nombre, d)
    return mejor[0], int(round(mejor[1]))


def _interpolar(puntos, x):
    """y en x sobre una línea de puntos (x, y) ordenada; plana en los extremos."""
    if x <= puntos[0][0]:
        return puntos[0][1]
    for (x0, y0), (x1, y1) in zip(puntos, puntos[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return puntos[-1][1]


_VICUNA_POR_LAT = sorted(VICUNA_MACKENNA)
_DIAGONAL_POR_LNG = sorted((lng, lat) for lat, lng in DIAGONAL_PARAGUAY["Diagonal Paraguay"])


def zona_descartada(lat, lng) -> bool:
    """Al poniente de Vicuña Mackenna y al sur de Diagonal Paraguay."""
    if lat is None or lng is None:
        return False
    borde_sur = _interpolar(_DIAGONAL_POR_LNG, lng) - DIAGONAL_MARGEN_M / 111_320.0
    if lat >= borde_sur:
        return False
    eje = _interpolar(_VICUNA_POR_LAT, lat)
    al_oriente_m = (lng - eje) * 111_320.0 * _math.cos(_math.radians(lat))
    return al_oriente_m < VICUNA_MARGEN_M


_RE_SIN_LIVING = _re.compile(r"\bloft\b|sin\s+living|2\s+ambientes|\bestudio\b|\bstudio\b|"
                            r"monoambiente|mono\s+ambiente", _re.I)
# el título contradice los dormitorios del portal ("2D" con título "1d 1b")
_RE_SAN_BORJA = _re.compile(r"san\s*borja", _re.I)   # «Torres San Borja», «San Borja, 3 dorm»…
# «Consulta / Oficina 3 privados»: se publica como depto de 3D y no lo es
_RE_OFICINA = _re.compile(r"^\s*(consulta|oficina)|\bprivados\b|consulta\s*/\s*oficina", _re.I)
_RE_TITULO_1D = _re.compile(r"\b1\s*d\b|\b1\s*dorm|\b1\s*hab|\bestudio\b|\bstudio\b", _re.I)


def _dist_m(lat1, lng1, lat2, lng2) -> float:
    k = 111_320.0
    return _math.hypot((lng2 - lng1) * k * _math.cos(_math.radians(lat1)), (lat2 - lat1) * k)


def AJUSTAR_LISTING(l: dict) -> None:
    """Match: 2+ dormitorios y 1+ baño, ≤ $700.000 total y a ≤ 600 m de
    calle Lastarria, el Parque Forestal, el Parque Bustamante, Vaticano Chico o Salvador /
    Clínica Santa María (depto o casa). Plan B: lo mismo en otro barrio de siempre.
    Plan loco: 3+ dormitorios y 2+ baños, ≤ $900.000 total, en esa misma zona.

    «Como el ejemplo» (Padre Luis de Valdivia 346: 1D, 1B, 35 m², $500.000
    + GC $75.000): match a ≤ 400 m de ese edificio."""
    ref, dist = distancia_zona_ideal(l.get("lat"), l.get("lng"))
    d_ej = None
    if l.get("lat") is not None and l.get("lng") is not None:
        d_ej = int(round(_dist_m(l["lat"], l["lng"], EJEMPLO["lat"], EJEMPLO["lng"])))
    if l.get("ubicacion_aprox"):
        ref, dist, d_ej = None, None, None   # pin en el centro de la comuna: no sirve
    torre = bool(_RE_SAN_BORJA.search((l.get("titulo") or "") + " " + (l.get("direccion") or "")))
    if not torre and d_ej is not None:
        torre = any(_dist_m(l["lat"], l["lng"], a, b) <= TORRE_RADIO_M for a, b in TORRES_SAN_BORJA)
    l["torre_san_borja"] = torre
    l["zona_ref"] = ref
    l["zona_dist_m"] = dist
    l["ejemplo_dist_m"] = d_ej
    if l.get("ubicacion_aprox") or l.get("lat") is None:
        descartada = l.get("barrio") == "Santa Isabel"   # sin punto en el mapa: por barrio
    else:
        descartada = zona_descartada(l["lat"], l["lng"])
    l["zona_descartada"] = descartada
    l["zona_ideal"] = dist is not None and dist <= ZONA_IDEAL_M and not descartada
    l["zona_cerca"] = dist is not None and dist <= ZONA_CERCA_M and not descartada
    l["en_sector"] = bool(l.get("en_barrio_objetivo") or l["zona_cerca"]) and not descartada

    # Edificios de renta con varias tipologías ("1 a 3 dormitorios, desde $X"):
    # el precio publicado es el de la unidad más chica, así que cuenta esa.
    dorm = l.get("dormitorios")
    if l.get("rango_tipologias"):
        dorm = l.get("dormitorios_min", dorm)
    sup = l.get("superficie_m2")
    titulo = l.get("titulo") or ""
    # un 2D en menos de 30 m² no existe: es el "desde" de un edificio con studios
    raro = bool(sup and dorm and dorm >= 2 and sup < 30)
    if dorm is not None and dorm >= 2 and _RE_TITULO_1D.search(titulo):
        raro = True
    l["tipologias_dudosas"] = raro or bool(l.get("rango_tipologias") and dorm != l.get("dormitorios"))

    # studio / loft: por título o por tamaño (un 1D de menos de 30 m² es un studio)
    l["sin_living"] = bool(_RE_SIN_LIVING.search(titulo)) or bool(
        sup and dorm == 1 and sup < SUPERFICIE_MIN_M2)
    # "tipo_ok": living + al menos una pieza. Se guarda también en
    # dos_piezas (nombre histórico que lee el visor).
    banos = l.get("banos")
    es_oficina = bool(_RE_OFICINA.search(titulo))
    tipo_ok = (not es_oficina and dorm is not None and dorm >= DORMITORIOS_MIN and not l["sin_living"]
               and not l["tipologias_dudosas"]
               and (banos is None or banos >= BANOS_MIN))
    l["tipo_ok"] = tipo_ok
    l["dos_piezas"] = tipo_ok

    pres = bool(l.get("dentro_presupuesto"))
    base = pres and tipo_ok
    l["match_perfecto"] = base and l["zona_ideal"]
    l["plan_b"] = base and not l["zona_ideal"] and l["en_sector"]
    # Plan loco: más grande y más caro, misma zona. Los baños tienen que estar
    # publicados (un 3D sin dato de baños no cuenta).
    total = l.get("total_estimado_clp")
    l["plan_loco"] = bool(
        total and total <= PLAN_LOCO_MAX_CLP and l["zona_ideal"]
        and dorm is not None and dorm >= PLAN_LOCO_DORM
        and banos is not None and banos >= PLAN_LOCO_BANOS
        and not l["sin_living"] and not l["tipologias_dudosas"] and not es_oficina)
    l["parecido_ejemplo"] = bool(l["match_perfecto"] and d_ej is not None
                                 and d_ej <= EJEMPLO_RADIO_M)

    score = 0
    if pres:
        score += 35
    if tipo_ok:
        score += 30
    if l["zona_ideal"]:
        score += 20
        if dist <= 300:
            score += 4
    elif l["zona_cerca"]:
        score += 12
    elif l.get("en_barrio_objetivo"):
        score += 8
    if l.get("metro_dist_m") is not None and l["metro_dist_m"] <= 500:
        score += 3
    if (sup or 0) >= 45:
        score += 3
    if l["match_perfecto"]:
        score += 8
    if l["parecido_ejemplo"]:
        score += 4
    if torre:
        score += 4          # «como en el que vivo»
    if descartada:
        score = min(score, 20)
    # (23-12-2026) «enfocar las búsquedas diarias» en lo que le ha gustado: los
    # avisos de la zona se ordenan por parecido a sus ejemplos (ver gusto.py) y
    # el resto va siempre después.
    gusto.puntuar(l)
    l["relevancia"] = l["gusto"] if l["gusto"] is not None else min(score * 35 // 100, 35)
