"""
Página de apuntes: elegir un documento, resumirlo y hacer exámenes sobre él.
"""

import io
import time
from pathlib import Path

import streamlit as st

import almacen
import documentos
import ia
from prompts import TIPOS_DE_PREGUNTA
from ui_comun import avisar_despues, ejecutar_con_avisos, elegir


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


def mostrar_cita(pregunta: ia.Pregunta, verificacion, hay_paginas: bool) -> None:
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


def clave_respuesta(cuestionario_id: int, i: int) -> str:
    """Nombre con el que se guarda en la sesión la respuesta a la pregunta i."""
    return f"respuesta_{cuestionario_id}_{i}"


def borrar_respuestas(cuestionario_id: int) -> None:
    """Borra lo que se marcó en un cuestionario, para empezar de nuevo."""
    prefijo = f"respuesta_{cuestionario_id}_"
    for clave in list(st.session_state):
        if clave.startswith(prefijo):
            del st.session_state[clave]
    st.session_state[f"corregido_{cuestionario_id}"] = False


def mostrar_cuestionario(
    cuestionario_id: int, preguntas: list[ia.Pregunta], verificaciones, hay_paginas: bool
) -> None:
    """Muestra las preguntas como un examen; al corregir, guarda el intento y da la nota."""
    with st.form(f"cuestionario_{cuestionario_id}"):
        for i, p in enumerate(preguntas):
            st.markdown(f"**{i + 1}.** {p.enunciado}")
            st.radio(
                f"Pregunta {i + 1}",
                options=range(len(p.opciones)),
                format_func=lambda j, opciones=p.opciones: opciones[j],
                index=None,  # sin ninguna opción marcada al principio
                key=clave_respuesta(cuestionario_id, i),
                label_visibility="collapsed",
            )
        if st.form_submit_button("Corregir", type="primary"):
            respuestas = [
                st.session_state.get(clave_respuesta(cuestionario_id, i))
                for i in range(len(preguntas))
            ]
            aciertos = sum(r == p.respuesta_correcta for r, p in zip(respuestas, preguntas))
            almacen.guardar_intento(cuestionario_id, respuestas, aciertos, len(preguntas))
            st.session_state[f"corregido_{cuestionario_id}"] = True

    if not st.session_state.get(f"corregido_{cuestionario_id}"):
        return

    respuestas = [
        st.session_state.get(clave_respuesta(cuestionario_id, i)) for i in range(len(preguntas))
    ]
    aciertos = sum(r == p.respuesta_correcta for r, p in zip(respuestas, preguntas))
    total = len(preguntas)
    st.metric("Resultado", f"{aciertos} / {total}", f"{aciertos / total:.0%} de aciertos")

    for i, (p, elegida) in enumerate(zip(preguntas, respuestas)):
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
        if i < len(verificaciones):
            mostrar_cita(p, verificaciones[i], hay_paginas)

    st.button(
        "🔄 Intentar otra vez",
        on_click=borrar_respuestas,
        args=(cuestionario_id,),
        key=f"repetir_{cuestionario_id}",
    )


# ---------------------------------------------------------------------------
# La página
# ---------------------------------------------------------------------------

