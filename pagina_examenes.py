"""
Página de exámenes reales: subir exámenes de años anteriores, ver sus
preguntas y descubrir qué temas de los apuntes se preguntan más.

Cómo funciona:
  1. Se saca el "temario" de cada documento de apuntes (su lista de temas),
     una sola vez por documento.
  2. Cada examen (un PDF, o varias fotos) se manda a Gemini, que extrae sus preguntas y
     dice a qué tema del temario pertenece cada una.
  3. La base de datos cuenta cuántas preguntas hay de cada tema. El recuento
     lo hace el código, no la IA, para que sea exacto.
"""

import queue
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import almacen
import config
import documentos
import ia
from ui_comun import avisar_despues, ejecutar_con_avisos

# Gemini acepta archivos de hasta unos 20 MB enviados así, directamente
MAX_MEGAS = 19

TIPOS_LEGIBLES = {"test": "Tipo test", "verdadero_falso": "Verdadero/falso", "desarrollo": "Desarrollo"}

MIME_POR_EXTENSION = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def preparar_temario(asignatura_id: int, zona_aviso, todos: bool = False) -> None:
    """
    Saca el temario de los apuntes de la asignatura que todavía no lo tengan,
    o de todos ellos si todos=True (para volver a detectarlo desde cero).
    """
    if todos:
        pendientes = almacen.listar_documentos(asignatura_id, tipo="apuntes")
    else:
        pendientes = almacen.apuntes_sin_temario(asignatura_id)
    for documento in pendientes:
        completo = almacen.obtener_documento(documento["id"])
        texto, recortado = documentos.texto_para_ia(completo["paginas"])
        if recortado:
            st.warning(
                f"«{documento['nombre']}» es muy largo: para el temario solo he usado sus "
                f"primeros {config.MAX_CARACTERES:,} caracteres. Las preguntas de la parte "
                "final pueden quedarse sin tema; si pasa, divide el PDF en dos.".replace(",", ".")
            )
        zona_aviso.info(f"Preparando el temario de «{documento['nombre']}»…")
        limite = time.monotonic() + config.MAX_SEGUNDOS_TEMARIO
        temas, _ = ejecutar_con_avisos(
            lambda modelo: ia.detectar_temario(texto, modelo, segundos_max=limite - time.monotonic()),
            zona_aviso,
            fecha_limite=limite,
        )
        almacen.guardar_temas(documento["id"], [t.model_dump() for t in temas])
        st.caption(f"⏱️ Temario de «{documento['nombre']}»: {ia.describir_medicion(ia.ultima_medicion)}")
    zona_aviso.empty()


def agrupar_examenes(archivos, nombre_escrito: str) -> list[dict] | None:
    """
    Reparte los archivos subidos en exámenes:
      - cada PDF es un examen distinto, con el nombre de su archivo;
      - todas las fotos juntas son un único examen (las páginas de uno solo).
    Si solo hay un examen y se ha escrito un nombre, se usa ese nombre.
    Devuelve una lista de {"nombre", "archivos": [(contenido, tipo_mime)], "huella"},
    o None (tras mostrar el error) si algo no cuadra.
    """
    if not archivos:
        st.error("Sube el PDF del examen (o varios PDFs), o las fotos de sus páginas.")
        return None

    examenes = []
    fotos = []
    for archivo in archivos:
        extension = Path(archivo.name).suffix.lower()
        contenido = (archivo.getvalue(), MIME_POR_EXTENSION[extension])
        if extension == ".pdf":
            examenes.append({"nombre": Path(archivo.name).stem, "archivos": [contenido]})
        else:
            fotos.append(contenido)
    if fotos:
        primera_foto = next(a for a in archivos if not a.name.lower().endswith(".pdf"))
        examenes.append({"nombre": Path(primera_foto.name).stem, "archivos": fotos})

    if len(examenes) == 1 and nombre_escrito.strip():
        examenes[0]["nombre"] = nombre_escrito.strip()

    for examen in examenes:
        megas = sum(len(c) for c, _ in examen["archivos"]) / 1_000_000
        if megas > MAX_MEGAS:
            st.error(
                f"«{examen['nombre']}» ocupa {megas:.0f} MB y el máximo por examen son "
                f"{MAX_MEGAS} MB. Prueba con fotos de menos resolución."
            )
            return None
        examen["huella"] = documentos.huella(b"".join(c for c, _ in examen["archivos"]))
    return examenes


