"""
Guardar y leer los datos de la app: asignaturas, documentos, resúmenes,
cuestionarios e intentos de examen.

Ahora usa SQLite (una base de datos en un solo archivo, que viene con Python)
y guarda los PDFs en una carpeta. Cuando publiquemos la app en internet,
cambiaremos este archivo para que guarde en Supabase. El resto de la app no
tendrá que cambiar, porque solo usa estas funciones.

Todas las funciones devuelven diccionarios o listas de diccionarios, que es
una forma sencilla de pasar datos sin depender de cómo se guardan.
"""

import json
import sqlite3
from datetime import datetime

import config

# Estructura de la base de datos. "IF NOT EXISTS" hace que se pueda ejecutar
# cada vez que arranca la app sin borrar nada.
# "ON DELETE CASCADE" significa: si se borra un documento, se borran también
# sus resúmenes, cuestionarios e intentos.
ESQUEMA = """
CREATE TABLE IF NOT EXISTS asignaturas (
    id      INTEGER PRIMARY KEY,
    nombre  TEXT NOT NULL UNIQUE,
    creada  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documentos (
    id             INTEGER PRIMARY KEY,
    asignatura_id  INTEGER NOT NULL REFERENCES asignaturas(id) ON DELETE CASCADE,
    nombre         TEXT NOT NULL,
    tipo           TEXT NOT NULL DEFAULT 'apuntes',  -- 'apuntes' o 'examen'
    huella         TEXT NOT NULL,                    -- hash del contenido
    tiene_pdf      INTEGER NOT NULL DEFAULT 0,       -- 1 si se guardó el PDF original
    paginas        TEXT NOT NULL,                    -- texto de cada página, en JSON
    subido         TEXT NOT NULL,
    UNIQUE (asignatura_id, huella)                   -- no repetir el mismo archivo
);

CREATE TABLE IF NOT EXISTS resumenes (
    id            INTEGER PRIMARY KEY,
    documento_id  INTEGER NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    texto         TEXT NOT NULL,
    modelo        TEXT,
    segundos      REAL,
    creado        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cuestionarios (
    id              INTEGER PRIMARY KEY,
    documento_id    INTEGER NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    tipo            TEXT NOT NULL,
    preguntas       TEXT NOT NULL,  -- lista de preguntas, en JSON
    verificaciones  TEXT NOT NULL,  -- resultado de comprobar cada cita, en JSON
    modelo          TEXT,
    creado          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS intentos (
    id               INTEGER PRIMARY KEY,
    cuestionario_id  INTEGER NOT NULL REFERENCES cuestionarios(id) ON DELETE CASCADE,
    respuestas       TEXT NOT NULL,  -- opción elegida en cada pregunta, en JSON
    aciertos         INTEGER NOT NULL,
    total            INTEGER NOT NULL,
    creado           TEXT NOT NULL
);
"""


# ---------------------------------------------------------------------------
# Conexión
# ---------------------------------------------------------------------------

def _conectar() -> sqlite3.Connection:
    """Abre la base de datos (la crea si no existe)."""
    config.CARPETA_DATOS.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(config.RUTA_BASE_DATOS)
    conexion.row_factory = sqlite3.Row  # para poder leer las columnas por su nombre
    conexion.execute("PRAGMA foreign_keys = ON")  # SQLite no activa el CASCADE por defecto
    return conexion


def _ahora() -> str:
    """Fecha y hora actuales en texto, por ejemplo '2026-12-16 18:40'."""
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _consultar(sql: str, parametros: tuple = ()) -> list[dict]:
    """Ejecuta una consulta de lectura y devuelve las filas como diccionarios."""
    with _conectar() as conexion:
        return [dict(fila) for fila in conexion.execute(sql, parametros)]


def _modificar(sql: str, parametros: tuple = ()) -> int:
    """Ejecuta una inserción, cambio o borrado. Devuelve el id de la fila insertada."""
    # "with" guarda los cambios (commit) al terminar, o los deshace si hay un error
    with _conectar() as conexion:
        return conexion.execute(sql, parametros).lastrowid


def inicializar() -> None:
    """Crea las tablas y la carpeta de archivos si todavía no existen."""
    config.CARPETA_ARCHIVOS.mkdir(parents=True, exist_ok=True)
    with _conectar() as conexion:
        conexion.executescript(ESQUEMA)


# ---------------------------------------------------------------------------
# Asignaturas
# ---------------------------------------------------------------------------

def listar_asignaturas() -> list[dict]:
    return _consultar("SELECT * FROM asignaturas ORDER BY nombre")


def crear_asignatura(nombre: str) -> int:
    """Crea una asignatura y devuelve su id. Si ya existe, devuelve la existente."""
    nombre = nombre.strip()
    existente = _consultar("SELECT id FROM asignaturas WHERE nombre = ?", (nombre,))
    if existente:
        return existente[0]["id"]
    return _modificar(
        "INSERT INTO asignaturas (nombre, creada) VALUES (?, ?)", (nombre, _ahora())
    )


# ---------------------------------------------------------------------------
# Documentos
# ---------------------------------------------------------------------------

