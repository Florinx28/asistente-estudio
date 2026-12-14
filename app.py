"""
Asistente de estudio.

  - Fase 1: resúmenes por secciones a partir de PDFs o texto.
  - Fase 2: preguntas de verdadero/falso y tipo test, con corrección.

Cómo funciona, en tres pasos:
  1. Lee el texto de los apuntes (de un PDF o pegado a mano).
  2. Se lo manda a un modelo de lenguaje junto con unas instrucciones.
  3. Muestra la respuesta en pantalla.

Cada función de la app (resumen, preguntas...) es, básicamente, unas
instrucciones distintas que reutilizan esos mismos pasos.
"""

import os
import random
import re
import time
import unicodedata
from pathlib import Path

import streamlit as st
from google import genai
from pydantic import BaseModel, Field
from pypdf import PdfReader

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

# Modelo rápido de Google, disponible en el nivel gratuito de la API de Gemini.
# Si Google lo retira o da error de "modelo no encontrado", cambia solo este nombre.
MODELO = "gemini-3.8-flash"

# Modelo más ligero que usamos si el principal está saturado.
MODELO_RESPALDO = "gemini-3.1-flash-lite"

# Cuánto "piensa" el modelo principal antes de escribir: "low" es más rápido y
# suficiente para resumir. Si da un error sobre "thinking_level", pon None.
NIVEL_RAZONAMIENTO = "low"

# Reintentos cuando Google responde que está saturado: con cada modelo se
# prueba 1 vez + REINTENTOS veces más, esperando 2, 4, 8... segundos entre ellas.
REINTENTOS = 3

# Códigos de error que suelen ser temporales:
# 429 = demasiadas peticiones, 500/503/504 = problemas o saturación del servidor.
CODIGOS_TEMPORALES = {429, 500, 503, 504}

# Límite de texto que mandamos al modelo, para no gastar de más con PDFs enormes.
MAX_CARACTERES = 100_000


# ---------------------------------------------------------------------------
# Instrucciones para la IA
# ---------------------------------------------------------------------------

# Las "instrucciones" (system prompt) le dicen al modelo qué papel tiene
# y cómo queremos la respuesta. Cambiar esto cambia lo que hace la app.
#
# IMPORTANTE: la app divide el resumen en secciones usando los títulos
# que empiezan por "## ". Si cambias el formato, mantén esos títulos.
INSTRUCCIONES_RESUMEN = """\
Eres un profesor que ayuda a una estudiante universitaria a estudiar.
Vas a recibir sus apuntes entre las etiquetas <apuntes> y </apuntes>.

Tu tarea es escribir un resumen en español que le sirva para repasar TODO
el temario de los apuntes, sin dejarse ninguna parte.

Antes de escribir, identifica todas las secciones del documento (por
ejemplo, a partir de su índice o de sus títulos).

FORMATO DE LA RESPUESTA (síguelo exactamente):

Empieza DIRECTAMENTE con el primer título, sin saludos ni introducciones.
Usa títulos de nivel 2 ("## ") SOLO para estos bloques, en este orden:

## 🎯 Idea principal
Dos o tres frases con la idea central de todo el tema.

## <Título de la sección, tal como aparece en el documento>
Un bloque "## " por CADA sección principal del documento, en el mismo orden.
Dentro de cada bloque:
- Usa "### " para los apartados de esa sección.
- Explica las ideas en frases cortas o viñetas, con los términos clave en negrita.
- Incluye las fórmulas, definiciones, ejemplos numéricos y tablas importantes.
- La extensión debe ser proporcional al contenido de la sección.
- Termina el bloque con un recuadro así:
  > ⚠️ **Clave para el examen:** las 2 o 3 ideas imprescindibles de esta sección.

## 📖 Glosario
Cada concepto clave del documento con una definición breve y clara.

## ✅ Secciones cubiertas
La lista de los títulos de todas las secciones del documento, en una sola
línea separados por " · ", para comprobar que ninguna se ha quedado fuera.

REGLAS:
- No te saltes ninguna sección, aunque te parezca secundaria.
- Si el documento tiene apartados que son solo listas de términos (como un
  "diccionario" o "glosario" de una sección), no los resumas por separado:
  incluye sus términos, con su definición, en el Glosario final.
- Usa SOLO la información que aparece en los apuntes. No añadas propiedades,
  matices, ejemplos ni datos que vengan de tu propio conocimiento, aunque
  sean correctos. Si los apuntes no dicen algo, no lo digas tú.
- Escribe de forma clara y sencilla, como para repasar antes de un examen.
- Para las fórmulas usa la notación $...$.
"""

