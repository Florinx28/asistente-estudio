"""
Todo lo que tiene que ver con hablar con la IA (Gemini).

Si algún día cambiamos de proveedor de IA, solo habría que tocar este archivo.
"""

import random
import time
import zlib
from datetime import datetime

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

import config
from prompts import (
    INSTRUCCIONES_CLASIFICAR,
    INSTRUCCIONES_EXAMEN,
    INSTRUCCIONES_PREGUNTAS,
    INSTRUCCIONES_RESUMEN,
    INSTRUCCIONES_TEMARIO,
    TIPOS_DE_PREGUNTA,
)


# ---------------------------------------------------------------------------
# Plantillas para las respuestas estructuradas
# ---------------------------------------------------------------------------

# Para las preguntas no queremos texto libre, sino datos con una estructura
# fija (enunciado, opciones, respuesta correcta...), para que la app pueda
# mostrarlas como un examen y corregirlas. Por eso le damos a Gemini estas
# "plantillas" (modelos de Pydantic) y le pedimos que responda rellenándolas.

class Pregunta(BaseModel):
    """Plantilla de una pregunta: así le pedimos a Gemini cada una."""

    tipo: str = Field(description='"verdadero_falso" o "test"')
    enunciado: str
    opciones: list[str]
    respuesta_correcta: int = Field(
        description="Posición de la opción correcta en la lista, empezando por 0"
    )
    explicacion: str
    seccion: str
    cita: str = Field(
        description="Fragmento copiado literalmente de los apuntes que demuestra la respuesta"
    )


class Cuestionario(BaseModel):
    """Plantilla de la respuesta completa: una lista de preguntas."""

    preguntas: list[Pregunta]


# ---------------------------------------------------------------------------
# Peticiones a Gemini
# ---------------------------------------------------------------------------

def configuracion(instrucciones: str, modelo: str, nivel: str | None = "por defecto", **extra) -> dict:
    """Prepara la configuración común de cada llamada a Gemini."""
    if nivel == "por defecto":
        nivel = config.NIVEL_RAZONAMIENTO
    ajustes = {"system_instruction": instrucciones, **extra}
    # El ajuste de razonamiento solo se lo pasamos al modelo principal, por si
    # el de respaldo no lo admite.
    if nivel and modelo == config.MODELO:
        ajustes["thinking_config"] = {"thinking_level": nivel}
    return ajustes


# Datos de la última llamada medida (tiempo y tokens), para enseñarlos en la app
ultima_medicion: dict | None = None


class RespuestaCortada(Exception):
    """La IA ha llegado al límite de texto sin terminar su respuesta."""


def medir(respuesta, inicio: float, modelo: str) -> dict:
    """
    Apunta cuánto ha tardado una llamada y cuántos tokens ha usado:
    los que ha leído, los que ha "pensado" y los que ha escrito.
    Sirve para saber dónde se va el tiempo.
    """
    global ultima_medicion
    uso = getattr(respuesta, "usage_metadata", None)
    candidatos = getattr(respuesta, "candidates", None) or []
    fin = getattr(candidatos[0], "finish_reason", None) if candidatos else None
    # Se prepara en una variable local y se devuelve esa: si se leen varios
    # exámenes a la vez, cada hilo recibe la suya aunque la global cambie.
    datos = {
        "segundos": time.monotonic() - inicio,
        "modelo": modelo,
        "lee": getattr(uso, "prompt_token_count", None) or 0,
        "piensa": getattr(uso, "thoughts_token_count", None) or 0,
        "escribe": getattr(uso, "candidates_token_count", None) or 0,
        "fin": getattr(fin, "name", fin) or "?",
    }
    ultima_medicion = datos
    print("[Gemini]", datos, flush=True)  # también sale en la terminal
    return datos


def describir_medicion(m: dict | None) -> str:
    """La medición en una línea legible."""
    if not m:
        return ""
    return (
        f"{m['segundos']:.0f} s con {m['modelo']} · lee {m['lee']:,} tokens · "
        f"piensa {m['piensa']:,} · escribe {m['escribe']:,} · fin: {m['fin']}"
    ).replace(",", ".")