def mostrar(asignatura_id: int) -> None:
    """Dibuja la página de apuntes de una asignatura."""
    # Hueco en la zona principal, para poder escribir en ella desde dentro de la
    # barra lateral (todo lo que se escribe dentro de "with st.sidebar" va a la barra)
    principal = st.container()

    with st.sidebar:
        st.divider()
        st.subheader("📄 Apuntes")
        lista_documentos = almacen.listar_documentos(asignatura_id, tipo="apuntes")

        with st.expander("⬆️ Subir apuntes", expanded=not lista_documentos):
            with st.form("subir_documento", clear_on_submit=True):
                archivo = st.file_uploader("PDF", type="pdf")
                texto_pegado = st.text_area("…o pega aquí el texto", height=100)
                nombre_documento = st.text_input(
                    "Nombre (opcional)", placeholder="Si lo dejas vacío, uso el del archivo"
                )
                if st.form_submit_button("Guardar"):
                    if archivo is not None:
                        contenido = archivo.getvalue()
                        paginas = documentos.extraer_paginas_pdf(io.BytesIO(contenido))
                        nombre = nombre_documento.strip() or Path(archivo.name).stem
                        viene_de_pdf = True
                    elif texto_pegado.strip():
                        contenido = texto_pegado.strip().encode("utf-8")
                        paginas = [texto_pegado.strip()]
                        nombre = nombre_documento.strip() or "Texto pegado"
                        viene_de_pdf = False
                    else:
                        paginas = None

                    if paginas is None:
                        st.error("Sube un PDF o pega un texto.")
                    elif not "".join(paginas).strip():
                        st.error(
                            "Ese PDF no tiene texto que leer: seguramente es un escaneo "
                            "o una foto (eso lo veremos más adelante)."
                        )
                    else:
                        documento_id, es_nuevo = almacen.guardar_documento(
                            asignatura_id,
                            nombre,
                            paginas,
                            documentos.huella(contenido),
                            viene_de_pdf,
                        )
                        st.session_state["documento_id"] = documento_id
                        avisar_despues(
                            f"«{nombre}» guardado." if es_nuevo
                            else "Ese documento ya estaba guardado en esta asignatura."
                        )
                        st.rerun()

        if not lista_documentos:
            principal.title("📄 Apuntes")
            principal.info("👈 Sube unos apuntes en la barra lateral para empezar.")
            st.stop()

        documento_id = elegir(
            "Documento",
            lista_documentos,
            "documento_id",
            lambda d: f"{d['nombre']}  ·  {d['subido'][:10]}",
        )

        with st.expander("🗑️ Borrar este documento"):
            # La "key" con el id del documento hace que la casilla empiece sin marcar
            # en cada documento: si no, al borrar uno se quedaría marcada para el siguiente.
            confirmar = st.checkbox(
                "Sí, borrarlo junto con sus resúmenes y exámenes",
                key=f"confirmar_borrar_{documento_id}",
            )
            if st.button("Borrar", disabled=not confirmar):
                almacen.borrar_documento(documento_id)
                st.session_state.pop("documento_id", None)
                avisar_despues("Documento borrado.")
                st.rerun()

    # ---------------------------------------------------------------------------
    # Zona principal: el documento elegido
    # ---------------------------------------------------------------------------

    documento = almacen.obtener_documento(documento_id)
    texto, recortado = documentos.texto_para_ia(documento["paginas"])
    hay_paginas = bool(documento["tiene_pdf"])  # el texto pegado no tiene páginas

    st.title(f"📚 {documento['nombre']}")
    detalle = f"Subido el {documento['subido']}"
    if hay_paginas:
        detalle += f" · {len(documento['paginas'])} páginas"
    st.caption(detalle)
    if recortado:
        st.warning(
            f"El documento es muy largo: la IA solo verá los primeros "
            f"{len(texto):,} caracteres."
        )

    pestana_resumen, pestana_preguntas = st.tabs(["📝 Resumen", "❓ Preguntas"])

    # --------------------------- Pestaña: Resumen ------------------------------

    with pestana_resumen:
        guardado = almacen.ultimo_resumen(documento_id)
        etiqueta = "🔄 Volver a generar" if guardado else "Generar resumen"

        if st.button(etiqueta, type="secondary" if guardado else "primary"):
            inicio = time.time()
            zona_aviso = st.empty()  # hueco para los avisos de reintento
            zona_texto = st.empty()  # hueco para el texto que se va escribiendo

            def mostrar_borrador(texto_hasta_ahora):
                zona_aviso.empty()
                zona_texto.markdown(texto_hasta_ahora + " ▌")  # el ▌ hace de cursor

            with st.spinner("Escribiendo el resumen…"):
                resumen, modelo_usado = ejecutar_con_avisos(
                    lambda modelo: ia.escribir_resumen(texto, modelo, mostrar_borrador),
                    zona_aviso,
                    al_reintentar=zona_texto.empty,  # si un intento falló a medias, borramos su texto
                )
            zona_texto.empty()  # al terminar, quitamos el borrador: abajo se muestra ordenado
            almacen.guardar_resumen(documento_id, resumen, modelo_usado, time.time() - inicio)
            guardado = almacen.ultimo_resumen(documento_id)

        if guardado:
            st.divider()
            col_titulo, col_boton = st.columns([3, 1])
            with col_titulo:
                st.header("Resumen")
            with col_boton:
                st.download_button(
                    "⬇️ Descargar",
                    data=guardado["texto"],
                    file_name=f"resumen_{documento['nombre']}.md",
                    mime="text/markdown",
                )
            detalle = f"Generado el {guardado['creado']}"
            if guardado["segundos"]:
                detalle += f" en {guardado['segundos']:.0f} segundos"
            if guardado["modelo"]:
                detalle += f" con {guardado['modelo']}"
            st.caption(detalle)

            abrir_todo = st.toggle("Abrir todas las secciones")
            mostrar_resumen(guardado["texto"], abrir_todo)

    # -------------------------- Pestaña: Preguntas -----------------------------

    with pestana_preguntas:
        cuestionarios = almacen.listar_cuestionarios(documento_id)

        with st.expander("➕ Crear un examen nuevo", expanded=not cuestionarios):
            col_cantidad, col_tipo = st.columns(2)
            with col_cantidad:
                cantidad = st.slider("Número de preguntas", min_value=5, max_value=20, value=10)
            with col_tipo:
                tipo = st.radio("Tipo de preguntas", list(TIPOS_DE_PREGUNTA), horizontal=True)

            if st.button("Generar preguntas", type="primary"):
                zona_aviso = st.empty()
                with st.spinner("Preparando las preguntas…"):
                    preguntas, modelo_usado = ejecutar_con_avisos(
                        lambda modelo: ia.crear_preguntas(texto, cantidad, tipo, modelo),
                        zona_aviso,
                    )
                if not preguntas:
                    st.error("La IA no ha devuelto preguntas válidas. Prueba a generarlas otra vez.")
                    st.stop()
                # Comprobamos ahora, una sola vez, que cada cita está de verdad en los apuntes
                verificaciones = [
                    documentos.localizar_cita(p.cita, documento["paginas"]) for p in preguntas
                ]
                cuestionario_id = almacen.guardar_cuestionario(
                    documento_id,
                    tipo,
                    [p.model_dump() for p in preguntas],
                    verificaciones,
                    modelo_usado,
                )
                st.session_state["cuestionario_id"] = cuestionario_id
                st.rerun()

        if cuestionarios:

            def describir(c):
                texto_c = f"{c['creado']} · {c['tipo']} · {c['num_preguntas']} preguntas"
                if c["num_intentos"]:
                    texto_c += f" · mejor nota {c['mejor_nota']}/{c['num_preguntas']}"
                else:
                    texto_c += " · sin hacer"
                return texto_c

            cuestionario_id = elegir(
                "Examen", cuestionarios, "cuestionario_id", describir
            )
            cuestionario = almacen.obtener_cuestionario(cuestionario_id)
            preguntas = [ia.Pregunta.model_validate(p) for p in cuestionario["preguntas"]]

            st.divider()
            mostrar_cuestionario(
                cuestionario_id, preguntas, cuestionario["verificaciones"], hay_paginas
            )

            intentos = almacen.listar_intentos(cuestionario_id)
            if intentos:
                with st.expander(f"📈 Historial de este examen ({len(intentos)} intentos)"):
                    for intento in intentos:
                        st.write(
                            f"{intento['creado']}: **{intento['aciertos']} / {intento['total']}**"
                        )