# Para las preguntas no queremos texto libre, sino datos con una estructura
# fija (enunciado, opciones, respuesta correcta...), para que la app pueda
# mostrarlas como un examen y corregirlas. Por eso le damos a Gemini estas
# "plantillas" (modelos de Pydantic) y le pedimos que responda rellenándolas.
INSTRUCCIONES_PREGUNTAS = """\
Eres un profesor que prepara preguntas de examen para una estudiante
universitaria. Vas a recibir sus apuntes entre las etiquetas <apuntes> y
</apuntes>, y una petición con el número y el tipo de preguntas.

Cómo deben ser las preguntas:
- Repártelas entre TODAS las secciones de los apuntes, no solo las primeras.
- Que comprueben comprensión, no solo memoria: relaciones entre conceptos,
  comparaciones, por qué ocurre algo, aplicar una fórmula a un caso...
- Mezcla dificultades: algunas fáciles, la mayoría medias y alguna difícil.
- Enunciados claros, sin ambigüedades, y con una sola respuesta correcta.

Preguntas de verdadero/falso:
- "opciones" debe ser exactamente ["Verdadero", "Falso"].
- Que más o menos la mitad sean verdaderas y la mitad falsas.
- Las falsas deben ser creíbles: un detalle cambiado, una propiedad
  atribuida al concepto equivocado, una condición que falta...

Preguntas tipo test:
- Exactamente 4 opciones, una sola correcta.
- Las incorrectas deben ser plausibles (errores típicos de un estudiante),
  no absurdas. Nada de "todas las anteriores" ni "ninguna de las anteriores".

En "explicacion", explica brevemente por qué la respuesta correcta lo es
(y, si ayuda, por qué la opción incorrecta más tentadora no lo es).
En "seccion", indica de qué sección de los apuntes sale la pregunta.

En "cita", COPIA LITERALMENTE el fragmento de los apuntes que demuestra la
respuesta correcta: entre una y tres frases seguidas (máximo unas 50 palabras),
con las mismas palabras y en el mismo orden que en los apuntes. No lo resumas,
no lo parafrasees, no lo traduzcas y no juntes frases de sitios distintos.
La app comprobará que el fragmento aparece tal cual en los apuntes.

Usa SOLO la información de los apuntes. No preguntes por cosas que no
aparezcan en ellos. Escribe en español. Para fórmulas usa la notación $...$.
"""

TIPOS_DE_PREGUNTA = {
    "Mezcla": "mezcla de verdadero/falso y tipo test (más o menos mitad y mitad)",
    "Verdadero/Falso": "todas de verdadero/falso",
    "Tipo test": "todas tipo test con 4 opciones",
}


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
# Funciones: leer apuntes y hablar con la IA
# ---------------------------------------------------------------------------

def extraer_paginas_pdf(archivo) -> list[str]:
    """Lee el PDF y devuelve una lista con el texto de cada página."""
    lector = PdfReader(archivo)
    return [pagina.extract_text() or "" for pagina in lector.pages]


