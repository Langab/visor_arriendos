#!/bin/bash
# ---------------------------------------------------------------------------
# Actualización diaria automática del visor de arriendos.
# Lo ejecuta launchd todos los días a las 10:00 (ver
# ~/Library/LaunchAgents/com.visorarriendos.daily.plist).
#
# Corre el pipeline completo (scrapers + consolidación + foto del día) y sube
# los cambios a GitHub para poder revisarlos sin correr nada a mano.
# ---------------------------------------------------------------------------
set -o pipefail

# La carpeta del proyecto es donde vive ESTE script (funciona igual en la
# copia de iCloud y en el clon de automatización ~/Proyectos_automaticos,
# que existe porque launchd no puede ejecutar nada dentro de iCloud por TCC).
PROY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROY" || exit 1

# rutas necesarias (anaconda para python, homebrew para git/gh, camoufox, etc.)
export PATH="/Users/langa/anaconda3/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

LOG="$PROY/data/cron.log"
echo "========== $(date '+%Y-%m-%d %H:%M:%S') ==========" >> "$LOG"

# 00) Esperar a tener internet. Si el Mac recién despierta, la red tarda en
#     volver: el 05-10-2026 y el 20-12-2026 la corrida partió sin red, todas
#     las fuentes dieron 0 y ese día no hubo datos. Hasta 10 minutos de espera.
for _ in $(seq 1 20); do
    curl -s -o /dev/null --max-time 10 https://www.portalinmobiliario.com && break
    echo "(sin internet todavía; reintento en 30 s)" >> "$LOG"
    sleep 30
done

# 0) Traer lo último pusheado (código y datos), para que el clon de
#    automatización corra siempre la versión vigente del pipeline.
git pull --ff-only origin master >> "$LOG" 2>&1 || \
    echo "(pull falló o hay divergencia: sigo con lo local)" >> "$LOG"

# 0b) Modo reintento (run_daily.sh --reintento, en la tarde): solo si en la
#     mañana PI vino incompleto. Vuelve a recorrer PI, suma lo nuevo a lo de la
#     mañana y reconsolida (la foto del día se reemplaza, no se duplica).
if [ "${1:-}" = "--reintento" ]; then
    echo "--- reintento de la tarde ---" >> "$LOG"
    # si la corrida anterior (mañana o reintento) sigue viva, no se pisa
    if pgrep -f "run_all.py|reintento_pi.py" >/dev/null; then
        echo "Otra corrida sigue en curso: no reintento ahora." >> "$LOG"
        exit 0
    fi
    python3 reintento_pi.py >> "$LOG" 2>&1
    codigo=$?
    if [ "$codigo" = "4" ]; then
        # la mañana no trajo nada (sin red): se corre el pipeline completo
        python3 run_all.py --enrich >> "$LOG" 2>&1
    elif [ "$codigo" = "0" ]; then
        python3 run_all.py --solo-consolidar --enrich >> "$LOG" 2>&1
    else
        echo "Fin (sin reintento): $(date '+%H:%M:%S')" >> "$LOG"
        exit 0
    fi
else
# 1) Pipeline: PI + Chilepropiedades + Yapo, consolida y saca la foto del día.
#    (--enrich agrega gastos comunes/antigüedad reales a los avisos nuevos; usa
#     cache, así solo enriquece lo nuevo. Quita --enrich si prefieres más rápido.)
python3 run_all.py --enrich >> "$LOG" 2>&1
fi

# 1b) Visor ÁREA GRIS — PAUSADO
# (16-12-2026) Área Gris ya encontró departamento: se dejó de actualizar.
#             Para volver a correrlo, quita el «#» de la línea de abajo.
#     Visor ÁREA GRIS (variante 1 persona / ≤$350k): mismo pipeline, otro config.
#python3 area_gris/run_all.py --enrich >> "$LOG" 2>&1

# 1b') MI DEPTO (≤ $700.000 con GC · ideal Lastarria).
#      --desde-raiz reutiliza lo que el visor principal acaba de scrapear.
python3 mi_depto/run_all.py --enrich --desde-raiz >> "$LOG" 2>&1

# 1c) Visor JUAN ROZAS: se actualiza A MANO cuando haga falta (no en el cron,
#     para que la corrida diaria sea más corta y no caliente la IP con ML):
#         cd juan_rozas && python3 run_all.py --enrich
#     y luego commit+push (o pedírselo a Claude).

# 2) Commit + push (solo si hubo cambios). Usa el token del llavero (osxkeychain).
git add -A >> "$LOG" 2>&1
if git diff --cached --quiet; then
    echo "Sin cambios que subir." >> "$LOG"
else
    git -c user.name="Benjamín Lang" -c user.email="Benjalang1997@gmail.com" \
        commit -m "Actualización automática $(date '+%Y-%m-%d')" >> "$LOG" 2>&1
    git push origin master >> "$LOG" 2>&1 && \
        echo "✔ Subido a GitHub." >> "$LOG" || \
        echo "⚠ Falló el push (revisa credenciales del llavero)." >> "$LOG"
fi
# 3c) Visor principal también en Cloudflare Pages: https://visorarriendos.pages.dev
bash publicar.sh >> "$LOG" 2>&1 || \
    echo "⚠ Falló la publicación del visor principal en Cloudflare." >> "$LOG"
# 3d) Mi Depto en Cloudflare Pages: https://midepto.pages.dev
bash mi_depto/publicar.sh >> "$LOG" 2>&1 || \
    echo "⚠ Falló la publicación de Mi Depto en Cloudflare." >> "$LOG"
echo "Fin: $(date '+%H:%M:%S')" >> "$LOG"
