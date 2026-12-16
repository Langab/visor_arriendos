"""
Sistema de "fotos" (snapshots) fechadas para análisis temporal.

Cada vez que se consolida, se guarda una foto compacta de la base en
data/snapshots/<fecha>.json y se compara con la foto anterior para detectar:
  - avisos NUEVOS (aparecieron desde la última actualización)
  - CAMBIOS DE PRECIO (subieron / bajaron)
  - avisos que DESAPARECIERON

Además mantiene data/snapshots/index.json con un resumen por fecha (serie
temporal) que alimenta la pestaña "Análisis temporal" del visor.
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import time

import config

SNAP_DIR = os.path.join(config.DATA_DIR, "snapshots")
INDICE = os.path.join(SNAP_DIR, "index.json")

# Campos que guardamos por aviso en la foto (compacto)
_CAMPOS = ("id", "titulo", "url", "fuente", "moneda", "precio_uf", "precio_clp",
           "total_estimado_clp", "dormitorios", "barrio", "comuna", "match_perfecto")


def _precio_nativo(e: dict):
    """Precio en su moneda estable: (moneda, monto). UF si aplica, si no CLP."""
    if e and e.get("moneda") == "UF" and e.get("precio_uf"):
        return "UF", e["precio_uf"]
    return "CLP", e.get("precio_clp") if e else None


def _foto_compacta(listings: list[dict]) -> dict:
    return {l["id"]: {k: l.get(k) for k in _CAMPOS} for l in listings if l.get("id")}


def _ultima_foto() -> tuple[str | None, dict]:
    """Devuelve (fecha, {id: entry}) de la foto más reciente ya guardada."""
    os.makedirs(SNAP_DIR, exist_ok=True)
    fotos = sorted(glob.glob(os.path.join(SNAP_DIR, "20*.json")))
    if not fotos:
        return None, {}
    ult = fotos[-1]
    fecha = os.path.splitext(os.path.basename(ult))[0]
    try:
        return fecha, json.load(open(ult, encoding="utf-8"))
    except Exception:
        return None, {}


def _cargar_indice() -> list[dict]:
    if os.path.exists(INDICE):
        try:
            return json.load(open(INDICE, encoding="utf-8"))
        except Exception:
            return []
    return []


def _guardar_historia_viewer(listings: list[dict], fecha: str) -> list[str]:
    """
    Guarda la foto COMPLETA del día en viewer/historia/<fecha>.js (con todos los
    campos, para que el visor pueda mostrar ese día tal cual). El visor la carga
    bajo demanda al elegir la fecha. Conserva solo las últimas HISTORIA_MAX_DIAS.
    Devuelve la lista de fechas disponibles (desc, la más reciente primero).
    """
    os.makedirs(config.HISTORIA_DIR, exist_ok=True)
    # Una foto por DÍA: el archivo del día se sobrescribe, así queda la última
    # actualización de cada día (el "corte" que pidió el usuario).
    dia = fecha[:10]  # YYYY-MM-DD
    path = os.path.join(config.HISTORIA_DIR, f"{dia}.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write("window.HISTORIA=window.HISTORIA||{};\n")
        f.write(f'window.HISTORIA["{dia}"]=' +
                json.dumps(listings, ensure_ascii=False) + ";\n")

    # poda: deja solo los últimos N días
    fotos = sorted(glob.glob(os.path.join(config.HISTORIA_DIR, "20*.js")))
    for viejo in fotos[:-config.HISTORIA_MAX_DIAS]:
        try:
            os.remove(viejo)
        except OSError:
            pass

    dias = sorted(
        (os.path.splitext(os.path.basename(p))[0]
         for p in glob.glob(os.path.join(config.HISTORIA_DIR, "20*.js"))),
        reverse=True,
    )
    return dias


def procesar(listings: list[dict]) -> dict:
    """
    Compara los listings actuales con la última foto, marca cada aviso
    (es_nuevo / precio_anterior / precio_delta), guarda la nueva foto y
    actualiza el índice. Devuelve un resumen temporal para el META del visor.
    """
    os.makedirs(SNAP_DIR, exist_ok=True)
    # (16-12-2026) Una foto por día: si hoy ya hubo una (p. ej. el reintento de
    # la tarde), se reemplaza y la comparación sigue siendo contra el día
    # anterior, así «nuevos» y los cambios de precio no se pierden.
    hoy = time.strftime("%Y-%m-%d")
    for p in glob.glob(os.path.join(SNAP_DIR, f"{hoy}_*.json")):
        os.remove(p)
    _indice = _cargar_indice()
    if any(e.get("fecha", "").startswith(hoy) for e in _indice):
        json.dump([e for e in _indice if not e.get("fecha", "").startswith(hoy)],
                  open(INDICE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    fecha_prev, prev = _ultima_foto()
    ahora = time.strftime("%Y-%m-%d_%H%M")

    nuevos, bajaron, subieron = 0, 0, 0
    for l in listings:
        antes = prev.get(l.get("id", ""))
        if prev and antes is None:
            l["es_nuevo"] = True
            nuevos += 1
        else:
            l["es_nuevo"] = False
        l["precio_anterior"] = None
        l["precio_delta"] = None
        # Comparación en MONEDA NATIVA: si el arriendo es en UF, comparamos UF con
        # UF (que baje la UF del día NO es una baja de precio). Solo comparamos si
        # ambas fotos están en la misma moneda.
        if antes:
            mA, pA = _precio_nativo(antes)
            mB, pB = _precio_nativo(l)
            if mA == mB and pA and pB and pA != pB:
                l["precio_anterior"] = pA
                l["precio_delta"] = round(pB - pA, 1)
                if l["precio_delta"] < 0:
                    bajaron += 1
                else:
                    subieron += 1

    ids_ahora = {l["id"] for l in listings if l.get("id")}
    # avisos que estaban en la foto anterior y ya no están: guardamos su ficha
    desaparecidos_lista = [prev[i] for i in prev if i not in ids_ahora]
    desaparecidos = len(desaparecidos_lista)

    # Guarda la nueva foto
    foto_path = os.path.join(SNAP_DIR, f"{ahora}.json")
    json.dump(_foto_compacta(listings), open(foto_path, "w", encoding="utf-8"),
              ensure_ascii=False)

    # Resumen para el índice (serie temporal)
    totales = [l["total_estimado_clp"] for l in listings if l.get("total_estimado_clp")]
    resumen = {
        "fecha": ahora,
        "total": len(listings),
        "match_perfecto": sum(1 for l in listings if l.get("match_perfecto")),
        "dentro_presupuesto": sum(1 for l in listings if l.get("dentro_presupuesto")),
        "tres_dorms": sum(1 for l in listings
                          if (l.get("dormitorios") or 0) >= config.DORMITORIOS_OBJETIVO),
        "en_barrio": sum(1 for l in listings if l.get("en_barrio_objetivo")),
        "precio_mediano": int(statistics.median(totales)) if totales else None,
        "nuevos": nuevos,
        "bajaron_precio": bajaron,
        "subieron_precio": subieron,
    }
    indice = _cargar_indice()
    indice.append(resumen)
    json.dump(indice, open(INDICE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    # Foto COMPLETA navegable para el visor (para el filtro "por fecha de extracción")
    fechas_disponibles = _guardar_historia_viewer(listings, ahora)

    print(f"📸 Snapshot {ahora}: {nuevos} nuevos, {bajaron} bajaron, "
          f"{subieron} subieron de precio, {desaparecidos} desaparecieron "
          f"(vs {fecha_prev or 'primera foto'})")

    return {
        "ultima_actualizacion": time.strftime("%Y-%m-%d %H:%M"),
        "fecha_actual": ahora,
        "fechas_disponibles": fechas_disponibles,
        "fecha_anterior": fecha_prev,
        "nuevos_desde_anterior": nuevos,
        "bajaron_precio": bajaron,
        "subieron_precio": subieron,
        "desaparecidos": desaparecidos,
        "desaparecidos_lista": desaparecidos_lista[:60],  # para listarlos en el visor
        "es_primera_foto": fecha_prev is None,
        "serie_temporal": indice,
    }