def configuracion(instrucciones: str, modelo: str, **extra) -> dict:
    """Prepara la configuración común de cada llamada a Gemini."""
    config = {"system_instruction": instrucciones, **extra}
    # El ajuste de razonamiento solo se lo pasamos al modelo principal, por si
    # el de respaldo no lo admite.
    if NIVEL_RAZONAMIENTO and modelo == MODELO:
        config["thinking_config"] = {"thinking_level": NIVEL_RAZONAMIENTO}
    return config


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
# Funciones: comprobar las citas
# ---------------------------------------------------------------------------

def normalizar(texto: str) -> str:
    """
    Deja el texto "limpio" para poder compararlo: minúsculas, sin signos de
    puntuación y con un solo espacio entre palabras. Hace falta porque el texto
    sacado de un PDF suele tener saltos de línea y espacios en sitios raros.
    """
    texto = unicodedata.normalize("NFKC", texto).lower()
    return " ".join(re.findall(r"\w+", texto))


def localizar_cita(cita: str, paginas: list[str]) -> tuple[bool, int | None]:
    """
    Busca la cita en los apuntes. No exige que coincida carácter a carácter:
    parte la cita en trozos de 6 palabras seguidas y mira cuántos aparecen en
    cada página. Si aparece al menos el 60 % de los trozos en una página, la
    damos por encontrada.
    Devuelve (encontrada, número de página o None).
    """
    palabras = normalizar(cita).split()
    if len(palabras) < 3:
        return False, None
    n = min(6, len(palabras))
    trozos = [" ".join(palabras[i:i + n]) for i in range(len(palabras) - n + 1)]

    mejor_pagina, mejor_coincidencias = None, 0
    for numero, pagina in enumerate(paginas, start=1):
        pagina_limpia = f" {normalizar(pagina)} "
        coincidencias = sum(f" {trozo} " in pagina_limpia for trozo in trozos)
        if coincidencias > mejor_coincidencias:
            mejor_pagina, mejor_coincidencias = numero, coincidencias

    encontrada = mejor_coincidencias / len(trozos) >= 0.6
    return encontrada, mejor_pagina if encontrada else None


# ---------------------------------------------------------------------------
# Funciones: reintentos cuando Google está saturado
# ---------------------------------------------------------------------------

class ServidoresSaturados(Exception):
    """Error propio: ni el modelo principal ni el de respaldo han respondido."""


def es_error_temporal(error: Exception) -> bool:
    """¿Es un error de saturación que merece la pena reintentar?"""
    return getattr(error, "code", None) in CODIGOS_TEMPORALES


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
    modelos = [MODELO, MODELO_RESPALDO]
    for numero, modelo in enumerate(modelos):
        for intento in range(REINTENTOS + 1):
            try:
                return llamada(modelo), modelo
            except Exception as error:
                if not es_error_temporal(error):
                    raise  # un error "de verdad" (clave mala, etc.): no reintentamos
                if intento < REINTENTOS:
                    espera = 2 ** (intento + 1)  # 2, 4, 8...
                    al_avisar(
                        f"Los servidores de Google están saturados. "
                        f"Reintento {intento + 1} de {REINTENTOS} en {espera} segundos…"
                    )
                    time.sleep(espera)
        if numero + 1 < len(modelos):
            al_avisar(
                f"El modelo principal sigue saturado. "
                f"Pruebo con un modelo más ligero ({modelos[numero + 1]})…"
            )
    raise ServidoresSaturados()


def ejecutar_con_avisos(llamada, zona_aviso, al_reintentar=None):
    """
    Ejecuta con_reintentos() mostrando los avisos en pantalla y convirtiendo
    los errores en mensajes claros. Devuelve (resultado, modelo) o para la app.
    """
    def avisar(mensaje):
        if al_reintentar:
            al_reintentar()
        zona_aviso.info(mensaje)

    try:
        return con_reintentos(llamada, avisar)
    except ServidoresSaturados:
        zona_aviso.empty()
        st.error(
            "Los servidores de Google están saturados ahora mismo y no han "
            "respondido tras varios intentos. Espera unos minutos y vuelve a probar."
        )
        st.stop()
    except Exception as error:
        zona_aviso.empty()
        st.error(f"Ha fallado la llamada a la IA: {error}")
        st.stop()
    finally:
        zona_aviso.empty()