def guardar_examen(asignatura_id: int, examen: dict, preguntas: list[dict]) -> None:
    """Guarda un examen ya leído y sus preguntas."""
    examen_id, _ = almacen.guardar_documento(
        asignatura_id,
        examen["nombre"],
        paginas=[],  # del examen solo guardamos sus preguntas
        huella=examen["huella"],
        viene_de_pdf=examen["archivos"][0][1] == "application/pdf",
        tipo="examen",
    )
    almacen.guardar_preguntas_examen(examen_id, preguntas)


def leer_en_paralelo(asignatura_id: int, pendientes: list[dict], temas: list[dict]) -> None:
    """
    Lee varios exámenes a la vez (config.EXAMENES_A_LA_VEZ) y guarda cada uno
    en cuanto termina. Así, si cada examen tarda 2 minutos esperando a Google,
    cinco tardan unos 4 en total en lugar de 10.

    Cómo funciona:
      - Cada examen se manda a Gemini desde un "hilo" (un trabajo en segundo
        plano). Los hilos solo hablan con Gemini: no tocan la pantalla, porque
        Streamlit solo deja dibujar desde el hilo principal.
      - El hilo principal espera, va guardando los que terminan y actualiza la
        barra de progreso cada segundo.
    Anota en cada examen su resultado: "preguntas", "medicion" o "error".
    """
    avisos = queue.SimpleQueue()  # los hilos dejan aquí sus avisos de reintento
    modelos = ia.modelos_para_examenes()

    def leer(examen):
        def avisar(mensaje):
            avisos.put(f"«{examen['nombre']}»: {mensaje}")

        # Un solo plazo para todo el examen: esperas, reintentos y cambio de modelo.
        # Cada llamada recibe lo que queda de ese plazo.
        fecha_limite = time.monotonic() + config.MAX_SEGUNDOS_EXAMEN
        resultado, _ = ia.con_reintentos(
            lambda modelo: ia.extraer_examen_medido(
                examen["archivos"], temas, modelo, segundos_max=fecha_limite - time.monotonic()
            ),
            avisar,
            modelos,
            fecha_limite,
        )
        return resultado

    zona_aviso = st.empty()
    progreso = st.progress(0.0)
    inicio = time.monotonic()
    hilos = ThreadPoolExecutor(max_workers=config.EXAMENES_A_LA_VEZ)
    try:
        trabajos = {hilos.submit(leer, examen): examen for examen in pendientes}
        sin_terminar = set(trabajos)
        terminados = 0
        while sin_terminar:
            hechos, sin_terminar = wait(sin_terminar, timeout=1)
            for trabajo in hechos:
                examen = trabajos[trabajo]
                try:
                    examen["preguntas"], examen["medicion"] = trabajo.result()
                    if examen["preguntas"]:
                        guardar_examen(asignatura_id, examen, examen["preguntas"])
                except ia.ServidoresSaturados:
                    examen["error"] = "los servidores de Google están saturados"
                except Exception as error:
                    examen["error"] = str(error)
            # A partir de aquí ya se puede tocar la pantalla: lo terminado está guardado
            for trabajo in hechos:
                examen = trabajos[trabajo]
                if examen.get("error"):
                    st.error(f"❌ «{examen['nombre']}»: {examen['error']}")
                elif examen["preguntas"]:
                    st.success(f"✅ «{examen['nombre']}»: {len(examen['preguntas'])} preguntas")
                if examen.get("medicion"):
                    st.caption("⏱️ " + ia.describir_medicion(examen["medicion"]))
            terminados += len(hechos)
            while not avisos.empty():
                zona_aviso.info(avisos.get())
            progreso.progress(
                terminados / len(pendientes),
                text=f"Leídos {terminados} de {len(pendientes)} "
                f"({min(config.EXAMENES_A_LA_VEZ, len(pendientes))} a la vez) · "
                f"{time.monotonic() - inicio:.0f} s",
            )
    finally:
        # Si la usuaria toca algo y Streamlit corta, no esperamos a los hilos:
        # los que estén a medias terminan solos y su resultado se descarta.
        hilos.shutdown(wait=False, cancel_futures=True)
    zona_aviso.empty()


