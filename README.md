# 📚 Asistente de estudio

Aplicación web que convierte apuntes en PDF en material de estudio usando IA generativa (Gemini): resúmenes por secciones y exámenes de verdadero/falso o tipo test con corrección automática.

La hice para ayudar a mi pareja a estudiar su carrera, y como proyecto para aprender a construir aplicaciones con modelos de lenguaje.

## Qué hace

**📝 Resúmenes**
- Resume el documento **sección por sección**, sin saltarse ninguna, con fórmulas, ejemplos y tablas.
- Cada sección termina con un recuadro **"⚠️ Clave para el examen"**.
- Se muestra en **secciones plegables**, con un glosario final y una lista de secciones cubiertas para comprobar que no falta nada.
- El texto aparece **mientras se genera** (streaming) y se puede **descargar** en Markdown.

**❓ Exámenes**
- Preguntas de **verdadero/falso**, **tipo test** o mezcla, repartidas por todo el temario.
- **Corrección automática** con nota, explicación de cada respuesta y la sección de donde sale.
- **Cita verificada:** cada respuesta muestra el fragmento literal de los apuntes en que se basa, y la app **comprueba por su cuenta** que ese fragmento existe en el PDF y en qué página. Así se detectan citas inventadas por la IA.

**📊 Exámenes reales**
- Se suben exámenes de años anteriores en **PDF o en fotos** (también escaneos): Gemini lee el archivo directamente y extrae sus preguntas (tipo test, verdadero/falso o desarrollo).
- Se pueden subir **varios exámenes a la vez**: cada PDF es un examen y las fotos se juntan en uno. Se leen hasta 3 a la vez, con una barra de progreso, y los que ya estaban subidos se saltan.
- Cada pregunta se clasifica en uno de los **temas de los apuntes**, que la IA detecta antes a partir de los documentos de la asignatura.
- La app muestra un **gráfico de los temas más preguntados** y en cuántos exámenes sale cada uno, incluidos los que no han salido nunca.
- Si se añaden apuntes nuevos, las preguntas se pueden **reclasificar** sin volver a subir los exámenes: solo se manda a la IA el texto de las preguntas, ya guardado, en lotes de 40.

**🗂️ Organización y memoria**
- Los apuntes se organizan por **asignaturas**.
- Todo se guarda: documentos, resúmenes, exámenes generados y **cada intento** con su nota. Al volver a abrir un documento, su resumen aparece al instante, sin volver a llamar a la IA.
- Cada examen muestra cuántas veces se ha hecho y la **mejor nota**, y tiene su historial de intentos.
- Si se sube dos veces el mismo PDF, se detecta por su huella (hash SHA-256) y no se duplica.

## Estructura del código

| Archivo | Qué hace |
|---|---|
| `app.py` | Arranque, asignaturas y navegación |
| `navegacion.py` | Las páginas del menú de arriba |
| `pagina_inicio.py` | Resumen de la asignatura y accesos directos |
| `pagina_apuntes.py` | Resúmenes y exámenes generados a partir de los apuntes |
| `pagina_examenes.py` | Exámenes reales y temas más preguntados |
| `ui_comun.py` | Piezas de interfaz compartidas |
| `.streamlit/config.toml` | Colores, letra y esquinas de la interfaz |
| `config.py` | Ajustes: modelos, reintentos, rutas |
| `prompts.py` | Las instrucciones que se le dan a la IA |
| `ia.py` | Las llamadas a Gemini, las respuestas estructuradas y los reintentos |
| `documentos.py` | Leer PDFs y verificar citas |
| `almacen.py` | Guardar y leer los datos (PostgreSQL en Supabase, o SQLite en local) |
| `evaluar_lectura.py` | Script para comparar modelos leyendo el mismo examen (tiempo y calidad) |

Todo el acceso a datos pasa por `almacen.py`. Usa las mismas consultas SQL para PostgreSQL y SQLite, y elige la base de datos según la configuración: así se puede desarrollar en local y usar la nube en producción sin tocar el resto de la app.

## Decisiones técnicas