# ---------------------------------------------------------------------------
# Funciones: mostrar resultados
# ---------------------------------------------------------------------------

def dividir_en_secciones(texto_md: str) -> list[tuple[str | None, str]]:
    """
    Parte el resumen en bloques usando los títulos "## ".
    Devuelve una lista de (título, contenido). Si hay texto antes del
    primer título, va en un bloque con título None.
    """
    secciones = []
    titulo, lineas = None, []
    for linea in texto_md.splitlines():
        if linea.startswith("## "):
            if titulo is not None or "".join(lineas).strip():
                secciones.append((titulo, "\n".join(lineas).strip()))
            titulo, lineas = linea[3:].strip(), []
        else:
            lineas.append(linea)
    secciones.append((titulo, "\n".join(lineas).strip()))
    return secciones


def mostrar_resumen(resumen: str, abrir_todo: bool) -> None:
    """Muestra la idea principal a la vista y el resto en secciones plegables."""
    for titulo, contenido in dividir_en_secciones(resumen):
        if titulo is None:
            if contenido:
                st.markdown(contenido)
        elif "Idea principal" in titulo:
            st.subheader(titulo)
            st.markdown(contenido)
        else:
            with st.expander(titulo, expanded=abrir_todo):
                st.markdown(contenido)


def borrar_respuestas() -> None:
    """Borra lo que se marcó en el cuestionario, para empezar de nuevo."""
    for clave in list(st.session_state):
        if clave.startswith("respuesta_"):
            del st.session_state[clave]
    st.session_state["corregido"] = False


def mostrar_cita(pregunta: Pregunta, verificacion, hay_paginas: bool) -> None:
    """Muestra el fragmento de los apuntes en el que se basa la respuesta."""
    with st.expander("📖 Ver de dónde sale en tus apuntes"):
        st.markdown(f"> {pregunta.cita}")
        encontrada, pagina = verificacion
        if encontrada:
            donde = f", en la página {pagina} del PDF" if hay_paginas and pagina else ""
            st.caption(f"✅ He comprobado que este fragmento está en tus apuntes{donde}.")
        else:
            st.caption(
                "⚠️ No he encontrado este fragmento tal cual en tus apuntes. Puede "
                "que la IA lo haya reescrito o que tenga fórmulas que el PDF guarda "
                "de otra forma. Compruébalo antes de fiarte de esta pregunta."
            )


def mostrar_cuestionario(preguntas: list[Pregunta], verificaciones, hay_paginas) -> None:
    """Muestra las preguntas como un examen y, al pulsar Corregir, la nota."""
    with st.form("cuestionario"):
        for i, p in enumerate(preguntas):
            st.markdown(f"**{i + 1}.** {p.enunciado}")
            st.radio(
                f"Pregunta {i + 1}",
                options=range(len(p.opciones)),
                format_func=lambda j, opciones=p.opciones: opciones[j],
                index=None,  # sin ninguna opción marcada al principio
                key=f"respuesta_{i}",
                label_visibility="collapsed",
            )
        if st.form_submit_button("Corregir", type="primary"):
            st.session_state["corregido"] = True

    if not st.session_state.get("corregido"):
        return

    aciertos = sum(
        st.session_state.get(f"respuesta_{i}") == p.respuesta_correcta
        for i, p in enumerate(preguntas)
    )
    total = len(preguntas)
    st.metric("Resultado", f"{aciertos} / {total}", f"{aciertos / total:.0%} de aciertos")

    for i, p in enumerate(preguntas):
        elegida = st.session_state.get(f"respuesta_{i}")
        correcta = p.opciones[p.respuesta_correcta]
        if elegida == p.respuesta_correcta:
            st.success(f"**{i + 1}.** ✅ Correcto: {correcta}")
        elif elegida is None:
            st.warning(f"**{i + 1}.** Sin responder. La respuesta era: **{correcta}**")
        else:
            st.error(
                f"**{i + 1}.** ❌ Marcaste «{p.opciones[elegida]}». "
                f"La respuesta correcta era: **{correcta}**"
            )
        st.caption(f"💡 {p.explicacion}  \n📍 Sección: {p.seccion}")
        if verificaciones and i < len(verificaciones):
            mostrar_cita(p, verificaciones[i], hay_paginas)

    st.button("🔄 Intentar otra vez", on_click=borrar_respuestas)


