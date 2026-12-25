"""
Consolida los JSON de data/raw/*.json en una base maestra:

  - Une todas las fuentes
  - Deduplica por id (URL) y por (dirección+precio) aproximado
  - Detecta el barrio objetivo a partir de la dirección
  - Calcula gastos comunes estimados y el TOTAL estimado
  - Marca relevancia (¿calza con dormitorios y presupuesto?)
  - Geocodifica direcciones faltantes (lat/lng) -> mapa
  - Escribe data/master.json, data/master.csv y viewer/data.js

Se ejecuta solo desde run_all.py, o suelto:  python consolidate.py
"""
from __future__ import annotations

import csv
import glob
import json
from datetime import datetime
import os
import re
import statistics
import unicodedata

import config
import geocode
import metro

DETALLE_CACHE = os.path.join(config.DATA_DIR, "detalle_cache.json")


def _cargar_detalle() -> dict:
    if os.path.exists(DETALLE_CACHE):
        try:
            return json.load(open(DETALLE_CACHE, encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return s.lower().strip()


def _detectar_barrio(direccion: str) -> str:
    d = _norm(direccion)
    for b in config.BARRIOS_OBJETIVO:
        if _norm(b) in d:
            return b
    return ""


def cargar_raw() -> list[dict]:
    listings = []
    for path in sorted(glob.glob(os.path.join(config.RAW_DIR, "*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            listings.extend(data)
            print(f"  {os.path.basename(path)}: {len(data)} avisos")
        except Exception as e:
            print(f"  (no se pudo leer {path}: {e})")
    return listings


def filtrar_invalidos(listings: list[dict]) -> list[dict]:
    """Descarta avisos de VENTA colados en resultados de arriendo (precio
    mensual imposible, ej. $158.000.000). El tope es configurable por proyecto
    (PRECIO_DESCARTE_CLP): Área Gris lo baja para descartar también arriendos
    muy fuera de su rango."""
    cap = getattr(config, "PRECIO_DESCARTE_CLP", 5_000_000)
    out = [l for l in listings
           if not (l.get("precio_clp") and l["precio_clp"] > cap)]
    if len(out) < len(listings):
        print(f"  descartados {len(listings) - len(out)} avisos sobre ${cap:,}".replace(",", "."))
    return out


def deduplicar(listings: list[dict]) -> list[dict]:
    vistos_id: dict[str, dict] = {}
    vistos_clave: set[str] = set()
    out = []
    for l in listings:
        lid = l.get("id") or ""
        if lid and lid in vistos_id:
            continue
        # clave secundaria: dirección normalizada + precio (atrapa el mismo aviso
        # republicado o cruzado entre fuentes)
        clave = f"{_norm(l.get('direccion',''))}|{l.get('precio_clp')}"
        if clave.strip("|") and clave in vistos_clave:
            continue
        # (17-12-2026) Yapo, TocToc y GoPlaceIt traen coordenadas pero su
        # "dirección" es el título: el mismo depto cruzado entre portales se
        # reconoce por punto (~10 m) + precio + dormitorios.
        clave_geo = ""
        if l.get("lat") and l.get("lng") and l.get("precio_clp"):
            clave_geo = (f"geo|{round(float(l['lat']), 4)}|{round(float(l['lng']), 4)}"
                         f"|{l.get('precio_clp')}|{l.get('dormitorios')}")
            if clave_geo in vistos_clave:
                continue
        vistos_id[lid] = l
        vistos_clave.add(clave)
        if clave_geo:
            vistos_clave.add(clave_geo)
        out.append(l)
    return out


def _parse_moneda(precio_original: str):
    """Del texto publicado deduce (moneda, monto_uf). 'UF 13,5' -> ('UF', 13.5)."""
    t = (precio_original or "").upper()
    if "UF" in t:
        num = re.sub(r"[^\d,\.]", "", t).replace(".", "").replace(",", ".")
        try:
            return "UF", round(float(num), 1) if num else None
        except ValueError:
            return "UF", None
    return "CLP", None


def _cargar_gc_descripcion() -> dict:
    """Gastos comunes leídos del texto del aviso (hoy solo mi_depto/enrich_ml.py)."""
    try:
        with open(os.path.join(config.DATA_DIR, "gc_descripcion.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def enriquecer(listings: list[dict]) -> list[dict]:
    detalle = _cargar_detalle()
    gc_desc = _cargar_gc_descripcion()
    # Hook opcional por proyecto: permite redefinir match/relevancia con otros
    # criterios (Área Gris: sin amoblar, sin estacionamiento, sin bodega).
    hook = getattr(config, "AJUSTAR_LISTING", None)
    for l in listings:
        l["barrio"] = l.get("barrio") or _detectar_barrio(l.get("direccion", ""))

        # Moneda del arriendo: UF o pesos. Si es UF guardamos el monto en UF, que
        # es el valor ESTABLE (el CLP cambia solo porque cambia la UF del día).
        l["moneda"], l["precio_uf"] = _parse_moneda(l.get("precio_original", ""))

        # Fusiona datos de la ficha de detalle (gastos comunes reales, antigüedad,
        # mascotas, estacionamientos, etc.) cuando existen.
        d = detalle.get(l.get("id", ""), {})
        for campo in ("antiguedad_anios", "admite_mascotas", "estacionamientos",
                      "bodegas", "amoblado", "piso", "orientacion",
                      "superficie_util_m2", "superficie_total_m2"):
            if campo in d:
                l[campo] = d[campo]
        if d.get("gastos_comunes_clp"):
            l["gastos_comunes_clp"] = d["gastos_comunes_clp"]
        if d.get("corredor") is not None:
            l["corredor"] = d["corredor"]

        # Sin gastos comunes en la ficha: los que diga la descripción del aviso
        # (0 si dice que van incluidos en el arriendo).
        if not l.get("gastos_comunes_clp"):
            g = gc_desc.get(l.get("id", ""), {})
            if g.get("gc") or g.get("incluidos"):
                l["gastos_comunes_clp"] = g.get("gc") or 0

        # Gastos comunes: usa el real si existe, si no estima
        gc = l.get("gastos_comunes_clp")
        l["gastos_comunes_estimado"] = gc is None
        gc_calc = gc if gc is not None else config.GASTOS_COMUNES_ESTIMADO_CLP

        precio = l.get("precio_clp")
        l["total_estimado_clp"] = (precio + gc_calc) if precio else None

        # Distancia a la estación de metro más cercana
        if l.get("lat") and l.get("lng"):
            est, linea, dist = metro.estacion_mas_cercana(l["lat"], l["lng"])
            l["metro_cercano"] = est
            l["metro_linea"] = linea
            l["metro_dist_m"] = dist
        else:
            l["metro_cercano"] = ""
            l["metro_dist_m"] = None

        # ¿Es "mariposa"? (best-effort desde el título, PI no lo trae estructurado)
        l["es_mariposa"] = "mariposa" in (l.get("titulo", "") or "").lower()

        # ¿Calza con la búsqueda?
        dorm = l.get("dormitorios") or 0
        sup = l.get("superficie_m2") or 0
        total = l.get("total_estimado_clp")
        l["calza_dormitorios"] = dorm >= config.DORMITORIOS_OBJETIVO
        l["dentro_presupuesto"] = bool(total and total <= config.PRESUPUESTO_MAX_CLP)
        l["en_barrio_objetivo"] = bool(l["barrio"])

        # Un 2D amplio (≥ SUPERFICIE_MIN_2D_M2) sirve como oficina y también califica.
        sirve_layout = dorm >= config.DORMITORIOS_OBJETIVO or \
            (dorm >= 2 and sup >= config.SUPERFICIE_MIN_2D_M2)

        # MATCH PERFECTO: layout que nos sirve (3+ piezas, o 2D amplio) + en barrio
        # objetivo + total ≤ presupuesto.
        l["match_perfecto"] = bool(
            sirve_layout and l["dentro_presupuesto"] and l["en_barrio_objetivo"]
        )

        # Puntaje de relevancia para ordenar (0-100)
        score = 0
        if l["dentro_presupuesto"]:
            score += 40
        if l["calza_dormitorios"]:
            score += 35
        elif dorm >= config.DORMITORIOS_MIN:
            score += 15
        if l["en_barrio_objetivo"]:
            score += 25
        if l.get("metro_dist_m") is not None and l["metro_dist_m"] <= 500:
            score += 5
        if l["match_perfecto"]:
            score += 10
        l["relevancia"] = score

        # Link a Google Maps (para revisar el barrio)
        if l.get("lat") and l.get("lng"):
            l["google_maps"] = f"https://www.google.com/maps/search/?api=1&query={l['lat']},{l['lng']}"
        elif l.get("direccion"):
            from urllib.parse import quote
            q = quote(f"{l['direccion']}, {l.get('comuna','')}, Santiago, Chile")
            l["google_maps"] = f"https://www.google.com/maps/search/?api=1&query={q}"
        else:
            l["google_maps"] = ""

        if hook:
            hook(l)
    return listings


def _m2_bucket(sup):
    if not sup:
        return None
    if sup < 35:
        return "<35 m²"
    if sup < 50:
        return "35-50 m²"
    if sup < 65:
        return "50-65 m²"
    if sup < 80:
        return "65-80 m²"
    return "80+ m²"


def analizar_precios(listings: list[dict]) -> list[dict]:
    """
    Análisis por características: agrupa los avisos por (ubicación × dormitorios
    × baños × tramo de m²) y compara el ARRIENDO de cada uno contra el promedio
    de su grupo. Así se detectan ofertas (bajo su grupo) y sobreprecios.

    Si el grupo fino tiene pocos avisos, cae a grupos más gruesos:
      1. barrio/comuna + dorms + baños + m²   (lo más comparable)
      2. barrio/comuna + dorms + m²
      3. comuna + dorms + m²
      4. comuna + dorms
    Se compara el arriendo solo (sin gastos comunes) porque los GC estimados
    distorsionarían la comparación.
    """
    MIN_N = 5  # mínimo de avisos para que un grupo sea comparable

    def ubic(l):
        return l.get("barrio") or l.get("comuna") or ""

    # (claves del nivel, formateador de etiqueta)
    niveles = [
        (lambda l: (ubic(l), l.get("dormitorios"), l.get("banos"),
                    _m2_bucket(l.get("superficie_m2"))),
         lambda k: f"{k[0]} · {k[1]}D {k[2]}B · {k[3]}"),
        (lambda l: (ubic(l), l.get("dormitorios"),
                    _m2_bucket(l.get("superficie_m2"))),
         lambda k: f"{k[0]} · {k[1]}D · {k[2]}"),
        (lambda l: (l.get("comuna"), l.get("dormitorios"),
                    _m2_bucket(l.get("superficie_m2"))),
         lambda k: f"{k[0]} · {k[1]}D · {k[2]}"),
        (lambda l: (l.get("comuna"), l.get("dormitorios")),
         lambda k: f"{k[0]} · {k[1]}D"),
    ]

    def valida(k):
        return all(x not in (None, "") for x in k)

    # 1) juntar precios por grupo en cada nivel
    grupos = [dict() for _ in niveles]
    for l in listings:
        if not l.get("precio_clp") or not l.get("dormitorios"):
            continue
        for i, (kf, _) in enumerate(niveles):
            k = kf(l)
            if valida(k):
                grupos[i].setdefault(k, []).append(l["precio_clp"])

    # 2) asignar a cada aviso el grupo más fino con suficientes datos
    con_delta = ofertas = caros = 0
    for l in listings:
        l["grupo_carac"] = None
        l["precio_grupo_prom"] = None
        l["grupo_n"] = None
        l["delta_grupo_pct"] = None
        l["etiqueta_precio"] = None
        if not l.get("precio_clp") or not l.get("dormitorios"):
            continue
        for i, (kf, fmt) in enumerate(niveles):
            k = kf(l)
            if not valida(k):
                continue
            precios = grupos[i].get(k, [])
            if len(precios) >= MIN_N:
                # mediana: robusta a outliers (un aviso mal publicado no
                # distorsiona el precio "típico" del grupo)
                prom = statistics.median(precios)
                delta = (l["precio_clp"] - prom) / prom * 100
                l["grupo_carac"] = fmt(k)
                l["precio_grupo_prom"] = int(round(prom))
                l["grupo_n"] = len(precios)
                l["delta_grupo_pct"] = round(delta, 1)
                l["etiqueta_precio"] = ("oferta" if delta <= -10
                                        else "caro" if delta >= 10 else "normal")
                con_delta += 1
                ofertas += l["etiqueta_precio"] == "oferta"
                caros += l["etiqueta_precio"] == "caro"
                break

    print(f"Análisis de precios: {con_delta}/{len(listings)} comparables · "
          f"{ofertas} ofertas (≤-10%) · {caros} caros (≥+10%)")
    return listings


def _uf_valor_del_dia(listings: list[dict]) -> int:
    """Valor UF usado en la extracción, derivado de los avisos en UF (clp/uf)."""
    ratios = [l["precio_clp"] / l["precio_uf"] for l in listings
              if l.get("moneda") == "UF" and l.get("precio_uf") and l.get("precio_clp")]
    return int(round(statistics.median(ratios))) if ratios else config.UF_TO_CLP_FALLBACK


def escribir_salidas(listings: list[dict], temporal: dict | None = None):
    os.makedirs(config.DATA_DIR, exist_ok=True)
    # ordena por relevancia desc y luego por total asc
    listings.sort(key=lambda l: (-l.get("relevancia", 0),
                                 l.get("total_estimado_clp") or 10**9))

    with open(config.MASTER_JSON, "w", encoding="utf-8") as f:
        json.dump(listings, f, ensure_ascii=False, indent=2)
    print(f"✔ {config.MASTER_JSON} ({len(listings)} avisos)")

    # CSV
    campos = ["id", "fuente", "titulo", "moneda", "precio_uf", "precio_clp",
              "gastos_comunes_clp",
              "gastos_comunes_estimado", "total_estimado_clp", "dormitorios",
              "banos", "superficie_m2", "antiguedad_anios", "admite_mascotas",
              "estacionamientos", "bodegas", "amoblado", "piso", "orientacion",
              "direccion", "comuna", "barrio", "metro_cercano", "metro_dist_m",
              "corredor", "plazo_entrega", "lat", "lng", "relevancia",
              "match_perfecto", "dentro_presupuesto", "calza_dormitorios",
              "es_nuevo", "precio_anterior", "precio_delta",
              "grupo_carac", "precio_grupo_prom", "delta_grupo_pct", "etiqueta_precio",
              "url", "google_maps"]
    with open(config.MASTER_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        w.writeheader()
        for l in listings:
            w.writerow(l)
    print(f"✔ {config.MASTER_CSV}")

    # data.js para el visor (evita problemas de CORS al abrir el HTML directo)
    os.makedirs(os.path.dirname(config.VIEWER_DATA_JS), exist_ok=True)
    import time
    meta = {
        "generado": time.strftime("%Y-%m-%d %H:%M"),
        "total": len(listings),
        "presupuesto_max": config.PRESUPUESTO_MAX_CLP,
        "dormitorios_objetivo": config.DORMITORIOS_OBJETIVO,
        "barrios": config.BARRIOS_OBJETIVO,
        "match_perfecto": sum(1 for l in listings if l.get("match_perfecto")),
        "con_gastos_reales": sum(1 for l in listings if not l.get("gastos_comunes_estimado")),
        "con_antiguedad": sum(1 for l in listings if l.get("antiguedad_anios") is not None),
        "en_uf": sum(1 for l in listings if l.get("moneda") == "UF"),
        "uf_valor": _uf_valor_del_dia(listings),
    }
    if temporal:
        meta.update(temporal)
    # datos fijos que el visor de cada proyecto dibuja (Mi Depto: trazados de la
    # zona ideal, el aviso de ejemplo y las Torres San Borja)
    meta.update(getattr(config, "META_EXTRA", {}) or {})
    with open(config.VIEWER_DATA_JS, "w", encoding="utf-8") as f:
        f.write("// Generado automáticamente por consolidate.py — no editar a mano.\n")
        f.write("window.META = " + json.dumps(meta, ensure_ascii=False) + ";\n")
        f.write("window.LISTINGS = " + json.dumps(listings, ensure_ascii=False) + ";\n")
    print(f"✔ {config.VIEWER_DATA_JS}")


def _fuente_colapsada(listings: list[dict]) -> bool:
    """True si Portal Inmobiliario (la fuente principal) trae MUCHO menos que
    en el master anterior: eso es señal de bloqueo anti-bot, no de mercado.
    En ese caso conviene conservar la base anterior antes que publicar una
    foto rota (cientos de 'desaparecidos' falsos en el análisis temporal)."""
    if not os.path.exists(config.MASTER_JSON):
        return False
    try:
        prev = json.load(open(config.MASTER_JSON, encoding="utf-8"))
    except Exception:
        return False
    prev_pi = sum(1 for l in prev if l.get("fuente") == "portalinmobiliario")
    ahora_pi = sum(1 for l in listings if l.get("fuente") == "portalinmobiliario")
    if prev_pi >= 50 and ahora_pi < prev_pi * 0.3:
        print(f"⚠ Portal Inmobiliario trajo {ahora_pi} avisos y el master anterior "
              f"tenía {prev_pi}: huele a bloqueo anti-bot, no a mercado.")
        return True
    return False


def _otras_fuentes_caidas(listings: list[dict]) -> bool:
    """(21-12-2026) Lo mismo que _fuente_colapsada, pero para Yapo, TocToc,
    GoPlaceIt y Chilepropiedades juntas. El 20-12 la mañana no tuvo red (todas
    las fuentes en 0) y el reintento de la tarde solo re-leyó PI: se publicó
    un master de 1.314 avisos sin las otras cuatro fuentes."""
    if not os.path.exists(config.MASTER_JSON):
        return False
    try:
        prev = json.load(open(config.MASTER_JSON, encoding="utf-8"))
    except Exception:
        return False
    prev_otras = sum(1 for l in prev if l.get("fuente") != "portalinmobiliario")
    ahora_otras = sum(1 for l in listings if l.get("fuente") != "portalinmobiliario")
    if prev_otras >= 500 and ahora_otras < prev_otras * 0.3:
        print(f"⚠ Las fuentes que no son PI trajeron {ahora_otras} avisos y el master "
              f"anterior tenía {prev_otras}: falló la extracción, no el mercado.")
        return True
    return False


# Bloqueo PARCIAL: PI trae bastante menos que ayer, pero no tan poco como para
# descartar el día (eso lo ataja _fuente_colapsada). Sin esto, los avisos que
# quedaron en las páginas bloqueadas "desaparecen" aunque sigan publicados.
OTRAS_FUENTES_MIN = 1000  # bajo esto, un colapso de PI descarta el día
RESCATE_UMBRAL = 0.9      # PI trae < 90% de lo de ayer → rescatar
RESCATE_MAX_DIAS = 3      # un aviso no visto en 3 días se da por desaparecido (4 hasta el 16-12)


def _guardar_estado_pi(listings: list[dict]) -> None:
    """Anota cuántos avisos trajo PI hoy vs el master anterior. run_daily.sh
    --reintento lo lee en la tarde para decidir si vale la pena reintentar."""
    try:
        prev = json.load(open(config.MASTER_JSON, encoding="utf-8")) \
            if os.path.exists(config.MASTER_JSON) else []
    except Exception:
        prev = []
    # el master anterior puede traer arrastrados: se comparan solo los vistos
    prev_pi = sum(1 for l in prev if l.get("fuente") == "portalinmobiliario"
                  and not l.get("arrastrado"))
    ahora_pi = sum(1 for l in listings if l.get("fuente") == "portalinmobiliario")
    hoy = datetime.now().date().isoformat()
    ruta = os.path.join(config.DATA_DIR, "estado_pi.json")
    # la 2ª consolidación del día (tras --enrich) compara contra la 1ª: se
    # conserva la referencia del día anterior, que es la que importa
    try:
        previo = json.load(open(ruta))
        if previo.get("fecha") == hoy:
            prev_pi = max(prev_pi, previo.get("pi_antes") or 0)
    except Exception:
        pass
    estado = {"fecha": hoy, "pi_hoy": ahora_pi, "pi_antes": prev_pi,
              "parcial": bool(prev_pi >= 50 and ahora_pi < prev_pi * RESCATE_UMBRAL)}
    json.dump(estado, open(ruta, "w"), indent=1)


def _rescatar_pi_parcial(listings: list[dict]) -> list[dict]:
    """Marca visto_ult = hoy en lo que llegó y, si PI vino incompleto, suma los
    avisos de PI del master anterior que hoy no aparecieron (vistos hace
    ≤ RESCATE_MAX_DIAS días) con arrastrado=True. Al día siguiente sin bloqueo,
    los que de verdad se fueron desaparecen normalmente."""
    hoy = datetime.now().date()
    for l in listings:
        l["visto_ult"] = hoy.isoformat()
        l.pop("arrastrado", None)
    if not os.path.exists(config.MASTER_JSON):
        return listings
    try:
        prev = json.load(open(config.MASTER_JSON, encoding="utf-8"))
    except Exception:
        return listings
    prev_pi = [l for l in prev if l.get("fuente") == "portalinmobiliario"]
    ahora_pi = sum(1 for l in listings if l.get("fuente") == "portalinmobiliario")
    if len(prev_pi) < 50 or ahora_pi >= len(prev_pi) * RESCATE_UMBRAL:
        return listings
    ids = {l.get("id") for l in listings}
    # verificar_vigentes.py revisó la ficha: si dice finalizada/pausada, se va ya
    try:
        import verificar_vigentes
        vig = verificar_vigentes.cargar_vigencia()
    except Exception:
        vig = {}
    rescatados = []
    se_fueron = 0
    for l in prev_pi:
        if l.get("id") in ids:
            continue
        if vig.get(l.get("id"), {}).get("estado") == "finalizada":
            se_fueron += 1
            continue
        visto = l.get("visto_ult") or (l.get("extraido_en") or "")[:10]
        try:
            dias = (hoy - datetime.fromisoformat(visto).date()).days
        except ValueError:
            continue
        if dias > RESCATE_MAX_DIAS:
            continue
        l = dict(l, arrastrado=True, visto_ult=visto)
        rescatados.append(l)
    print(f"⚠ Portal Inmobiliario trajo {ahora_pi} avisos (ayer {len(prev_pi)}): bloqueo parcial.")
    print(f"  Conservo {len(rescatados)} avisos de PI vistos hace ≤ {RESCATE_MAX_DIAS} días "
          f"que hoy no aparecieron (marcados «arrastrado»).")
    if se_fueron:
        print(f"  {se_fueron} no se conservan: su ficha dice publicación finalizada o pausada.")
    return deduplicar(listings + rescatados)


def _direccion_de_ficha(listings: list[dict]) -> None:
    """Si la ficha de detalle trae una dirección mejor que el listado (hoy solo
    Chilepropiedades, vía mi_depto/enrich_cp.py), se usa esa para geocodificar.
    Las coordenadas viejas se borran para que se recalculen con la nueva."""
    detalle = _cargar_detalle()
    for l in listings:
        d = detalle.get(l.get("id", ""), {})
        nueva = d.get("direccion_ficha")
        if nueva and nueva != l.get("direccion"):
            l["direccion"] = nueva
            if d.get("comuna_ficha"):
                l["comuna"] = d["comuna_ficha"]
            for k in ("lat", "lng", "ubicacion_aprox"):
                l.pop(k, None)


def consolidar(geo: bool = True, snapshot: bool = True):
    print("\n=== Consolidando fuentes ===")
    listings = cargar_raw()
    print(f"Total bruto: {len(listings)}")
    listings = filtrar_invalidos(listings)
    listings = deduplicar(listings)
    print(f"Tras deduplicar: {len(listings)}")
    _guardar_estado_pi(listings)
    if _otras_fuentes_caidas(listings):
        print("  Conservo la base anterior (no escribo salidas ni foto del día). "
              "Se reintenta en la próxima corrida.")
        return []
    if _fuente_colapsada(listings):
        # (17-12-2026) Con Yapo, TocToc y GoPlaceIt funcionando, un bloqueo de PI
        # ya no deja la foto rota: el rescate conserva sus avisos de los últimos
        # días y el resto de las fuentes llega completo. Solo se descarta el día
        # si las otras fuentes también vinieron flacas.
        otras = sum(1 for l in listings if l.get("fuente") != "portalinmobiliario")
        if otras < OTRAS_FUENTES_MIN:
            print("  Conservo la base anterior (no escribo salidas ni foto del día). "
                  "Se reintenta en la próxima corrida.")
            return []
        print(f"  Igual sigo: las otras fuentes trajeron {otras} avisos; "
              "los de PI se rescatan del master anterior.")
    listings = _rescatar_pi_parcial(listings)
    _direccion_de_ficha(listings)
    if geo:
        listings = geocode.geocodificar(listings)
    listings = enriquecer(listings)
    listings = analizar_precios(listings)
    # Foto fechada + comparación temporal (marca es_nuevo / precio_delta).
    # snapshot=False en la consolidación intermedia de run_all --enrich, para que
    # cada actualización genere UNA sola foto (la final, ya enriquecida).
    temporal = None
    if snapshot:
        import snapshots
        temporal = snapshots.procesar(listings)
    escribir_salidas(listings, temporal)
    # Resumen útil
    calzan = [l for l in listings if l["dentro_presupuesto"] and l["calza_dormitorios"]]
    print(f"\n→ {len(calzan)} avisos calzan con TU búsqueda "
          f"(≥{config.DORMITORIOS_OBJETIVO}D y ≤${config.PRESUPUESTO_MAX_CLP:,} total)"
          .replace(",", "."))
    return listings


if __name__ == "__main__":
    consolidar()
