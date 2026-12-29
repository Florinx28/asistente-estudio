"""
Asistente de estudio: punto de entrada de la app.

El código está repartido en varios archivos:
  - app.py              → arranque, asignaturas y navegación (este archivo)
  - pagina_apuntes.py   → resúmenes y exámenes generados a partir de los apuntes
  - pagina_examenes.py  → exámenes reales y temas más preguntados
  - ui_comun.py         → piezas de interfaz que usan varias páginas
  - config.py           → ajustes: modelos, reintentos, rutas...
  - prompts.py          → las instrucciones que le damos a la IA
  - ia.py               → hablar con Gemini
  - documentos.py       → leer PDFs y comprobar citas
  - almacen.py          → guardar y leer los datos (base de datos)

Para arrancarla:  python -m streamlit run app.py   (o doble clic en iniciar.bat)
"""

import os

import streamlit as st

import almacen
import pagina_apuntes
import pagina_examenes
from ui_comun import avisar_despues, elegir

st.set_page_config(page_title="Asistente de estudio", page_icon="📚")


# ---------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------

def cargar_secretos() -> None:
    """
    Lee los secretos de .streamlit/secrets.toml (en tu ordenador) o de la
    configuración de Streamlit Community Cloud (con la app publicada) y los
    pone como variables de entorno, que es donde los buscan ia.py y almacen.py:
      - GEMINI_API_KEY: la clave de Gemini. Obligatoria.
      - DATABASE_URL: la conexión a Supabase. Opcional: sin ella, los datos
        se guardan en este ordenador.
    Si ya existen como variables de entorno, se respetan.
    """
    try:
        secretos = dict(st.secrets)
    except FileNotFoundError:
        secretos = {}  # no hay archivo de secretos: puede venir todo de variables de entorno
    except Exception as error:
        # El archivo existe pero tiene un error de formato. Mostramos solo el tipo
        # de error y dónde está, nunca el contenido, porque contiene las claves.
        st.error(
            "El archivo `.streamlit/secrets.toml` tiene un error de formato y no "
            f"se puede leer ({type(error).__name__}).\n\n"
            "Revisa que cada secreto esté en su propia línea, con la forma "
            "`NOMBRE = \"valor\"` y comillas rectas."
        )
        st.stop()

    for nombre in ("GEMINI_API_KEY", "DATABASE_URL"):
        if not os.environ.get(nombre) and secretos.get(nombre):
            os.environ[nombre] = str(secretos[nombre])
    if not os.environ.get("GEMINI_API_KEY"):
        st.error(
            "No encuentro la clave de Gemini. Crea el archivo "
            "`.streamlit/secrets.toml` con la línea `GEMINI_API_KEY = \"tu-clave\"` "
            "(mira el README)."
        )
        st.stop()


cargar_secretos()

try:
    almacen.inicializar()
except Exception as error:
    if "tenant/user" in str(error) and "not found" in str(error):
        # Es lo que responde Supabase cuando el proyecto está pausado
        st.error(
            "No puedo conectar con Supabase: **seguramente el proyecto está pausado**. "
            "En el plan gratuito, Supabase lo pausa si pasa una semana sin usarse.\n\n"
            "Entra en supabase.com, abre el proyecto y pulsa **Restore project**. "
            "Espera unos minutos y recarga esta página. Los datos no se pierden."
        )
    else:
        st.error(
            f"No he podido conectar con la base de datos: {error}\n\n"
            "Si usas Supabase, revisa la línea DATABASE_URL de los secretos "
            "(la contraseña y que sea la conexión del *Session pooler*)."
        )
    st.stop()


# ---------------------------------------------------------------------------
# Barra lateral: asignaturas y navegación
# ---------------------------------------------------------------------------

PAGINAS = {"📄 Apuntes": "apuntes", "📝 Exámenes reales": "examenes"}

with st.sidebar:
    st.header("📚 Mis asignaturas")
    st.caption(almacen.descripcion())

    asignaturas = almacen.listar_asignaturas()

    with st.expander("➕ Nueva asignatura", expanded=not asignaturas):
        with st.form("nueva_asignatura", clear_on_submit=True):
            nombre_asignatura = st.text_input("Nombre de la asignatura")
            if st.form_submit_button("Crear") and nombre_asignatura.strip():
                st.session_state["asignatura_id"] = almacen.crear_asignatura(nombre_asignatura)
                avisar_despues(f"Asignatura «{nombre_asignatura.strip()}» creada.")
                st.rerun()

    if asignaturas:
        asignatura_id = elegir(
            "Asignatura", asignaturas, "asignatura_id", lambda a: a["nombre"]
        )
        pagina = PAGINAS[st.radio("Ver", list(PAGINAS), horizontal=True, key="pagina")]
        st.divider()

if not asignaturas:
    st.title("📚 Asistente de estudio")
    st.info("👈 Para empezar, crea una asignatura en la barra lateral.")
    st.stop()

nombre_asignatura = next(a["nombre"] for a in asignaturas if a["id"] == asignatura_id)

# El aviso de la última acción ("He reclasificado…", "Asignatura creada"…), en
# la parte principal, que es donde se mira, y también como notificación.
if aviso := st.session_state.pop("aviso", None):
    st.success(aviso, icon="✅")
    st.toast(aviso.split("\n")[0], icon="✅")

if pagina == "apuntes":
    pagina_apuntes.mostrar(asignatura_id)
else:
    pagina_examenes.mostrar(asignatura_id, nombre_asignatura)
