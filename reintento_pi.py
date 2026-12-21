"""
Reintento de Portal Inmobiliario en la tarde (run_daily.sh --reintento).

El bloqueo anti-bot de PI cambia mucho según la hora: el 10-12 falló a las
10:00 y funcionó a las 20:00. Si la corrida de la mañana trajo menos del 90%
de lo habitual (data/estado_pi.json, lo escribe consolidate.py), se vuelve a
recorrer PI y se SUMA lo nuevo a lo de la mañana: un aviso que salió en
cualquiera de las dos pasadas cuenta como visto hoy.

Salida: código 0 = se reintentó (hay que reconsolidar); 3 = no hacía falta;
4 = la mañana no trajo nada de ninguna fuente (hay que correr todo).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date

import config

RAW_PI = os.path.join(config.RAW_DIR, "portalinmobiliario.json")
ESTADO = os.path.join(config.DATA_DIR, "estado_pi.json")


def _cargar(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return []


def main() -> int:
    hoy = date.today().isoformat()
    try:
        estado = json.load(open(ESTADO))
    except Exception:
        estado = {}
    if estado.get("fecha") != hoy:
        print("Reintento: la corrida de la mañana no dejó estado de hoy; no reintento.")
        return 3
    if not estado.get("parcial"):
        print(f"Reintento: en la mañana PI trajo {estado.get('pi_hoy')} avisos "
              f"(antes {estado.get('pi_antes')}): completo, no hace falta.")
        return 3

    # (21-12-2026) Si en la mañana TODAS las fuentes vinieron vacías (sin red,
    # como el 20-12), no basta con re-leer PI: hay que correr todo de nuevo.
    otras = sum(len(_cargar(os.path.join(config.RAW_DIR, f)))
                for f in os.listdir(config.RAW_DIR)
                if f.endswith(".json") and f != "portalinmobiliario.json")
    if otras == 0:
        print("Reintento: en la mañana ninguna fuente trajo avisos. Corro todo de nuevo.")
        return 4

    manana = _cargar(RAW_PI)
    print(f"Reintento: en la mañana PI trajo {estado.get('pi_hoy')} de "
          f"~{estado.get('pi_antes')}. Vuelvo a recorrerlo.")
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scrapers"))
    os.environ.setdefault("PI_ORDEN", "inverso")   # empieza por lo que la mañana no alcanzó
    import portalinmobiliario
    try:
        portalinmobiliario.main()
    except Exception as e:
        print(f"⚠ el scraper de PI falló en el reintento: {e.__class__.__name__}")
    tarde = _cargar(RAW_PI)

    # unión por id; si un aviso salió en ambas pasadas, vale la de la tarde
    junto = {l.get("id"): l for l in manana if l.get("id")}
    nuevos = sum(1 for l in tarde if l.get("id") and l["id"] not in junto)
    junto.update({l["id"]: l for l in tarde if l.get("id")})
    json.dump(list(junto.values()), open(RAW_PI, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"Reintento: mañana {len(manana)} + tarde {len(tarde)} → "
          f"{len(junto)} avisos de PI ({nuevos} que la mañana no había visto).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
