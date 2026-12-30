"""
Guardar y leer los datos de la app: asignaturas, documentos, resúmenes,
cuestionarios e intentos de examen.

Funciona con dos bases de datos, y elige sola:
  - PostgreSQL en Supabase (en la nube), si existe el secreto DATABASE_URL.
    Es lo que se usa con la app publicada, para que los datos estén en
    internet y se puedan usar desde cualquier dispositivo.
  - SQLite (un archivo en tu ordenador), si no existe. Cómodo para probar.

Las consultas SQL son las mismas para las dos; solo cambian unos pocos
detalles (cómo se conecta, cómo se escriben los huecos para los datos...).

El resto de la app no sabe qué base de datos hay detrás: solo usa estas
funciones, que devuelven diccionarios o listas de diccionarios.
"""

import json
import os
import sqlite3
import threading
from datetime import datetime

import config


def _usa_postgres() -> bool:
    """¿Hay que usar Supabase? Sí, si está configurado el secreto DATABASE_URL."""
    return bool(os.environ.get("DATABASE_URL"))


# Estructura de la base de datos. "IF NOT EXISTS" hace que se pueda ejecutar
# cada vez que arranca la app sin borrar nada.
# "ON DELETE CASCADE" significa: si se borra un documento, se borran también
# sus resúmenes, cuestionarios e intentos.
# {ID} se sustituye por la forma de crear ids automáticos en cada base de datos.
ESQUEMA = """
CREATE TABLE IF NOT EXISTS asignaturas (
    id      {ID},
    nombre  TEXT NOT NULL UNIQUE,
    creada  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documentos (
    id             {ID},
    asignatura_id  BIGINT NOT NULL REFERENCES asignaturas(id) ON DELETE CASCADE,
    nombre         TEXT NOT NULL,
    tipo           TEXT NOT NULL DEFAULT 'apuntes',  -- 'apuntes' o 'examen'
    huella         TEXT NOT NULL,                    -- hash del contenido
    tiene_pdf      INTEGER NOT NULL DEFAULT 0,       -- 1 si venía de un PDF (tiene páginas)
    paginas        TEXT NOT NULL,                    -- texto de cada página, en JSON
    subido         TEXT NOT NULL,
    UNIQUE (asignatura_id, huella)                   -- no repetir el mismo archivo
);

CREATE TABLE IF NOT EXISTS resumenes (
    id            {ID},
    documento_id  BIGINT NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    texto         TEXT NOT NULL,
    modelo        TEXT,
    segundos      REAL,
    creado        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cuestionarios (
    id              {ID},
    documento_id    BIGINT NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    tipo            TEXT NOT NULL,
    preguntas       TEXT NOT NULL,  -- lista de preguntas, en JSON
    verificaciones  TEXT NOT NULL,  -- resultado de comprobar cada cita, en JSON
    modelo          TEXT,
    creado          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS intentos (
    id               {ID},
    cuestionario_id  BIGINT NOT NULL REFERENCES cuestionarios(id) ON DELETE CASCADE,
    respuestas       TEXT NOT NULL,  -- opción elegida en cada pregunta, en JSON
    aciertos         INTEGER NOT NULL,
    total            INTEGER NOT NULL,
    creado           TEXT NOT NULL
);

-- Los temas de cada documento de apuntes (su "índice"), detectados por la IA.
-- Sirven para clasificar las preguntas de los exámenes reales.
CREATE TABLE IF NOT EXISTS temas (
    id            {ID},
    documento_id  BIGINT NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    orden         INTEGER NOT NULL,
    titulo        TEXT NOT NULL,
    descripcion   TEXT NOT NULL DEFAULT ''
);

-- Las preguntas extraídas de cada examen real subido (un documento de tipo 'examen').
-- "ON DELETE SET NULL": si se borran los apuntes de un tema, la pregunta se
-- conserva, pero se queda sin tema.
CREATE TABLE IF NOT EXISTS preguntas_examen (
    id         {ID},
    examen_id  BIGINT NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    orden      INTEGER NOT NULL,
    numero     TEXT NOT NULL DEFAULT '',  -- como aparece en el examen: "3", "2.b"...
    tipo       TEXT NOT NULL,             -- 'test', 'verdadero_falso' o 'desarrollo'
    enunciado  TEXT NOT NULL,
    opciones   TEXT NOT NULL,             -- lista de opciones, en JSON (vacía si es de desarrollo)
    tema_id    BIGINT REFERENCES temas(id) ON DELETE SET NULL
);
"""

