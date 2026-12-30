"""
Las páginas de la app y el menú de arriba.

Cada página es una función sin argumentos: la asignatura elegida la sacan de
la memoria de la sesión (la pone app.py). Están aquí, en su propio archivo,
para que cualquier página pueda enlazar a otra (por ejemplo, el Inicio a
Exámenes reales) sin importar app.py.
"""

import streamlit as st

import pagina_apuntes
import pagina_examenes
import pagina_inicio


def asignatura_actual() -> dict:
    """La asignatura elegida arriba a la derecha (la guarda app.py)."""
    return st.session_state["asignatura"]


def _inicio() -> None:
    asignatura = asignatura_actual()
    pagina_inicio.mostrar(asignatura["id"], asignatura["nombre"])


def _apuntes() -> None:
    pagina_apuntes.mostrar(asignatura_actual()["id"])


def _examenes() -> None:
    asignatura = asignatura_actual()
    pagina_examenes.mostrar(asignatura["id"], asignatura["nombre"])


INICIO = st.Page(_inicio, title="Inicio", icon=":material/home:", default=True)  # en la dirección principal
APUNTES = st.Page(_apuntes, title="Apuntes", icon=":material/description:", url_path="apuntes")
EXAMENES = st.Page(_examenes, title="Exámenes reales", icon=":material/assignment:", url_path="examenes")

PAGINAS = [INICIO, APUNTES, EXAMENES]