def guardar_documento(
    asignatura_id: int,
    nombre: str,
    paginas: list[str],
    huella: str,
    contenido_pdf: bytes | None = None,
    tipo: str = "apuntes",
) -> tuple[int, bool]:
    """
    Guarda un documento con el texto de sus páginas (y el PDF, si lo hay).
    Devuelve (id, es_nuevo). Si ese mismo archivo ya estaba en la asignatura,
    no lo duplica: devuelve el que ya había, con es_nuevo = False.
    """
    existente = _consultar(
        "SELECT id FROM documentos WHERE asignatura_id = ? AND huella = ?",
        (asignatura_id, huella),
    )
    if existente:
        return existente[0]["id"], False

    if contenido_pdf is not None:
        (config.CARPETA_ARCHIVOS / f"{huella}.pdf").write_bytes(contenido_pdf)

    documento_id = _modificar(
        "INSERT INTO documentos "
        "(asignatura_id, nombre, tipo, huella, tiene_pdf, paginas, subido) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            asignatura_id,
            nombre,
            tipo,
            huella,
            int(contenido_pdf is not None),
            json.dumps(paginas, ensure_ascii=False),
            _ahora(),
        ),
    )
    return documento_id, True


def listar_documentos(asignatura_id: int, tipo: str | None = None) -> list[dict]:
    """Documentos de una asignatura (sin su texto, que puede ser largo)."""
    sql = "SELECT id, nombre, tipo, subido FROM documentos WHERE asignatura_id = ?"
    parametros: tuple = (asignatura_id,)
    if tipo:
        sql += " AND tipo = ?"
        parametros += (tipo,)
    return _consultar(sql + " ORDER BY subido DESC, id DESC", parametros)


def obtener_documento(documento_id: int) -> dict | None:
    """Un documento completo, con la lista de textos de sus páginas."""
    filas = _consultar("SELECT * FROM documentos WHERE id = ?", (documento_id,))
    if not filas:
        return None
    documento = filas[0]
    documento["paginas"] = json.loads(documento["paginas"])
    return documento


def borrar_documento(documento_id: int) -> None:
    """Borra un documento, con todo lo que cuelga de él, y su PDF si nadie más lo usa."""
    documento = obtener_documento(documento_id)
    if documento is None:
        return
    _modificar("DELETE FROM documentos WHERE id = ?", (documento_id,))
    # El mismo PDF puede estar en dos asignaturas: solo se borra si ya no se usa
    sigue_usandose = _consultar(
        "SELECT 1 FROM documentos WHERE huella = ?", (documento["huella"],)
    )
    if not sigue_usandose:
        (config.CARPETA_ARCHIVOS / f"{documento['huella']}.pdf").unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Resúmenes
# ---------------------------------------------------------------------------

def guardar_resumen(documento_id: int, texto: str, modelo: str, segundos: float) -> int:
    return _modificar(
        "INSERT INTO resumenes (documento_id, texto, modelo, segundos, creado) "
        "VALUES (?, ?, ?, ?, ?)",
        (documento_id, texto, modelo, segundos, _ahora()),
    )


def ultimo_resumen(documento_id: int) -> dict | None:
    """El resumen más reciente de un documento, o None si no tiene ninguno."""
    filas = _consultar(
        "SELECT * FROM resumenes WHERE documento_id = ? ORDER BY id DESC LIMIT 1",
        (documento_id,),
    )
    return filas[0] if filas else None


# ---------------------------------------------------------------------------
# Cuestionarios
# ---------------------------------------------------------------------------

def guardar_cuestionario(
    documento_id: int,
    tipo: str,
    preguntas: list[dict],
    verificaciones: list,
    modelo: str,
) -> int:
    return _modificar(
        "INSERT INTO cuestionarios "
        "(documento_id, tipo, preguntas, verificaciones, modelo, creado) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            documento_id,
            tipo,
            json.dumps(preguntas, ensure_ascii=False),
            json.dumps(verificaciones),
            modelo,
            _ahora(),
        ),
    )


def listar_cuestionarios(documento_id: int) -> list[dict]:
    """
    Cuestionarios de un documento, del más nuevo al más antiguo, con cuántas
    preguntas tienen, cuántas veces se han hecho y la mejor nota.
    """
    filas = _consultar(
        """
        SELECT c.id, c.tipo, c.modelo, c.creado,
               json_array_length(c.preguntas) AS num_preguntas,
               COUNT(i.id)                    AS num_intentos,
               MAX(i.aciertos)                AS mejor_nota
        FROM cuestionarios c
        LEFT JOIN intentos i ON i.cuestionario_id = c.id
        WHERE c.documento_id = ?
        GROUP BY c.id
        ORDER BY c.id DESC
        """,
        (documento_id,),
    )
    return filas


def obtener_cuestionario(cuestionario_id: int) -> dict | None:
    filas = _consultar("SELECT * FROM cuestionarios WHERE id = ?", (cuestionario_id,))
    if not filas:
        return None
    cuestionario = filas[0]
    cuestionario["preguntas"] = json.loads(cuestionario["preguntas"])
    # JSON convierte las tuplas en listas: las devolvemos a (encontrada, página)
    cuestionario["verificaciones"] = [tuple(v) for v in json.loads(cuestionario["verificaciones"])]
    return cuestionario


# ---------------------------------------------------------------------------
# Intentos
# ---------------------------------------------------------------------------

def guardar_intento(
    cuestionario_id: int, respuestas: list[int | None], aciertos: int, total: int
) -> int:
    return _modificar(
        "INSERT INTO intentos (cuestionario_id, respuestas, aciertos, total, creado) "
        "VALUES (?, ?, ?, ?, ?)",
        (cuestionario_id, json.dumps(respuestas), aciertos, total, _ahora()),
    )


def listar_intentos(cuestionario_id: int) -> list[dict]:
    filas = _consultar(
        "SELECT * FROM intentos WHERE cuestionario_id = ? ORDER BY id DESC",
        (cuestionario_id,),
    )
    for fila in filas:
        fila["respuestas"] = json.loads(fila["respuestas"])
    return filas