# Solo en Supabase: activar la "seguridad a nivel de fila" (RLS) en cada tabla.
# Supabase publica automáticamente las tablas en una API web; con RLS activado
# y sin reglas, esa API no deja leer nada. La app no usa esa API, sino una
# conexión directa a la base de datos con tu contraseña, que no se ve afectada.
SEGURIDAD_SUPABASE = "".join(
    f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY;\n"
    for tabla in [
        "asignaturas", "documentos", "resumenes", "cuestionarios", "intentos",
        "temas", "preguntas_examen",
    ]
)


# ---------------------------------------------------------------------------
# Conexión
# ---------------------------------------------------------------------------

# Con Supabase reutilizamos una sola conexión (abrir una nueva por internet en
# cada consulta sería lento). El "cerrojo" evita que dos usuarios la usen a la
# vez: Streamlit atiende a cada usuario en un hilo distinto.
_conexion_postgres = None
_cerrojo = threading.Lock()
_inicializada = False


def _conectar_postgres():
    """Devuelve la conexión a Supabase, abriéndola si hace falta."""
    global _conexion_postgres
    import psycopg  # solo se necesita si usamos Supabase
    from psycopg.rows import dict_row

    if _conexion_postgres is None or _conexion_postgres.closed:
        _conexion_postgres = psycopg.connect(
            os.environ["DATABASE_URL"],
            autocommit=True,  # cada consulta se guarda al momento
            row_factory=dict_row,  # que devuelva las filas como diccionarios
            prepare_threshold=None,  # recomendado al conectar a través del "pooler" de Supabase
        )
    return _conexion_postgres


def _conectar_sqlite() -> sqlite3.Connection:
    """Abre la base de datos local (la crea si no existe)."""
    config.CARPETA_DATOS.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(config.RUTA_BASE_DATOS)
    conexion.row_factory = sqlite3.Row  # para poder leer las columnas por su nombre
    conexion.execute("PRAGMA foreign_keys = ON")  # SQLite no activa el CASCADE por defecto
    return conexion


def _ejecutar(sql: str, parametros: tuple = ()) -> list[dict]:
    """
    Ejecuta una consulta SQL y devuelve las filas resultantes como diccionarios
    (una lista vacía si la consulta no devuelve nada).
    En el SQL, los datos se marcan con "?" y se pasan aparte en "parametros":
    así nunca se mezclan con el SQL, lo que evita errores y ataques (inyección SQL).
    """
    if _usa_postgres():
        import psycopg

        sql = sql.replace("?", "%s")  # PostgreSQL marca los huecos con %s
        with _cerrojo:
            for intento in range(2):
                try:
                    cursor = _conectar_postgres().execute(sql, parametros)
                    return cursor.fetchall() if cursor.description else []
                except psycopg.OperationalError:
                    # La conexión se ha cortado (por ejemplo, tras mucho rato sin usarse):
                    # la descartamos y lo intentamos una vez más con una nueva.
                    global _conexion_postgres
                    _conexion_postgres = None
                    if intento == 1:
                        raise

    # "with" guarda los cambios (commit) al terminar, o los deshace si hay un error
    with _conectar_sqlite() as conexion:
        return [dict(fila) for fila in conexion.execute(sql, parametros).fetchall()]


def _insertar(sql: str, parametros: tuple) -> int:
    """Ejecuta un INSERT y devuelve el id de la fila nueva (gracias a RETURNING id)."""
    return _ejecutar(sql + " RETURNING id", parametros)[0]["id"]


