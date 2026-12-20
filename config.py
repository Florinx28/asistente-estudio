"""
Configuración general de la app: todo lo que puede interesar cambiar está aquí.
"""

from pathlib import Path

# --- Modelos de IA ---------------------------------------------------------

# Modelo rápido de Google, disponible en el nivel gratuito de la API de Gemini.
# Si Google lo retira o da error de "modelo no encontrado", cambia solo este nombre.
MODELO = "gemini-3.8-flash"

# Modelo más ligero que usamos si el principal está saturado.
MODELO_RESPALDO = "gemini-3.1-flash-lite"

# Cuánto "piensa" el modelo principal antes de escribir: "low" es más rápido y
# suficiente para resumir. Si da un error sobre "thinking_level", pon None.
NIVEL_RAZONAMIENTO = "low"

# --- Reintentos ------------------------------------------------------------

# Cuando Google responde que está saturado: con cada modelo se prueba 1 vez
# + REINTENTOS veces más, esperando 2, 4, 8... segundos entre ellas.
REINTENTOS = 3

# Códigos de error que suelen ser temporales:
# 429 = demasiadas peticiones, 500/503/504 = problemas o saturación del servidor.
CODIGOS_TEMPORALES = {429, 500, 503, 504}

# --- Documentos ------------------------------------------------------------

# Límite de texto que mandamos al modelo, para no gastar de más con PDFs enormes.
MAX_CARACTERES = 100_000

# --- Almacenamiento --------------------------------------------------------

# Si en los secretos está DATABASE_URL, los datos se guardan en Supabase.
# Si no, en una base de datos local (SQLite), en esta carpeta.
# Está en el .gitignore: son datos personales y no deben subirse a GitHub.
CARPETA_DATOS = Path(__file__).parent / "datos"
RUTA_BASE_DATOS = CARPETA_DATOS / "asistente.db"
