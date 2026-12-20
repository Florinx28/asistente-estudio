"""
Leer los documentos (PDFs o texto) y comprobar citas dentro de ellos.
"""

import hashlib
import re
import unicodedata

from pypdf import PdfReader

import config


def extraer_paginas_pdf(archivo) -> list[str]:
    """Lee el PDF y devuelve una lista con el texto de cada página."""
    lector = PdfReader(archivo)
    return [pagina.extract_text() or "" for pagina in lector.pages]


def huella(contenido: bytes) -> str:
    """
    Calcula una "huella digital" (hash SHA-256) del archivo: un código que
    solo depende de su contenido. Dos archivos idénticos tienen la misma
    huella, así que sirve para detectar si un PDF ya se había subido.
    """
    return hashlib.sha256(contenido).hexdigest()


def texto_para_ia(paginas: list[str]) -> tuple[str, bool]:
    """
    Junta las páginas en un solo texto para mandárselo a la IA.
    Devuelve (texto, recortado): recortado es True si era demasiado largo
    y solo usamos los primeros MAX_CARACTERES caracteres.
    """
    texto = "\n\n".join(paginas).strip()
    if len(texto) > config.MAX_CARACTERES:
        return texto[: config.MAX_CARACTERES], True
    return texto, False


# ---------------------------------------------------------------------------
# Comprobar las citas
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