- **Respuestas estructuradas:** las preguntas se piden a Gemini en JSON siguiendo un esquema de Pydantic, para poder mostrarlas como examen y corregirlas.
- **No fiarse ciegamente de la IA:** se descartan preguntas mal formadas, se barajan las opciones (los modelos tienden a poner la correcta siempre en la misma posición) y se verifican las citas contra el texto original.
- **Verificación de citas tolerante:** el texto extraído de un PDF tiene saltos de línea y espacios irregulares, así que la cita se normaliza y se busca por fragmentos de 6 palabras; se da por encontrada si aparece al menos el 60 %.
- **Robustez:** si la API está saturada (errores 429/5xx), se reintenta con espera exponencial (2, 4, 8 s) y, si sigue fallando, se usa un modelo de respaldo más ligero.
- **Una base de datos, dos motores:** las consultas usan parámetros (`?`) en lugar de meter los datos en el SQL, lo que evita la inyección SQL; se adaptan a la sintaxis de PostgreSQL al ejecutarse. Con Supabase se reutiliza una única conexión (con un cerrojo para los distintos usuarios) y se reconecta sola si se corta.
- **Seguridad en Supabase:** las tablas tienen activada la seguridad a nivel de fila (RLS) sin reglas, así que la API pública que Supabase genera automáticamente no puede leerlas; la app accede con una conexión directa autenticada.
- **La IA clasifica, el código cuenta:** para saber qué temas caen más, la IA solo decide a qué tema pertenece cada pregunta, eligiendo de una lista cerrada de temas con su id (los ids inventados se descartan). El recuento lo hace la base de datos con SQL, que es exacto; los modelos de lenguaje se equivocan contando.
- **Documentos multimodales:** los exámenes se envían a Gemini como archivo (PDF o imágenes) en lugar de extraer su texto, para que funcionen también los escaneos y las fotos.
- **Medir antes de optimizar:** leer un examen tardaba minutos. La app empezó a medir cada llamada (segundos y tokens leídos, pensados y escritos), y eso mostró que la IA escribía una cantidad normal de texto: el tiempo se iba esperando a los servidores. Por eso la solución fue leer varios exámenes a la vez en paralelo (con hilos que solo hablan con Gemini, porque Streamlit solo dibuja desde el hilo principal), en vez de cambiar las instrucciones. La medición también destapó el segundo problema: a veces la IA se atasca repitiendo texto (o espacios) hasta llegar a su límite, y eso tardaba más de 10 minutos. Ahora la respuesta se lee en streaming mientras llega y se vigila comprimiendo su final: un texto normal se queda en un 25-30 % de su tamaño y uno que se repite baja del 12 %. Si baja del 15 %, se corta en segundos, se guarda para depurar y se prueba con el otro modelo.
- **Evaluar modelos con datos reales:** `evaluar_lectura.py` lee el mismo examen con varios modelos y compara tiempo, número de preguntas, tipos y temas asignados, para elegir el modelo con datos en lugar de a ojo.
- **Instrucciones (prompts) iterados:** la primera versión del resumen se saltaba secciones enteras; pedir explícitamente un bloque por sección y una lista de comprobación final lo resolvió.

## Tecnologías

Python · Streamlit · Gemini API (`google-genai`) · Pydantic · pypdf · PostgreSQL (Supabase) · psycopg · SQLite

## Cómo ejecutarla

1. Clona el repositorio y crea un entorno virtual:
   ```
   python -m venv .venv
   .venv\Scripts\Activate.ps1        # en Windows (PowerShell)
   source .venv/bin/activate         # en Mac o Linux
   pip install -r requirements.txt
   ```
2. Consigue una clave gratuita de la API de Gemini en [Google AI Studio](https://aistudio.google.com).
3. Crea el archivo `.streamlit/secrets.toml` con tu clave:
   ```toml
   GEMINI_API_KEY = "tu-clave"
   ```
   Este archivo está en el `.gitignore`: **nunca se sube a GitHub**.

   **Opcional, para guardar los datos en la nube:** crea un proyecto en [Supabase](https://supabase.com), copia la cadena de conexión del *Session pooler* (botón **Connect**) y añádela al mismo archivo:
   ```toml
   DATABASE_URL = "postgresql://postgres.xxxx:tu-contraseña@aws-0-xx.pooler.supabase.com:5432/postgres"
   ```
   Las tablas se crean solas la primera vez. Sin esta línea, los datos se guardan en local, en la carpeta `datos/` (también en el `.gitignore`).
4. Arranca la app con el entorno virtual activado:
   ```
   python -m streamlit run app.py
   ```
   En Windows también puedes hacer doble clic en `iniciar.bat`.

## Próximos pasos

- Evaluación objetiva: comparar modelos e instrucciones midiendo tiempo, cobertura de secciones y porcentaje de citas verificadas.
- Generar exámenes imitando el estilo de los exámenes reales e insistiendo en los temas que más caen.
- Preguntas de desarrollo con corrección por IA, y resolver exámenes subidos en modo práctica.
- Fichas de repaso y esquemas.
- Varios documentos a la vez (RAG).
- Apuntes escaneados o fotos, aprovechando que Gemini puede leer imágenes.