def escribir_resumen(texto: str, modelo: str, al_recibir_texto) -> str:
    """
    Pide el resumen poco a poco (streaming): cada vez que llega un trozo,
    llama a al_recibir_texto(texto_hasta_ahora) para enseñarlo en pantalla.
    """
    cliente = genai.Client()  # Lee la clave de la variable de entorno GEMINI_API_KEY
    trozos = cliente.models.generate_content_stream(
        model=modelo,
        config=configuracion(INSTRUCCIONES_RESUMEN, modelo),
        contents=f"<apuntes>\n{texto}\n</apuntes>",
    )
    resumen = ""
    for trozo in trozos:
        if trozo.text:
            resumen += trozo.text
            al_recibir_texto(resumen)
    return resumen


def crear_preguntas(texto: str, cantidad: int, tipo: str, modelo: str) -> list[Pregunta]:
    """Pide a Gemini un cuestionario con la estructura de la plantilla Cuestionario."""
    cliente = genai.Client()
    peticion = (
        f"<apuntes>\n{texto}\n</apuntes>\n\n"
        f"Prepara {cantidad} preguntas: {TIPOS_DE_PREGUNTA[tipo]}."
    )
    respuesta = cliente.models.generate_content(
        model=modelo,
        config=configuracion(
            INSTRUCCIONES_PREGUNTAS,
            modelo,
            response_mime_type="application/json",  # que responda con datos, no con texto libre
            response_schema=Cuestionario,  # ...y con esta estructura exacta
        ),
        contents=peticion,
    )
    cuestionario = respuesta.parsed or Cuestionario.model_validate_json(respuesta.text)
    return preparar_preguntas(cuestionario.preguntas)


def preparar_preguntas(preguntas: list[Pregunta]) -> list[Pregunta]:
    """
    Revisa lo que devuelve la IA antes de usarlo:
      - Descarta preguntas mal formadas (por ejemplo, con la respuesta
        correcta apuntando a una opción que no existe).
      - Baraja las opciones de las preguntas tipo test, porque los modelos
        tienden a poner la correcta siempre en la misma posición.
    """
    buenas = []
    for p in preguntas:
        if len(p.opciones) < 2 or not 0 <= p.respuesta_correcta < len(p.opciones):
            continue
        es_verdadero_falso = [o.strip().lower() for o in p.opciones] == ["verdadero", "falso"]
        if not es_verdadero_falso:
            correcta = p.opciones[p.respuesta_correcta]
            opciones = p.opciones[:]
            random.shuffle(opciones)
            p = p.model_copy(
                update={"opciones": opciones, "respuesta_correcta": opciones.index(correcta)}
            )
        buenas.append(p)
    return buenas


# ---------------------------------------------------------------------------
# Exámenes reales: temario y extracción de preguntas
# ---------------------------------------------------------------------------

class Tema(BaseModel):
    titulo: str
    descripcion: str


class Temario(BaseModel):
    temas: list[Tema]


def cliente_con_plazo(segundos_max: float | None) -> genai.Client:
    """
    Un cliente de Gemini que corta la llamada si dura más de "segundos_max"
    (se le pasa también a Google). Sin plazo, espera lo que haga falta.
    """
    if not segundos_max:
        return genai.Client()
    return genai.Client(http_options=types.HttpOptions(timeout=int(segundos_max * 1000)))


def detectar_temario(texto: str, modelo: str, segundos_max: float | None = None) -> list[Tema]:
    """Pide a Gemini la lista de temas de unos apuntes (su "índice")."""
    cliente = cliente_con_plazo(segundos_max)
    inicio = time.monotonic()
    respuesta = cliente.models.generate_content(
        model=modelo,
        config=configuracion(
            INSTRUCCIONES_TEMARIO,
            modelo,
            response_mime_type="application/json",
            response_schema=Temario,
        ),
        contents=f"<apuntes>\n{texto}\n</apuntes>",
    )
    medir(respuesta, inicio, modelo)
    temario = respuesta.parsed or Temario.model_validate_json(respuesta.text)
    return [t for t in temario.temas if t.titulo.strip()]


