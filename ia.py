"""
Todo lo que tiene que ver con hablar con la IA (Gemini).

Si algún día cambiamos de proveedor de IA, solo habría que tocar este archivo.
"""

import random
import time

from google import genai
from pydantic import BaseModel, Field

import config
from prompts import INSTRUCCIONES_PREGUNTAS, INSTRUCCIONES_RESUMEN, TIPOS_DE_PREGUNTA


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

def configuracion(instrucciones: str, modelo: str, **extra) -> dict:
    """Prepara la configuración común de cada llamada a Gemini."""
    ajustes = {"system_instruction": instrucciones, **extra}
    # El ajuste de razonamiento solo se lo pasamos al modelo principal, por si
    # el de respaldo no lo admite.
    if config.NIVEL_RAZONAMIENTO and modelo == config.MODELO:
        ajustes["thinking_config"] = {"thinking_level": config.NIVEL_RAZONAMIENTO}
    return ajustes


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
# Reintentos cuando Google está saturado
# ---------------------------------------------------------------------------

class ServidoresSaturados(Exception):
    """Error propio: ni el modelo principal ni el de respaldo han respondido."""


def es_error_temporal(error: Exception) -> bool:
    """¿Es un error de saturación que merece la pena reintentar?"""
    return getattr(error, "code", None) in config.CODIGOS_TEMPORALES


def con_reintentos(llamada, al_avisar):
    """
    Ejecuta llamada(modelo) y, si Google está saturado:
      1. Reintenta con el mismo modelo, esperando cada vez el doble (2, 4, 8 s).
      2. Si sigue fallando, prueba con el modelo de respaldo.
    Llama a al_avisar(mensaje) para contar qué está pasando.
    Devuelve (resultado, modelo_usado).

    Sirve para cualquier tipo de petición (resumen, preguntas...): "llamada"
    es la función que hace la petición concreta.
    """
    modelos = [config.MODELO, config.MODELO_RESPALDO]
    for numero, modelo in enumerate(modelos):
        for intento in range(config.REINTENTOS + 1):
            try:
                return llamada(modelo), modelo
            except Exception as error:
                if not es_error_temporal(error):
                    raise  # un error "de verdad" (clave mala, etc.): no reintentamos
                if intento < config.REINTENTOS:
                    espera = 2 ** (intento + 1)  # 2, 4, 8...
                    al_avisar(
                        f"Los servidores de Google están saturados. "
                        f"Reintento {intento + 1} de {config.REINTENTOS} en {espera} segundos…"
                    )
                    time.sleep(espera)
        if numero + 1 < len(modelos):
            al_avisar(
                f"El modelo principal sigue saturado. "
                f"Pruebo con un modelo más ligero ({modelos[numero + 1]})…"
            )
    raise ServidoresSaturados()
