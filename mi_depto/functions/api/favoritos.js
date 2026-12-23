// POST /api/favoritos — sincroniza los favoritos de una lista.
//   cabecera X-Codigo: código secreto de 16 caracteres (quien lo tiene, ve la lista)
//   cuerpo { crear?: true, cambios: [{ id, activo, t, ficha? }] }
// Por aviso gana el cambio más reciente. Responde la lista completa.
const CODIGO = /^[2-9A-HJ-NP-Z]{16}$/;
const MAX_LISTAS = 100, MAX_CAMBIOS = 40, MAX_ITEMS = 1000, MAX_FICHA = 6000, MAX_CUERPO = 1500000;

const json = (datos, status = 200) => new Response(JSON.stringify(datos), {
  status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
});
const sha = async (s) => [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)))]
  .map((b) => b.toString(16).padStart(2, "0")).join("");

export async function onRequestPost({ request, env }) {
  const codigo = request.headers.get("X-Codigo") || "";
  if (!CODIGO.test(codigo)) return json({ error: "codigo" }, 400);
  const texto = await request.text();
  if (texto.length > MAX_CUERPO) return json({ error: "tamano" }, 413);
  let cuerpo;
  try { cuerpo = JSON.parse(texto); } catch (e) { return json({ error: "json" }, 400); }
  const cambios = Array.isArray(cuerpo?.cambios) ? cuerpo.cambios : [];
  const ahora = Date.now();
  if (cambios.length > MAX_CAMBIOS || !cambios.every((c) => c && typeof c.id === "string" && c.id.length > 0
    && c.id.length < 80 && Number.isFinite(c.t))) return json({ error: "cambios" }, 400);

  const lista = await sha("midepto:" + codigo);
  const db = env.DB;
  if (cuerpo.crear === true) {
    await db.prepare("INSERT OR IGNORE INTO listas SELECT ?1, ?2 WHERE (SELECT COUNT(*) FROM listas) < ?3")
      .bind(lista, ahora, MAX_LISTAS).run();
  }
  if (!await db.prepare("SELECT 1 FROM listas WHERE lista = ?").bind(lista).first()) {
    return json({ error: cuerpo.crear === true ? "lleno" : "no-existe" }, cuerpo.crear === true ? 507 : 404);
  }

  const poner = db.prepare(`INSERT INTO favoritos (lista, id, activo, t, ficha)
    SELECT ?1, ?2, ?3, ?4, ?5
    WHERE (SELECT COUNT(*) FROM favoritos WHERE lista = ?1) < ${MAX_ITEMS}
       OR EXISTS (SELECT 1 FROM favoritos WHERE lista = ?1 AND id = ?2)
    ON CONFLICT (lista, id) DO UPDATE SET activo = excluded.activo, t = excluded.t,
      ficha = COALESCE(excluded.ficha, favoritos.ficha)
    WHERE excluded.t > favoritos.t`);
  const leer = db.prepare("SELECT id, activo, t, ficha FROM favoritos WHERE lista = ? ORDER BY t").bind(lista);
  const res = await db.batch([...cambios.map((c) => {
    const ficha = c.ficha && typeof c.ficha === "object" ? JSON.stringify(c.ficha) : null;
    // un reloj adelantado no puede dejar un cambio «del futuro» que gane siempre
    return poner.bind(lista, c.id, c.activo ? 1 : 0, Math.min(Math.trunc(c.t), ahora),
      ficha && ficha.length <= MAX_FICHA ? ficha : null);
  }), leer]);
  return json({ favoritos: res[res.length - 1].results.map((f) => ({
    id: f.id, activo: !!f.activo, t: f.t, ficha: f.activo && f.ficha ? JSON.parse(f.ficha) : null })) });
}
