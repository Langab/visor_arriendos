"""
Casas en arriendo cerca de la zona ideal (16-12-2026).

«…cerca de la Clínica Santa María, hay casas atrás que igual me
interesarían»: los scrapers del visor principal piden solo departamentos.
Este paso vuelve a recorrer Portal Inmobiliario, Chilepropiedades y (desde
17-12) Yapo, TocToc y GoPlaceIt pidiendo CASAS (mismo tope de precio), en los barrios de la zona y en Providencia y
Santiago. Se guardan aparte (data/raw/*_casas.json); consolidate las junta con
el resto y AJUSTAR_LISTING las evalúa igual (2D+, 1B+, ≤ $700.000, zona).
"""
from __future__ import annotations

import os
import re
import sys

import config

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scrapers"))

BARRIOS_CASAS = [
    ("bellavista-providencia-santiago-metropolitana", "providencia"),
    ("salvador-providencia-santiago-metropolitana", "providencia"),
    ("plaza-italia-providencia-santiago-metropolitana", "providencia"),
    ("barrio-lastarria-santiago-santiago-metropolitana", "santiago"),
    ("barrio-italia-providencia-santiago-metropolitana", "providencia"),
]
COMUNAS_CASAS = ["providencia", "santiago"]


def main():
    import base
    import chilepropiedades
    import portalinmobiliario

    orig = (config.BARRIOS_PI, config.COMUNAS, config.MAX_PAGINAS_POR_COMUNA,
            config.MAX_PAGINAS_POR_BARRIO)
    os.environ["PI_TIPO"] = os.environ["CP_TIPO"] = "casa"
    os.environ["PI_ORDEN"] = "normal"
    try:
        config.BARRIOS_PI, config.COMUNAS = BARRIOS_CASAS, COMUNAS_CASAS
        config.MAX_PAGINAS_POR_COMUNA, config.MAX_PAGINAS_POR_BARRIO = 3, 2
        print("\n=== Casas: Portal Inmobiliario ===")
        try:
            pi = portalinmobiliario.scrape()
            if pi:
                base.guardar("portalinmobiliario_casas", pi)
            else:
                print("  PI no devolvió casas (¿bloqueo?): se mantiene lo anterior.")
        except Exception as e:
            print(f"  ⚠ PI casas falló: {e.__class__.__name__}")
        print("\n=== Casas: Chilepropiedades ===")
        try:
            cp = chilepropiedades.scrape()
            # la búsqueda por comuna de Chilepropiedades cuela casas de otras
            # comunas («Canadá 9399, La Florida»): solo las que dicen la comuna
            cp = [c for c in cp if re.search(r"providencia|santiago",
                  f"{c.direccion or ''} {c.titulo or ''}", re.I)
                  and not re.search(r"la florida|maip[uú]|puente alto|la reina|las condes|"
                                    r"[ñn]u[ñn]oa|macul|pe[ñn]alol[eé]n|vitacura|san miguel",
                                    c.direccion or "", re.I)]
            if cp:
                base.guardar("chilepropiedades_casas", cp)
        except Exception as e:
            print(f"  ⚠ Chilepropiedades casas falló: {e.__class__.__name__}")
        # (17-12-2026) Yapo, TocToc y GoPlaceIt vuelven a funcionar con requests
        # y aceptan el tipo «casa» por la misma variable CP_TIPO.
        for nombre in ("yapo", "toctoc", "goplaceit"):
            print(f"\n=== Casas: {nombre} ===")
            try:
                mod = __import__(nombre)
                res = mod.scrape()
                if res:
                    base.guardar(f"{nombre}_casas", res)
            except Exception as e:
                print(f"  ⚠ {nombre} casas falló: {e.__class__.__name__}")
    finally:
        (config.BARRIOS_PI, config.COMUNAS, config.MAX_PAGINAS_POR_COMUNA,
         config.MAX_PAGINAS_POR_BARRIO) = orig
        for k in ("PI_TIPO", "CP_TIPO", "PI_ORDEN"):
            os.environ.pop(k, None)


if __name__ == "__main__":
    main()