class PreguntaExtraida(BaseModel):
    """Plantilla de una pregunta sacada de un examen real."""

    numero: str
    tipo: str = Field(description='"test", "verdadero_falso" o "desarrollo"')
    enunciado: str
    opciones: list[str]
    tema_id: int = Field(description="id del tema del temario, o -1 si no encaja en ninguno")


class ExamenExtraido(BaseModel):
    preguntas: list[PreguntaExtraida]


def parece_atascada(texto: str) -> bool:
    """
    ¿Se ha quedado la IA repitiendo lo mismo? Se comprime el final del texto:
    lo que se repite se comprime muchísimo (ver LIMITE_COMPRESION_ATASCO).
    """
    final = texto[-config.VENTANA_ATASCO :].encode()
    if len(final) < config.VENTANA_ATASCO:
        return False
    return len(zlib.compress(final)) / len(final) < config.LIMITE_COMPRESION_ATASCO


def guardar_respuesta_atascada(texto: str, modelo: str, motivo: str) -> None:
    """Guarda la respuesta cortada en datos/depuracion para poder ver qué ha pasado."""
    try:
        carpeta = config.CARPETA_DATOS / "depuracion"
        carpeta.mkdir(parents=True, exist_ok=True)
        momento = datetime.now().strftime("%Y%m%d_%H%M%S_%f")  # con microsegundos: no se pisan
        nombre = f"examen_atascado_{momento}_{modelo}.txt"
        (carpeta / nombre).write_text(f"Modelo: {modelo}\nMotivo: {motivo}\n\n{texto}", encoding="utf-8")
    except OSError:
        pass  # si no se puede guardar (por ejemplo, en la nube), no pasa nada


def extraer_examen(
    archivos: list[tuple[bytes, str]],
    temas: list[dict],
    modelo: str,
    medicion: dict | None = None,
    segundos_max: float | None = None,
) -> list[dict]:
    """
    Manda el examen a Gemini (un PDF o varias fotos) y le pide sus preguntas,
    clasificadas según los temas de la asignatura.

    "archivos" es una lista de (contenido, tipo_mime), por ejemplo
    (bytes_del_pdf, "application/pdf") o (bytes_de_la_foto, "image/jpeg").
    Gemini puede "ver" PDFs e imágenes, así que funciona también con escaneos
    y fotos de exámenes, que no tienen texto que se pueda extraer.

    La respuesta se pide en streaming (a trozos) para poder vigilarla mientras
    llega: si la IA se atasca repitiendo texto, se corta enseguida en lugar de
    esperar minutos a que llegue al límite.

    "segundos_max" es lo máximo que puede durar la llamada: se le pasa también
    a Google, que la corta si se pasa (por ejemplo, si está saturado).
    """
    temario = describir_temario(temas)

    partes = [types.Part.from_bytes(data=contenido, mime_type=mime) for contenido, mime in archivos]
    partes.append(f"<temario>\n{temario}\n</temario>\n\nExtrae todas las preguntas de este examen.")

    if segundos_max is None:
        segundos_max = config.MAX_SEGUNDOS_EXAMEN
    cliente = cliente_con_plazo(segundos_max)
    inicio = time.monotonic()
    trozos = cliente.models.generate_content_stream(
        model=modelo,
        config=configuracion(
            INSTRUCCIONES_EXAMEN,
            modelo,
            nivel=config.NIVEL_RAZONAMIENTO_EXAMENES,
            max_output_tokens=config.MAX_TOKENS_EXAMEN,
            response_mime_type="application/json",
            response_schema=ExamenExtraido,
        ),
        contents=partes,
    )
    texto = ""
    ultimo = None
    revisado_hasta = 0
    motivo = None
    for trozo in trozos:
        ultimo = trozo
        texto += trozo.text or ""
        # El reloj se mira con cada trozo (es gratis); el atasco, cada 500
        # caracteres nuevos (comprimir con cada trozo sería un gasto inútil).
        if time.monotonic() - inicio > segundos_max:
            motivo = f"ha tardado más de {segundos_max:.0f} segundos"
        elif len(texto) - revisado_hasta >= 500:
            revisado_hasta = len(texto)
            if parece_atascada(texto):
                motivo = "se ha atascado repitiendo texto"
        if motivo:
            getattr(trozos, "close", lambda: None)()  # dejamos de recibir
            break

    datos = medir(ultimo, inicio, modelo)
    if motivo:
        datos["fin"] = "CORTADA"
    if medicion is not None:
        medicion.update(datos)  # copia propia para quien la pida
    if not motivo and datos["fin"] == "MAX_TOKENS":
        motivo = "ha escrito más de lo esperado"
    if motivo:
        guardar_respuesta_atascada(texto, modelo, motivo)
        raise RespuestaCortada(
            f"La IA {motivo} y la he cortado "
            f"(tras {datos['segundos']:.0f} s y {len(texto):,} caracteres).".replace(",", ".")
        )
    examen = ExamenExtraido.model_validate_json(texto)
    return limpiar_preguntas_examen(examen.preguntas, {t["id"] for t in temas})


