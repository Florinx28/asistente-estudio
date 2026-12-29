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

# Para leer exámenes no hace falta pensar mucho: solo hay que copiar las preguntas.
# Nuestro modelo no admite "minimal" (da error 400), así que usamos "low", el más bajo.
NIVEL_RAZONAMIENTO_EXAMENES = "low"

# Límite de lo que puede escribir la IA al leer un examen. Un examen de 100
# preguntas son unos 10.000 tokens; si la IA se "enrolla" y escribe sin parar,
# así la cortamos en vez de esperar minutos.
MAX_TOKENS_EXAMEN = 20_000

# A veces la IA se "atasca" repitiendo el mismo texto (o espacios) sin parar.
# Para notarlo pronto, la respuesta se lee mientras llega y se comprime su
# final: un texto normal se queda en un 25-30 % de su tamaño, uno que se
# repite baja del 12 %. Por debajo de este límite, se corta.
LIMITE_COMPRESION_ATASCO = 0.15
VENTANA_ATASCO = 2000  # cuántos caracteres del final se miran

# Plazo para leer cada examen, contando las esperas a Google, los reintentos y
# el cambio de modelo. Una lectura normal tarda unos 2 minutos.
MAX_SEGUNDOS_EXAMEN = 300

# Plazos parecidos para sacar el temario de unos apuntes y para clasificar
# cada grupo de preguntas al reclasificar (también con reintentos incluidos).
MAX_SEGUNDOS_TEMARIO = 300
MAX_SEGUNDOS_CLASIFICAR = 180

# Modelo que lee los exámenes. Usamos el ligero: copiar preguntas es una tarea
# sencilla, y en las pruebas tardó 5 s frente a 2 minutos (o más, si el principal
# está saturado) leyendo bien todas las preguntas. Si falla, se usa el principal.
# Para comparar modelos con un examen de verdad, usa el script evaluar_lectura.py.
MODELO_EXAMENES = MODELO_RESPALDO

# Modelo que clasifica las preguntas en temas al reclasificar. También el
# ligero: el principal está muy saturado en el plan gratuito y no respondía ni
# en 3 minutos. Si falla, se usa el principal.
MODELO_CLASIFICAR = MODELO_RESPALDO

# Cuántos exámenes se leen a la vez cuando se suben varios. El plan gratuito
# limita las peticiones por minuto, así que mejor no pasar de 3.
EXAMENES_A_LA_VEZ = 3

# --- Reintentos ------------------------------------------------------------

# Cuando Google responde que está saturado: con cada modelo se prueba 1 vez
# + REINTENTOS veces más, esperando 2, 4, 8... segundos entre ellas.
REINTENTOS = 3

# Códigos de error que suelen ser temporales:
# 429 = demasiadas peticiones, 500/503/504 = problemas o saturación del servidor.
CODIGOS_TEMPORALES = {429, 500, 503, 504}

# --- Documentos ------------------------------------------------------------

# Límite de texto que mandamos al modelo, para no gastar de más con PDFs enormes.
# 400.000 caracteres son unos 100.000 tokens: cabe una ley entera del BOE.
# (Con 100.000 se cortaba la Ley de Tráfico al final del Título II, y las
# preguntas de señales, permisos o sanciones se quedaban sin tema.)
MAX_CARACTERES = 400_000

# --- Almacenamiento --------------------------------------------------------

# Si en los secretos está DATABASE_URL, los datos se guardan en Supabase.
# Si no, en una base de datos local (SQLite), en esta carpeta.
# Está en el .gitignore: son datos personales y no deben subirse a GitHub.
CARPETA_DATOS = Path(__file__).parent / "datos"
RUTA_BASE_DATOS = CARPETA_DATOS / "asistente.db"