def _ahora() -> str:
    """Fecha y hora actuales en texto, por ejemplo '2026-12-16 18:40'."""
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def inicializar() -> None:
    """Crea las tablas si todavía no existen (solo la primera vez que se llama)."""
    global _inicializada
    if _inicializada:
        return
    if _usa_postgres():
        esquema = ESQUEMA.format(ID="BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
        with _cerrojo:
            # Sin parámetros, PostgreSQL acepta varias instrucciones de golpe
            _conectar_postgres().execute(esquema + SEGURIDAD_SUPABASE)
    else:
        with _conectar_sqlite() as conexion:
            conexion.executescript(ESQUEMA.format(ID="INTEGER PRIMARY KEY"))
    _inicializada = True


def descripcion() -> str:
    """Texto que dice dónde se están guardando los datos (para mostrarlo en la app)."""
    return "☁️ Datos en Supabase" if _usa_postgres() else "💻 Datos en este ordenador"


# ---------------------------------------------------------------------------
# Asignaturas
# ---------------------------------------------------------------------------

def listar_asignaturas() -> list[dict]:
    return _ejecutar("SELECT * FROM asignaturas ORDER BY nombre")


def crear_asignatura(nombre: str) -> int:
    """Crea una asignatura y devuelve su id. Si ya existe, devuelve la existente."""
    nombre = nombre.strip()
    existente = _ejecutar("SELECT id FROM asignaturas WHERE nombre = ?", (nombre,))
    if existente:
        return existente[0]["id"]
    return _insertar(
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
    viene_de_pdf: bool,
    tipo: str = "apuntes",
) -> tuple[int, bool]:
    """
    Guarda un documento con el texto de sus páginas. (El PDF original no hace
    falta: la app trabaja con el texto, y así ocupa mucho menos espacio.)
    Devuelve (id, es_nuevo). Si ese mismo archivo ya estaba en la asignatura,
    no lo duplica: devuelve el que ya había, con es_nuevo = False.
    """
    existente = _ejecutar(
        "SELECT id FROM documentos WHERE asignatura_id = ? AND huella = ?",
        (asignatura_id, huella),
    )
    if existente:
        return existente[0]["id"], False

    documento_id = _insertar(
        "INSERT INTO documentos "
        "(asignatura_id, nombre, tipo, huella, tiene_pdf, paginas, subido) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            asignatura_id,
            nombre,
            tipo,
            huella,
            int(viene_de_pdf),
            json.dumps(paginas, ensure_ascii=False),
            _ahora(),
        ),
    )
    return documento_id, True


def buscar_documento(asignatura_id: int, huella: str) -> int | None:
    """Id del documento de la asignatura con esa huella, o None si no se ha subido."""
    filas = _ejecutar(
        "SELECT id FROM documentos WHERE asignatura_id = ? AND huella = ?",
        (asignatura_id, huella),
    )
    return filas[0]["id"] if filas else None


def listar_documentos(asignatura_id: int, tipo: str | None = None) -> list[dict]:
    """Documentos de una asignatura (sin su texto, que puede ser largo)."""
    sql = "SELECT id, nombre, tipo, subido FROM documentos WHERE asignatura_id = ?"
    parametros: tuple = (asignatura_id,)
    if tipo:
        sql += " AND tipo = ?"
        parametros += (tipo,)
    return _ejecutar(sql + " ORDER BY subido DESC, id DESC", parametros)


def obtener_documento(documento_id: int) -> dict | None:
    """Un documento completo, con la lista de textos de sus páginas."""
    filas = _ejecutar("SELECT * FROM documentos WHERE id = ?", (documento_id,))
    if not filas:
        return None
    documento = filas[0]
    documento["paginas"] = json.loads(documento["paginas"])
    return documento


def borrar_documento(documento_id: int) -> None:
    """Borra un documento con todo lo que cuelga de él (resúmenes, exámenes, intentos)."""
    _ejecutar("DELETE FROM documentos WHERE id = ?", (documento_id,))


# ---------------------------------------------------------------------------
# Resúmenes
# ---------------------------------------------------------------------------

def guardar_resumen(documento_id: int, texto: str, modelo: str, segundos: float) -> int:
    return _insertar(
        "INSERT INTO resumenes (documento_id, texto, modelo, segundos, creado) "
        "VALUES (?, ?, ?, ?, ?)",
        (documento_id, texto, modelo, segundos, _ahora()),
    )