def extraer_examen_medido(archivos, temas, modelo, segundos_max=None) -> tuple[list[dict], dict]:
    """
    Como extraer_examen, pero devuelve también la medición de esa llamada.
    Sirve cuando se leen varios exámenes a la vez: cada uno en su hilo, sin
    pisarse con "ultima_medicion".
    """
    medicion = {}
    preguntas = extraer_examen(archivos, temas, modelo, medicion, segundos_max)
    return preguntas, medicion


def limpiar_preguntas_examen(preguntas: list[PreguntaExtraida], ids_validos: set[int]) -> list[dict]:
    """
    Revisa las preguntas extraídas antes de guardarlas, como hacemos con las
    generadas: normaliza el tipo, arregla las opciones según el tipo y quita
    los temas inventados (ids que no existen).
    """
    limpias = []
    for p in preguntas:
        enunciado = p.enunciado.strip()
        if not enunciado:
            continue
        tipo = p.tipo.strip().lower().replace("/", "_").replace(" ", "_")
        opciones = [o.strip() for o in p.opciones if o.strip()]
        if "verdadero" in tipo or tipo in ("vf", "v_f"):
            tipo, opciones = "verdadero_falso", ["Verdadero", "Falso"]
        elif tipo == "test" and len(opciones) >= 2:
            pass
        else:
            tipo, opciones = "desarrollo", []
        limpias.append({
            "numero": p.numero.strip(),
            "tipo": tipo,
            "enunciado": enunciado,
            "opciones": opciones,
            "tema_id": p.tema_id if p.tema_id in ids_validos else None,
        })
    return limpias


def describir_temario(temas: list[dict]) -> str:
    """El temario como texto para la IA: un tema por línea, con su id delante."""
    if not temas:
        return "(No hay temario: pon -1 en todos los tema_id.)"
    return "\n".join(
        f"[{t['id']}] {t['titulo']} (de «{t['documento']}»): {t['descripcion']}" for t in temas
    )


class Clasificacion(BaseModel):
    id: int = Field(description="id de la pregunta")
    tema_id: int = Field(description="id del tema del temario, o -1 si no encaja en ninguno")


class Clasificaciones(BaseModel):
    clasificaciones: list[Clasificacion]


def clasificar_preguntas(
    preguntas: list[dict], temas: list[dict], modelo: str, segundos_max: float | None = None
) -> dict[int, int | None]:
    """
    Pide a Gemini el tema de cada pregunta ya guardada (solo su texto, sin
    volver a leer el examen). Devuelve {id_pregunta: id_tema o None}.
    Las preguntas que la IA no devuelva, o con temas inventados, quedan en None.
    """
    lista = "\n\n".join(
        f"[{p['id']}] {p['enunciado']}"
        + (f"\nOpciones: {' | '.join(p['opciones'])}" if p["opciones"] else "")
        for p in preguntas
    )
    cliente = cliente_con_plazo(segundos_max)
    inicio = time.monotonic()
    respuesta = cliente.models.generate_content(
        model=modelo,
        config=configuracion(
            INSTRUCCIONES_CLASIFICAR,
            modelo,
            response_mime_type="application/json",
            response_schema=Clasificaciones,
        ),
        contents=(
            f"<temario>\n{describir_temario(temas)}\n</temario>\n\n"
            f"<preguntas>\n{lista}\n</preguntas>"
        ),
    )
    medir(respuesta, inicio, modelo)
    resultado = respuesta.parsed or Clasificaciones.model_validate_json(respuesta.text)
    ids_temas = {t["id"] for t in temas}
    asignados = {c.id: c.tema_id for c in resultado.clasificaciones}
    return {
        p["id"]: asignados.get(p["id"]) if asignados.get(p["id"]) in ids_temas else None
        for p in preguntas
    }


