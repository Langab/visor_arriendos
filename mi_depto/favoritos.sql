-- Favoritos de Mi Depto. «lista» es el SHA-256 del código secreto: el código
-- mismo nunca se guarda. activo=0 deja la marca de que se quitó (para que otro
-- equipo no lo reviva).
CREATE TABLE IF NOT EXISTS listas (lista TEXT PRIMARY KEY, creada INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS favoritos (
  lista TEXT NOT NULL, id TEXT NOT NULL, activo INTEGER NOT NULL,
  t INTEGER NOT NULL, ficha TEXT,
  PRIMARY KEY (lista, id)
);
