"""
Piezas de interfaz que usan varias páginas de la app.
"""

import streamlit as st

import ia


def ejecutar_con_avisos(llamada, zona_aviso, al_reintentar=None, fecha_limite=None, modelos=None):
    """
    Ejecuta ia.con_reintentos() mostrando los avisos en pantalla y convirtiendo
    los errores en mensajes claros. Devuelve (resultado, modelo) o para la app.
    "fecha_limite" (de time.monotonic()) es el plazo para todo, reintentos incluidos.
    "modelos" es el orden en que se prueban (por defecto, el principal primero).
    """
    def avisar(mensaje):
        if al_reintentar:
            al_reintentar()
        zona_aviso.info(mensaje)

    try:
        return ia.con_reintentos(llamada, avisar, modelos, fecha_limite=fecha_limite)
    except ia.TiempoAgotado as error:
        zona_aviso.empty()
        st.error(str(error))
        st.stop()
    except ia.ServidoresSaturados:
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


def elegir(etiqueta: str, elementos: list[dict], clave_sesion: str, texto, donde=st, ancho="stretch"):
    """
    Muestra un desplegable para elegir un elemento de la lista y recuerda la
    elección en la memoria de la sesión (por ejemplo, la asignatura elegida).
    "texto" es una función que dice cómo mostrar cada elemento, y "ancho" el
    ancho del desplegable ("stretch" para ocupar todo el sitio, o píxeles).
    Devuelve el id elegido.
    """
    ids = [e["id"] for e in elementos]
    por_id = {e["id"]: e for e in elementos}
    actual = st.session_state.get(clave_sesion)
    indice = ids.index(actual) if actual in ids else 0
    elegido = donde.selectbox(
        etiqueta, ids, index=indice, format_func=lambda i: texto(por_id[i]), width=ancho
    )
    st.session_state[clave_sesion] = elegido
    return elegido


def avisar_despues(mensaje: str) -> None:
    """Guarda un aviso para mostrarlo después de recargar la página."""
    st.session_state["aviso"] = mensaje