# ---------------------------------------------------------------------------
# Interfaz
# ---------------------------------------------------------------------------

st.set_page_config(page_title="Asistente de estudio", page_icon="📚")


def cargar_clave() -> None:
    """
    Busca la clave de Gemini, por este orden:
      1. En .streamlit/secrets.toml (el archivo de "secretos" de Streamlit),
         que es lo cómodo en tu ordenador y lo que se usa al publicar la app.
      2. En la variable de entorno GEMINI_API_KEY (la forma de antes).
    Si no la encuentra, avisa y para la app.
    """
    if not os.environ.get("GEMINI_API_KEY"):
        try:
            os.environ["GEMINI_API_KEY"] = st.secrets["GEMINI_API_KEY"]
        except Exception:
            pass  # no hay archivo de secretos o no tiene la clave
    if not os.environ.get("GEMINI_API_KEY"):
        st.error(
            "No encuentro la clave de Gemini. Crea el archivo "
            "`.streamlit/secrets.toml` con la línea `GEMINI_API_KEY = \"tu-clave\"` "
            "(mira el README)."
        )
        st.stop()


cargar_clave()

st.title("📚 Asistente de estudio")
st.write("Sube tus apuntes en PDF o pega el texto, y elige qué quieres preparar.")

archivo = st.file_uploader("Apuntes en PDF", type="pdf")
texto_pegado = st.text_area("…o pega aquí el texto", height=150)


def obtener_apuntes() -> tuple[str, str, list[str], bool]:
    """
    Devuelve (texto, nombre, paginas, hay_paginas) de los apuntes, o para la
    app si no hay texto. Si el texto viene pegado, "paginas" es una sola
    "página" con todo el texto, y hay_paginas es False.
    """
    if archivo is not None:
        paginas = extraer_paginas_pdf(archivo)
        texto = "\n\n".join(paginas).strip()
        nombre = Path(archivo.name).stem
        hay_paginas = True
    else:
        texto = texto_pegado.strip()
        paginas = [texto]
        nombre = "apuntes"
        hay_paginas = False

    if not texto:
        st.error(
            "No he encontrado texto. Si el PDF es un escaneo o una foto de "
            "apuntes a mano, no tiene texto que leer (eso lo veremos más adelante)."
        )
        st.stop()

    if len(texto) > MAX_CARACTERES:
        st.warning(
            f"Los apuntes son muy largos; uso solo los primeros "
            f"{MAX_CARACTERES:,} caracteres."
        )
        texto = texto[:MAX_CARACTERES]
    return texto, nombre, paginas, hay_paginas


pestana_resumen, pestana_preguntas = st.tabs(["📝 Resumen", "❓ Preguntas"])

# --------------------------- Pestaña: Resumen ------------------------------