# ---------------------------------------------------------------------------
# Reintentos cuando Google está saturado
# ---------------------------------------------------------------------------

def modelos_empezando_por(principal: str) -> list[str]:
    """El modelo elegido para una tarea y, de respaldo, el otro."""
    respaldo = config.MODELO_RESPALDO if principal == config.MODELO else config.MODELO
    return [principal, respaldo]


def modelos_para_examenes() -> list[str]:
    """El modelo que lee los exámenes y, de respaldo, otro distinto."""
    return modelos_empezando_por(config.MODELO_EXAMENES)


class TiempoAgotado(Exception):
    """Se ha acabado el plazo para una tarea, contando todos los reintentos."""

    def __str__(self):
        return (
            "Google no ha terminado de responder a tiempo (sus servidores parecen "
            "saturados). Prueba más tarde."
        )


class ServidoresSaturados(Exception):
    """Error propio: ni el modelo principal ni el de respaldo han respondido."""


def es_error_temporal(error: Exception) -> bool:
    """¿Es un error de saturación que merece la pena reintentar?"""
    return getattr(error, "code", None) in config.CODIGOS_TEMPORALES


def con_reintentos(llamada, al_avisar, modelos: list[str] | None = None, fecha_limite: float | None = None):
    """
    Ejecuta llamada(modelo) y, si Google está saturado:
      1. Reintenta con el mismo modelo, esperando cada vez el doble (2, 4, 8 s).
      2. Si sigue fallando, prueba con el modelo de respaldo.
    Llama a al_avisar(mensaje) para contar qué está pasando.
    Devuelve (resultado, modelo_usado).

    Sirve para cualquier tipo de petición (resumen, preguntas...): "llamada"
    es la función que hace la petición concreta. "modelos" es el orden en que
    se prueban (por defecto, el principal y después el de respaldo).

    "fecha_limite" (un momento de time.monotonic()) es el plazo para todo,
    reintentos incluidos: si se acaba, se para con TiempoAgotado.
    """
    if modelos is None:
        modelos = [config.MODELO, config.MODELO_RESPALDO]
    def queda():
        return None if fecha_limite is None else fecha_limite - time.monotonic()

    for numero, modelo in enumerate(modelos):
        cortada = False
        for intento in range(config.REINTENTOS + 1):
            if queda() is not None and queda() < 5:
                raise TiempoAgotado()
            inicio = time.monotonic()
            try:
                return llamada(modelo), modelo
            except RespuestaCortada as error:
                # Repetir con el mismo modelo suele volver a atascarse: probamos el siguiente
                if numero + 1 == len(modelos):
                    raise
                al_avisar(f"{error} Pruebo con otro modelo ({modelos[numero + 1]})…")
                cortada = True
                break
            except Exception as error:
                if queda() is not None and queda() < 5:
                    raise TiempoAgotado() from error  # se ha acabado el plazo esperando a Google
                if not es_error_temporal(error):
                    raise  # un error "de verdad" (clave mala, etc.): no reintentamos
                tardado = time.monotonic() - inicio
                print(f"[Gemini] {modelo}: error {error.code} tras {tardado:.0f} s", flush=True)
                if intento < config.REINTENTOS:
                    espera = 2 ** (intento + 1)  # 2, 4, 8...
                    if queda() is not None:
                        espera = min(espera, max(queda() - 5, 0))
                    al_avisar(
                        f"Los servidores de Google están saturados (error {error.code} "
                        f"tras {tardado:.0f} s). Reintento {intento + 1} de {config.REINTENTOS} "
                        f"en {espera:.0f} segundos…"
                    )
                    time.sleep(espera)
        if not cortada and numero + 1 < len(modelos):
            al_avisar(
                f"El modelo principal sigue saturado. "
                f"Pruebo con un modelo más ligero ({modelos[numero + 1]})…"
            )
    raise ServidoresSaturados()