def ultimo_resumen(documento_id: int) -> dict | None:
    """El resumen más reciente de un documento, o None si no tiene ninguno."""
    filas = _ejecutar(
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
    return _insertar(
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
    filas = _ejecutar(
        """
        SELECT c.id, c.tipo, c.modelo, c.creado, c.preguntas,
               COUNT(i.id)     AS num_intentos,
               MAX(i.aciertos) AS mejor_nota
        FROM cuestionarios c
        LEFT JOIN intentos i ON i.cuestionario_id = c.id
        WHERE c.documento_id = ?
        GROUP BY c.id, c.tipo, c.modelo, c.creado, c.preguntas
        ORDER BY c.id DESC
        """,
        (documento_id,),
    )
    for fila in filas:
        # Contamos las preguntas aquí y no en SQL, porque cada base de datos
        # lo hace de una forma distinta
        fila["num_preguntas"] = len(json.loads(fila.pop("preguntas")))
    return filas


def obtener_cuestionario(cuestionario_id: int) -> dict | None:
    filas = _ejecutar("SELECT * FROM cuestionarios WHERE id = ?", (cuestionario_id,))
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
    return _insertar(
        "INSERT INTO intentos (cuestionario_id, respuestas, aciertos, total, creado) "
        "VALUES (?, ?, ?, ?, ?)",
        (cuestionario_id, json.dumps(respuestas), aciertos, total, _ahora()),
    )


def listar_intentos(cuestionario_id: int) -> list[dict]:
    filas = _ejecutar(
        "SELECT * FROM intentos WHERE cuestionario_id = ? ORDER BY id DESC",
        (cuestionario_id,),
    )
    for fila in filas:
        fila["respuestas"] = json.loads(fila["respuestas"])
    return filas


def ultimos_intentos(asignatura_id: int, cuantos: int = 5) -> list[dict]:
    """
    Los últimos exámenes hechos en una asignatura (de cualquier documento),
    del más reciente al más antiguo, con su nota y de qué apuntes eran.
    """
    return _ejecutar(
        """
        SELECT i.aciertos, i.total, i.creado, c.tipo, d.nombre AS documento
        FROM intentos i
        JOIN cuestionarios c ON c.id = i.cuestionario_id
        JOIN documentos d ON d.id = c.documento_id
        WHERE d.asignatura_id = ?
        ORDER BY i.id DESC
        LIMIT ?
        """,
        (asignatura_id, cuantos),
    )


# ---------------------------------------------------------------------------
# Temario (los temas de los apuntes)
# ---------------------------------------------------------------------------

def guardar_temas(documento_id: int, temas: list[dict]) -> None:
    """Guarda los temas de un documento de apuntes, sustituyendo los que tuviera."""
    _ejecutar("DELETE FROM temas WHERE documento_id = ?", (documento_id,))
    for orden, tema in enumerate(temas):
        _insertar(
            "INSERT INTO temas (documento_id, orden, titulo, descripcion) VALUES (?, ?, ?, ?)",
            (documento_id, orden, tema["titulo"], tema.get("descripcion", "")),
        )


def listar_temas(asignatura_id: int) -> list[dict]:
    """Todos los temas de los apuntes de una asignatura, con el nombre de su documento."""
    return _ejecutar(
        """
        SELECT t.id, t.titulo, t.descripcion, t.orden,
               d.id AS documento_id, d.nombre AS documento
        FROM temas t
        JOIN documentos d ON d.id = t.documento_id
        WHERE d.asignatura_id = ? AND d.tipo = 'apuntes'
        ORDER BY d.subido, d.id, t.orden
        """,
        (asignatura_id,),
    )


def apuntes_sin_temario(asignatura_id: int) -> list[dict]:
    """Documentos de apuntes de la asignatura a los que aún no se les ha sacado el temario."""
    return _ejecutar(
        """
        SELECT d.id, d.nombre
        FROM documentos d
        WHERE d.asignatura_id = ? AND d.tipo = 'apuntes'
          AND NOT EXISTS (SELECT 1 FROM temas t WHERE t.documento_id = d.id)
        ORDER BY d.id
        """,
        (asignatura_id,),
    )


# ---------------------------------------------------------------------------
# Preguntas de los exámenes reales
# ---------------------------------------------------------------------------

def guardar_preguntas_examen(examen_id: int, preguntas: list[dict]) -> None:
    """Guarda las preguntas extraídas de un examen, sustituyendo las que tuviera."""
    _ejecutar("DELETE FROM preguntas_examen WHERE examen_id = ?", (examen_id,))
    for orden, p in enumerate(preguntas):
        _insertar(
            "INSERT INTO preguntas_examen "
            "(examen_id, orden, numero, tipo, enunciado, opciones, tema_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                examen_id,
                orden,
                p.get("numero", ""),
                p["tipo"],
                p["enunciado"],
                json.dumps(p.get("opciones", []), ensure_ascii=False),
                p.get("tema_id"),
            ),
        )


def listar_preguntas_examen(examen_id: int) -> list[dict]:
    """Preguntas de un examen, con el título de su tema (o None si no tiene)."""
    filas = _ejecutar(
        """
        SELECT p.*, t.titulo AS tema
        FROM preguntas_examen p
        LEFT JOIN temas t ON t.id = p.tema_id
        WHERE p.examen_id = ?
        ORDER BY p.orden
        """,
        (examen_id,),
    )
    for fila in filas:
        fila["opciones"] = json.loads(fila["opciones"])
    return filas


def listar_preguntas_asignatura(asignatura_id: int) -> list[dict]:
    """Todas las preguntas de los exámenes reales de una asignatura (para reclasificarlas)."""
    filas = _ejecutar(
        """
        SELECT p.id, p.numero, p.enunciado, p.opciones, p.tema_id, e.nombre AS examen
        FROM preguntas_examen p
        JOIN documentos e ON e.id = p.examen_id
        WHERE e.asignatura_id = ?
        ORDER BY e.id, p.orden
        """,
        (asignatura_id,),
    )
    for fila in filas:
        fila["opciones"] = json.loads(fila["opciones"])
    return filas


def cambiar_temas_preguntas(temas_por_pregunta: dict[int, int | None]) -> None:
    """Cambia el tema de varias preguntas de examen: {id_pregunta: id_tema o None}."""
    for pregunta_id, tema_id in temas_por_pregunta.items():
        _ejecutar(
            "UPDATE preguntas_examen SET tema_id = ? WHERE id = ?", (tema_id, pregunta_id)
        )


def estadisticas_temas(asignatura_id: int) -> list[dict]:
    """
    Para cada tema de la asignatura: cuántas preguntas de exámenes reales hay
    sobre él y en cuántos exámenes distintos ha salido. Ordenado de más a
    menos preguntado. Este recuento lo hace la base de datos, no la IA, así
    que es exacto.
    """
    return _ejecutar(
        """
        SELECT t.id, t.titulo, d.nombre AS documento,
               COUNT(p.id)                 AS preguntas,
               COUNT(DISTINCT p.examen_id) AS examenes
        FROM temas t
        JOIN documentos d ON d.id = t.documento_id
        LEFT JOIN preguntas_examen p ON p.tema_id = t.id
        WHERE d.asignatura_id = ? AND d.tipo = 'apuntes'
        GROUP BY t.id, t.titulo, d.nombre, d.id, t.orden
        ORDER BY COUNT(p.id) DESC, d.id, t.orden
        """,
        (asignatura_id,),
    )


def resumen_examenes(asignatura_id: int) -> dict:
    """Totales de los exámenes reales de una asignatura: exámenes, preguntas, sin tema y por tipo."""
    filas = _ejecutar(
        """
        SELECT p.tipo, COUNT(*) AS cantidad,
               SUM(CASE WHEN p.tema_id IS NULL THEN 1 ELSE 0 END) AS sin_tema
        FROM preguntas_examen p
        JOIN documentos e ON e.id = p.examen_id
        WHERE e.asignatura_id = ?
        GROUP BY p.tipo
        """,
        (asignatura_id,),
    )
    return {
        "examenes": len(listar_documentos(asignatura_id, tipo="examen")),
        "preguntas": sum(f["cantidad"] for f in filas),
        "sin_tema": sum(f["sin_tema"] or 0 for f in filas),
        "por_tipo": {f["tipo"]: f["cantidad"] for f in filas},
    }