with pestana_resumen:
    if st.button("Generar resumen", type="primary"):
        texto, nombre, _, _ = obtener_apuntes()

        # Pedir el resumen y mostrarlo mientras se escribe
        st.session_state.pop("resumen", None)  # borra el resumen anterior de la pantalla
        inicio = time.time()
        zona_aviso = st.empty()  # hueco para los avisos de reintento
        zona_texto = st.empty()  # hueco para el texto que se va escribiendo

        def mostrar_borrador(texto_hasta_ahora):
            zona_aviso.empty()
            zona_texto.markdown(texto_hasta_ahora + " ▌")  # el ▌ hace de cursor

        with st.spinner("Escribiendo el resumen…"):
            resumen, modelo_usado = ejecutar_con_avisos(
                lambda modelo: escribir_resumen(texto, modelo, mostrar_borrador),
                zona_aviso,
                al_reintentar=zona_texto.empty,  # si un intento falló a medias, borramos su texto
            )
        zona_texto.empty()  # al terminar, quitamos el borrador: abajo se muestra ordenado

        # Lo guardamos en la "memoria" de la sesión: Streamlit vuelve a ejecutar
        # todo el script con cada clic (por ejemplo, al pulsar Descargar), y sin
        # esto el resumen desaparecería de la pantalla.
        st.session_state["resumen"] = resumen
        st.session_state["nombre"] = nombre
        st.session_state["segundos"] = time.time() - inicio
        st.session_state["modelo_usado"] = modelo_usado

    # Mostrar el último resumen generado
    if "resumen" in st.session_state:
        st.divider()
        col_titulo, col_boton = st.columns([3, 1])
        with col_titulo:
            st.header("Resumen")
        with col_boton:
            st.download_button(
                "⬇️ Descargar",
                data=st.session_state["resumen"],
                file_name=f"resumen_{st.session_state.get('nombre', 'apuntes')}.md",
                mime="text/markdown",
            )

        # Usamos .get() en lugar de [...]: si un dato no está guardado (por ejemplo,
        # un resumen generado con una versión anterior de la app), no da error.
        segundos = st.session_state.get("segundos")
        modelo_usado = st.session_state.get("modelo_usado")
        if segundos is not None:
            detalle = f"Generado en {segundos:.0f} segundos"
            if modelo_usado:
                detalle += f" con {modelo_usado}"
            st.caption(detalle)

        abrir_todo = st.toggle("Abrir todas las secciones")
        mostrar_resumen(st.session_state["resumen"], abrir_todo)

# -------------------------- Pestaña: Preguntas -----------------------------

with pestana_preguntas:
    col_cantidad, col_tipo = st.columns(2)
    with col_cantidad:
        cantidad = st.slider("Número de preguntas", min_value=5, max_value=20, value=10)
    with col_tipo:
        tipo = st.radio("Tipo de preguntas", list(TIPOS_DE_PREGUNTA), horizontal=True)

    if st.button("Generar preguntas", type="primary"):
        texto, _, paginas, hay_paginas = obtener_apuntes()
        zona_aviso = st.empty()
        with st.spinner("Preparando las preguntas…"):
            preguntas, modelo_usado = ejecutar_con_avisos(
                lambda modelo: crear_preguntas(texto, cantidad, tipo, modelo),
                zona_aviso,
            )
        if not preguntas:
            st.error("La IA no ha devuelto preguntas válidas. Prueba a generarlas otra vez.")
            st.stop()
        borrar_respuestas()  # que no se queden marcadas respuestas de un examen anterior
        st.session_state["preguntas"] = preguntas
        st.session_state["modelo_preguntas"] = modelo_usado
        # Comprobamos ahora, una sola vez, que cada cita está de verdad en los apuntes
        st.session_state["verificaciones"] = [
            localizar_cita(p.cita, paginas) for p in preguntas
        ]
        st.session_state["hay_paginas"] = hay_paginas

    if "preguntas" in st.session_state:
        st.divider()
        st.caption(
            f"{len(st.session_state['preguntas'])} preguntas generadas con "
            f"{st.session_state.get('modelo_preguntas', 'Gemini')}"
        )
        mostrar_cuestionario(
            st.session_state["preguntas"],
            st.session_state.get("verificaciones"),  # .get(): puede no existir si las
            st.session_state.get("hay_paginas", False),  # preguntas son de una versión anterior
        )
