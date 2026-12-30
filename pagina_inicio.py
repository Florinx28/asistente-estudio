"""
Página de inicio de una asignatura: un resumen de un vistazo y accesos
directos a lo que se suele hacer (practicar, subir exámenes...).
"""

import streamlit as st

import almacen


def nota_sobre_10(intento: dict) -> float:
    return 10 * intento["aciertos"] / intento["total"] if intento["total"] else 0.0


def con_coma(numero: float) -> str:
    """7.5 → "7,5", como se escribe en español."""
    return f"{numero:.1f}".replace(".", ",")


def mostrar_resumen(asignatura_id: int, apuntes: list[dict]) -> None:
    """Las tarjetas de arriba: apuntes, exámenes reales y última nota."""
    temas = almacen.listar_temas(asignatura_id)
    examenes = almacen.resumen_examenes(asignatura_id)
    intentos = almacen.ultimos_intentos(asignatura_id, cuantos=2)

    col1, col2, col3 = st.columns(3)
    col1.metric(
        "Apuntes",
        len(apuntes),
        help=f"{len(temas)} temas detectados" if temas else "Aún no hay temario detectado",
        border=True,
    )
    col2.metric(
        "Exámenes reales",
        examenes["examenes"],
        help=f"{examenes['preguntas']} preguntas en total",
        border=True,
    )
    if intentos:
        ultima = nota_sobre_10(intentos[0])
        cambio = None
        if len(intentos) > 1:
            diferencia = ultima - nota_sobre_10(intentos[1])
            cambio = f"{'+' if diferencia >= 0 else ''}{con_coma(diferencia)} desde la anterior"
        col3.metric("Última nota", f"{con_coma(ultima)} / 10", delta=cambio, border=True)
    else:
        col3.metric("Última nota", "—", help="Aún no has hecho ningún examen", border=True)


def mostrar_accesos(navegacion) -> None:
    """Los tres botones grandes de "¿Qué hacemos hoy?"."""
    st.subheader("¿Qué hacemos hoy?")
    col1, col2, col3 = st.columns(3)
    with col1.container(border=True, height="stretch"):
        st.markdown("**:material/task_alt: Examen de práctica**")
        st.caption("Un examen tipo test o de verdadero/falso a partir de tus apuntes, con su corrección.")
        st.page_link(navegacion.APUNTES, label="Crear un examen", icon=":material/arrow_forward:")
    with col2.container(border=True, height="stretch"):
        st.markdown("**:material/upload: Subir exámenes reales**")
        st.caption("PDF o fotos de exámenes de otros años, varios a la vez, para ver qué temas caen más.")
        st.page_link(navegacion.EXAMENES, label="Subir exámenes", icon=":material/arrow_forward:")
    with col3.container(border=True, height="stretch"):
        st.markdown("**:material/history: Repasar fallos**")
        st.caption("Las preguntas que has fallado, hasta que las aciertes.")
        st.caption(":material/schedule: Muy pronto")


def mostrar_lo_que_mas_cae(asignatura_id: int, navegacion) -> None:
    """Los 5 temas más preguntados en los exámenes reales, como barras."""
    with st.container(border=True):
        st.subheader("Lo que más cae")
        temas = [t for t in almacen.estadisticas_temas(asignatura_id) if t["preguntas"]][:5]
        if not temas:
            st.caption("Sube exámenes reales para ver qué temas se preguntan más.")
            st.page_link(navegacion.EXAMENES, label="Ir a Exámenes reales", icon=":material/arrow_forward:")
            return
        maximo = temas[0]["preguntas"]
        for tema in temas:
            st.progress(
                tema["preguntas"] / maximo,
                text=f"{tema['titulo']} · **{tema['preguntas']}** "
                f"{'pregunta' if tema['preguntas'] == 1 else 'preguntas'}",
            )
        st.page_link(navegacion.EXAMENES, label="Ver todos los temas", icon=":material/arrow_forward:")


def mostrar_ultimos_examenes(asignatura_id: int) -> None:
    """Los últimos exámenes de práctica hechos, con su nota."""
    with st.container(border=True):
        st.subheader("Tus últimos exámenes")
        intentos = almacen.ultimos_intentos(asignatura_id, cuantos=4)
        if not intentos:
            st.caption("Cuando hagas un examen de práctica, verás aquí tus notas.")
            return
        for intento in intentos:
            nota = nota_sobre_10(intento)
            icono = ":material/check_circle:" if nota >= 5 else ":material/error:"
            st.markdown(
                f"{icono} **{con_coma(nota)} / 10** · {intento['documento']} "
                f"· {intento['aciertos']} de {intento['total']} "
                f"· {intento['creado'][:10]}"
            )


def mostrar(asignatura_id: int, nombre_asignatura: str) -> None:
    """Dibuja la página de inicio de una asignatura."""
    import navegacion  # aquí y no arriba, para no importar en círculo

    st.title(nombre_asignatura)
    st.caption(almacen.descripcion())

    apuntes = almacen.listar_documentos(asignatura_id, tipo="apuntes")
    if not apuntes:
        st.info(
            "**Para empezar, sube tus apuntes.** Con ellos la app hace resúmenes, "
            "exámenes de práctica y encuentra los temas de los exámenes reales."
        )
        st.page_link(navegacion.APUNTES, label="Subir apuntes", icon=":material/upload:")
        return

    mostrar_resumen(asignatura_id, apuntes)
    mostrar_accesos(navegacion)
    col_izquierda, col_derecha = st.columns([3, 2])
    with col_izquierda:
        mostrar_lo_que_mas_cae(asignatura_id, navegacion)
    with col_derecha:
        mostrar_ultimos_examenes(asignatura_id)
