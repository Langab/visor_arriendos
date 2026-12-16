"""
¿Siguen publicados los avisos de Portal Inmobiliario que hoy NO salieron?

Cuando PI bloquea parte de la búsqueda, consolidate.py conserva unos días los
avisos que no aparecieron («arrastrado»), porque casi siempre siguen
publicados. Pero algunos sí se arrendaron, y quedaban en el visor hasta que
vencía el plazo. Este paso abre la ficha de esos avisos (los más relevantes
primero) y anota en data/vigencia.json si la publicación está finalizada o
pausada; consolidate.py ya no los conserva.

Cómo se reconoce (16-12-2026): la ficha de un aviso que se fue muestra el
mensaje «Publicación finalizada» o «Publicación pausada» en el bloque visible
`ui-pdp-message`. OJO: esos mismos textos vienen en TODAS las fichas dentro de
un diccionario de traducciones en un <script>, y `availability` sigue diciendo
InStock; por eso solo cuenta el mensaje visible.

Primero con requests (rápido); si aparece el muro anti-bot, sigue con el
mismo Chromium de enrich_pi.py. Se detiene tras varios muros seguidos: lo que
no alcanzó a revisar se conserva como siempre y se revisa en la próxima corrida.

    python verificar_vigentes.py     # lo llaman run_all.py y mi_depto/run_all.py
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import date

import requests

import config

VIGENCIA = os.path.join(config.DATA_DIR, "vigencia.json")
# el visor principal también revisa: Mi Depto aprovecha lo que ya se sabe
VIGENCIA_RAIZ = os.path.expanduser(
    "~/Proyectos_automaticos/visor_arriendos/data/vigencia.json")
RAW_PI = os.path.join(config.RAW_DIR, "portalinmobiliario.json")

MAX_FICHAS = 30           # por corrida (solo match y plan B: lo que se ve)
UMBRAL_PARCIAL = 0.9      # igual que consolidate.RESCATE_UMBRAL
MUROS_SEGUIDOS_MAX = 5

_RE_MENSAJE = re.compile(
    r"ui-pdp-message[^>]*>(?:\s*<[^>]+>)*\s*Publicaci[oó]n (finalizada|pausada)", re.I)


def cargar_vigencia() -> dict:
    """{id: {"estado": "finalizada"|"activa", "fecha": "AAAA-MM-DD"}}; junta la
    de este proyecto con la del visor principal y se queda con lo más nuevo."""
    junto: dict = {}
    for p in (VIGENCIA, VIGENCIA_RAIZ):
        if not os.path.exists(p):
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        for k, v in d.items():
            if k not in junto or v.get("fecha", "") > junto[k].get("fecha", ""):
                junto[k] = v
    return junto


def estado_html(url_final: str, html: str) -> str | None:
    """'muro', 'finalizada', 'activa' o None (no se sabe)."""
    if "account-verification" in (url_final or "") or "revisión de seguridad" in html:
        return "muro"
    if _RE_MENSAJE.search(html):
        return "finalizada"
    if "ui-pdp-title" in html or '"offers"' in html:
        return "activa"
    return None


def _estado_texto(url_final: str, texto: str) -> str | None:
    """Lo mismo, con el texto visible de la página (Playwright inner_text: sin
    <script>, así que el diccionario de traducciones no molesta)."""
    if "account-verification" in (url_final or "") or "revisión de seguridad" in texto:
        return "muro"
    if re.search(r"Publicaci[oó]n (finalizada|pausada)", texto):
        return "finalizada"
    if len(texto) > 2000:
        return "activa"
    return None


def candidatos() -> list[dict]:
    """Avisos de PI del master anterior que hoy no vinieron en la búsqueda (los
    que consolidate conservaría), si la búsqueda vino incompleta."""
    if not (os.path.exists(config.MASTER_JSON) and os.path.exists(RAW_PI)):
        return []
    prev = [l for l in json.load(open(config.MASTER_JSON, encoding="utf-8"))
            if l.get("fuente") == "portalinmobiliario"]
    hoy_ids = {l.get("id") for l in json.load(open(RAW_PI, encoding="utf-8"))}
    if len(prev) < 50 or len(hoy_ids) >= len(prev) * UMBRAL_PARCIAL:
        return []
    faltan = [l for l in prev if l.get("id") not in hoy_ids
              and (l.get("match_perfecto") or l.get("plan_b"))]
    # primero lo que importa: match, plan B, luego por relevancia
    faltan.sort(key=lambda l: (not l.get("match_perfecto"), not l.get("plan_b"),
                               -(l.get("relevancia") or 0)))
    return faltan


def main():
    lista = candidatos()
    if not lista:
        print("Vigencia: la búsqueda de PI vino completa (o no hay base): nada que revisar.")
        return
    vig = cargar_vigencia()
    hoy = date.today().isoformat()
    propios = {}
    if os.path.exists(VIGENCIA):
        try:
            propios = json.load(open(VIGENCIA, encoding="utf-8"))
        except Exception:
            propios = {}
    pendientes = [l for l in lista
                  if vig.get(l["id"], {}).get("estado") != "finalizada"
                  and vig.get(l["id"], {}).get("fecha") != hoy][:MAX_FICHAS]
    print(f"Vigencia: {len(lista)} avisos de PI no salieron hoy; reviso {len(pendientes)} fichas.")

    def anotar(l, estado):
        propios[l["id"]] = {"estado": estado, "fecha": hoy}

    finalizadas = activas = 0
    resto = []
    s = requests.Session()
    s.headers.update({"User-Agent": config.USER_AGENT,
                      "Accept-Language": "es-CL,es;q=0.9"})
    for i, l in enumerate(pendientes):
        try:
            r = s.get(l["url"], timeout=config.REQUEST_TIMEOUT)
            est = estado_html(r.url, r.text)
        except Exception:
            est = None
        if est == "muro":
            resto = pendientes[i:]
            break
        if est:
            anotar(l, est)
            finalizadas += est == "finalizada"
            activas += est == "activa"
        time.sleep(3)

    if resto:
        print(f"  PI puso el muro: sigo con Chromium ({len(resto)} fichas).")
        try:
            from playwright.sync_api import sync_playwright
            muros = 0
            with sync_playwright() as p:
                b = p.chromium.launch(headless=True)
                pg = b.new_page(user_agent=config.USER_AGENT)
                for l in resto:
                    if muros >= MUROS_SEGUIDOS_MAX:
                        print("  ⚠ PI sigue bloqueando: el resto se revisa en la próxima corrida.")
                        break
                    try:
                        pg.goto(l["url"], wait_until="domcontentloaded", timeout=35000)
                        pg.wait_for_timeout(2500)
                        est = _estado_texto(pg.url, pg.inner_text("body"))
                    except Exception:
                        est = None
                    if est == "muro" or est is None:
                        muros += 1
                        continue
                    muros = 0
                    anotar(l, est)
                    finalizadas += est == "finalizada"
                    activas += est == "activa"
                    time.sleep(2)
                b.close()
        except Exception as e:
            print(f"  ⚠ Chromium no pudo revisar fichas: {e.__class__.__name__}")

    os.makedirs(config.DATA_DIR, exist_ok=True)
    json.dump(propios, open(VIGENCIA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Vigencia: {finalizadas} finalizadas o pausadas (salen de la lista), "
          f"{activas} siguen publicadas.")


if __name__ == "__main__":
    main()