def formulario_subida(asignatura_id: int, hay_examenes: bool) -> None:
    """El formulario de la barra lateral para subir uno o varios exámenes y analizarlos."""
    with st.expander("⬆️ Subir exámenes", expanded=not hay_examenes):
        with st.form("subir_examen", clear_on_submit=True):
            archivos = st.file_uploader(
                "PDFs o fotos de los exámenes",
                type=["pdf", "png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True,
                help="Cada PDF es un examen distinto. Las fotos se juntan en un solo examen.",
            )
            nombre_escrito = st.text_input(
                "Nombre (si subes un solo examen)",
                placeholder="Por ejemplo: Junio 2025",
                help="Con varios exámenes, cada uno se llama como su archivo.",
            )
            if not st.form_submit_button("Guardar y analizar"):
                return

            examenes = agrupar_examenes(archivos, nombre_escrito)
            if examenes is None:
                return

            # Quitamos los que ya estaban subidos (o repetidos en esta misma subida)
            repetidos, pendientes, vistos = [], [], set()
            for examen in examenes:
                if examen["huella"] in vistos:
                    continue  # el mismo archivo elegido dos veces: lo analizamos una sola
                vistos.add(examen["huella"])
                if almacen.buscar_documento(asignatura_id, examen["huella"]):
                    repetidos.append(examen["nombre"])
                else:
                    pendientes.append(examen)
            if not pendientes:
                st.warning("Estos exámenes ya estaban subidos en esta asignatura.")
                return

            st.caption("⏳ No toques nada hasta que termine, o se cortará el análisis.")
            with st.spinner("Leyendo los exámenes… puede tardar un poco"):
                preparar_temario(asignatura_id, st.empty())
                leer_en_paralelo(asignatura_id, pendientes, almacen.listar_temas(asignatura_id))

            leidos = [e for e in pendientes if e.get("preguntas")]
            sin_preguntas = [e["nombre"] for e in pendientes if e.get("preguntas") == []]
            fallidos = [e for e in pendientes if e.get("error")]
            mensaje = []
            if leidos:
                mensaje.append("He analizado " + ", ".join(
                    f"«{e['nombre']}» ({len(e['preguntas'])} preguntas, {e['medicion']['segundos']:.0f} s)"
                    for e in leidos
                ) + ".")
            if repetidos:
                mensaje.append("Ya estaban subidos: " + ", ".join(f"«{n}»" for n in repetidos) + ".")
            if sin_preguntas:
                mensaje.append(
                    "No he encontrado preguntas en: " + ", ".join(f"«{n}»" for n in sin_preguntas)
                    + ". ¿Seguro que son exámenes?"
                )
            if fallidos:
                mensaje.append(
                    "No he podido leer: " + ", ".join(f"«{e['nombre']}» ({e['error']})" for e in fallidos)
                    + ". Vuelve a subirlos más tarde."
                )
            if not leidos:
                st.error(" ".join(mensaje))
                return
            # El detalle de tiempos y tokens, para saber dónde se va el tiempo
            detalles = [
                f"- «{e['nombre']}»: {ia.describir_medicion(e['medicion'])}"
                for e in pendientes if e.get("medicion")
            ]
            avisar_despues(" ".join(mensaje) + "\n\n⏱️ Tiempos de Gemini:\n" + "\n".join(detalles))
            st.rerun()


# Cuántas preguntas se mandan a la IA en cada petición al reclasificar
PREGUNTAS_POR_LOTE = 40


def reclasificar(asignatura_id: int, redetectar_temario: bool) -> None:
    """
    Vuelve a asignar un tema a todas las preguntas de los exámenes de la
    asignatura, usando el temario actual. No vuelve a leer los exámenes: solo
    manda a la IA el texto de las preguntas, que ya está guardado.
    """
    zona_aviso = st.empty()
    inicio_total = time.monotonic()
    modelos_usados = set()
    with st.spinner("Reclasificando las preguntas…"):
        preparar_temario(asignatura_id, zona_aviso, todos=redetectar_temario)
        temas = almacen.listar_temas(asignatura_id)
        preguntas = almacen.listar_preguntas_asignatura(asignatura_id)
        antes = {p["id"]: p["tema_id"] for p in preguntas}  # tras redetectar, ya son None

        nuevos = {}
        for inicio in range(0, len(preguntas), PREGUNTAS_POR_LOTE):
            lote = preguntas[inicio : inicio + PREGUNTAS_POR_LOTE]
            limite = time.monotonic() + config.MAX_SEGUNDOS_CLASIFICAR
            resultado, modelo_usado = ejecutar_con_avisos(
                lambda modelo, lote=lote, limite=limite: ia.clasificar_preguntas(
                    lote, temas, modelo, segundos_max=limite - time.monotonic()
                ),
                zona_aviso,
                fecha_limite=limite,
                modelos=ia.modelos_empezando_por(config.MODELO_CLASIFICAR),
            )
            # Se guarda cada grupo en cuanto está: si uno falla, los anteriores no se pierden
            almacen.cambiar_temas_preguntas(resultado)
            nuevos.update(resultado)
            modelos_usados.add(modelo_usado)

    cambios = sum(antes[i] != tema for i, tema in nuevos.items())
    sin_tema = sum(tema is None for tema in nuevos.values())
    avisar_despues(
        f"He reclasificado {len(nuevos)} preguntas: {cambios} han cambiado de tema "
        f"y {sin_tema} no encajan en ninguno. "
        f"⏱️ {time.monotonic() - inicio_total:.0f} s con {', '.join(sorted(modelos_usados))}."
    )
    st.rerun()


def mostrar_reclasificar(asignatura_id: int) -> None:
    """El panel para reclasificar las preguntas (por ejemplo, tras subir apuntes nuevos)."""
    hay_apuntes_nuevos = bool(almacen.apuntes_sin_temario(asignatura_id))
    with st.expander("🔄 Reclasificar las preguntas", expanded=hay_apuntes_nuevos):
        if hay_apuntes_nuevos:
            st.info(
                "Hay apuntes nuevos que todavía no se han tenido en cuenta. "
                "Reclasifica para que sus temas entren en las estadísticas."
            )
        st.write(
            "Vuelve a asignar un tema a todas las preguntas de los exámenes, con el "
            "temario actual de los apuntes. No hace falta volver a subir los exámenes."
        )
        redetectar = st.checkbox(
            "Volver a detectar también el temario de los apuntes",
            help="Útil si los temas detectados no te convencen. Tarda un poco más.",
            key="redetectar_temario",
        )
        if st.button("Reclasificar", key="reclasificar"):
            reclasificar(asignatura_id, redetectar)


def mostrar_estadisticas(asignatura_id: int, hay_temario: bool) -> None:
    """Los totales y el gráfico de temas más preguntados."""
    totales = almacen.resumen_examenes(asignatura_id)
    col1, col2, col3 = st.columns(3)
    col1.metric("Exámenes", totales["examenes"])
    col2.metric("Preguntas", totales["preguntas"])
    col3.metric("Sin tema", totales["sin_tema"])
    if totales["por_tipo"]:
        st.caption(
            "Tipos de pregunta: "
            + " · ".join(
                f"{TIPOS_LEGIBLES.get(tipo, tipo)}: {cantidad}"
                for tipo, cantidad in sorted(totales["por_tipo"].items(), key=lambda x: -x[1])
            )
        )

    if not hay_temario:
        st.warning(
            "Esta asignatura no tiene apuntes con temario, así que no puedo "
            "clasificar las preguntas por temas. Sube los apuntes en la página "
            "de apuntes y luego pulsa *Reclasificar*."
        )
        return

    estadisticas = almacen.estadisticas_temas(asignatura_id)
    st.subheader("📊 Temas más preguntados")
    preguntados = [e for e in estadisticas if e["preguntas"] > 0]
    if not preguntados:
        st.info("Ninguna pregunta encaja todavía en los temas de los apuntes.")
        return

    tabla = pd.DataFrame(
        {
            "Tema": [e["titulo"] for e in preguntados],
            "Preguntas": [e["preguntas"] for e in preguntados],
        }
    )
    grafico = (
        alt.Chart(tabla)
        .mark_bar()
        .encode(
            x=alt.X("Preguntas:Q", axis=alt.Axis(tickMinStep=1)),
            y=alt.Y("Tema:N", sort="-x", title=None),  # ordenado de más a menos
            tooltip=["Tema", "Preguntas"],
        )
    )
    st.altair_chart(grafico, width="stretch")

    with st.expander("Ver la tabla completa, con los temas que no han salido nunca"):
        st.dataframe(
            pd.DataFrame(
                {
                    "Tema": [e["titulo"] for e in estadisticas],
                    "Apuntes": [e["documento"] for e in estadisticas],
                    "Preguntas": [e["preguntas"] for e in estadisticas],
                    "Sale en": [
                        f"{e['examenes']} de {totales['examenes']} exámenes" for e in estadisticas
                    ],
                }
            ),
            hide_index=True,
            width="stretch",
        )

    mostrar_sin_tema(asignatura_id, totales["sin_tema"])


def mostrar_sin_tema(asignatura_id: int, cuantas: int) -> None:
    """
    Las preguntas que no encajan en ningún tema. Sirve para ver si son de una
    parte del temario que falta en los apuntes o si la IA las ha clasificado mal.
    """
    if not cuantas:
        return
    with st.expander(f"❓ Ver las {cuantas} preguntas sin tema"):
        st.caption(
            "Si muchas son de una parte del temario que no está en tus apuntes, sube esos "
            "apuntes y reclasifica. Si sí está y la IA no las ha sabido clasificar, avísame."
        )
        sin_tema = [p for p in almacen.listar_preguntas_asignatura(asignatura_id) if p["tema_id"] is None]
        st.dataframe(
            pd.DataFrame(
                {
                    "Examen": [p["examen"] for p in sin_tema],
                    "Nº": [p["numero"] for p in sin_tema],
                    "Pregunta": [p["enunciado"] for p in sin_tema],
                }
            ),
            hide_index=True,
            width="stretch",
        )


def mostrar_examen(examen: dict) -> None:
    """Las preguntas extraídas de un examen, y el botón para borrarlo."""
    preguntas = almacen.listar_preguntas_examen(examen["id"])
    with st.expander(f"{examen['nombre']}  ·  {len(preguntas)} preguntas"):
        for i, p in enumerate(preguntas, start=1):
            st.markdown(f"**{p['numero'] or i}.** {p['enunciado']}")
            if p["tipo"] == "test":
                st.markdown("\n".join(f"- {opcion}" for opcion in p["opciones"]))
            st.caption(
                f"{TIPOS_LEGIBLES.get(p['tipo'], p['tipo'])} · "
                + (f"📍 {p['tema']}" if p["tema"] else "Sin tema")
            )
        st.divider()
        confirmar = st.checkbox(
            "Sí, borrar este examen", key=f"confirmar_borrar_examen_{examen['id']}"
        )
        if st.button("Borrar", disabled=not confirmar, key=f"borrar_examen_{examen['id']}"):
            almacen.borrar_documento(examen["id"])
            avisar_despues("Examen borrado.")
            st.rerun()


def mostrar(asignatura_id: int, nombre_asignatura: str) -> None:
    """Dibuja la página de exámenes reales de una asignatura."""
    examenes = almacen.listar_documentos(asignatura_id, tipo="examen")

    with st.sidebar:
        st.subheader("📝 Exámenes reales")
        formulario_subida(asignatura_id, hay_examenes=bool(examenes))

    st.title(f"📝 Exámenes de {nombre_asignatura}")
    if not examenes:
        st.info(
            "👈 Sube exámenes de años anteriores en la barra lateral. Extraeré sus "
            "preguntas, también de fotos o escaneos, y te diré qué temas de los "
            "apuntes salen más."
        )
        if not almacen.listar_documentos(asignatura_id, tipo="apuntes"):
            st.warning(
                "Para clasificar las preguntas por temas necesito los apuntes de la "
                "asignatura: súbelos primero en la página de apuntes."
            )
        return

    temas = almacen.listar_temas(asignatura_id)
    mostrar_estadisticas(asignatura_id, hay_temario=bool(temas))
    if almacen.listar_documentos(asignatura_id, tipo="apuntes"):
        mostrar_reclasificar(asignatura_id)

    st.subheader("🗂️ Exámenes subidos")
    for examen in examenes:
        mostrar_examen(examen)

    if temas:
        with st.expander("📚 Temario de la asignatura (detectado de los apuntes)"):
            documento_actual = None
            for tema in temas:
                if tema["documento"] != documento_actual:
                    documento_actual = tema["documento"]
                    st.markdown(f"**{documento_actual}**")
                st.markdown(f"- {tema['titulo']}: {tema['descripcion']}")
            if almacen.apuntes_sin_temario(asignatura_id):
                st.caption(
                    "Hay apuntes nuevos sin temario: pulsa *Reclasificar* para tenerlos en cuenta."
                )
