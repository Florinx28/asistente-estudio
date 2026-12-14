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

## Decisiones técnicas

- **Respuestas estructuradas:** las preguntas se piden a Gemini en JSON siguiendo un esquema de Pydantic, para poder mostrarlas como examen y corregirlas.
- **No fiarse ciegamente de la IA:** se descartan preguntas mal formadas, se barajan las opciones (los modelos tienden a poner la correcta siempre en la misma posición) y se verifican las citas contra el texto original.
- **Verificación de citas tolerante:** el texto extraído de un PDF tiene saltos de línea y espacios irregulares, así que la cita se normaliza y se busca por fragmentos de 6 palabras; se da por encontrada si aparece al menos el 60 %.
- **Robustez:** si la API está saturada (errores 429/5xx), se reintenta con espera exponencial (2, 4, 8 s) y, si sigue fallando, se usa un modelo de respaldo más ligero.
- **Instrucciones (prompts) iterados:** la primera versión del resumen se saltaba secciones enteras; pedir explícitamente un bloque por sección y una lista de comprobación final lo resolvió.

## Tecnologías

Python · Streamlit · Gemini API (`google-genai`) · Pydantic · pypdf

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
4. Arranca la app con el entorno virtual activado:
   ```
   python -m streamlit run app.py
   ```
   En Windows también puedes hacer doble clic en `iniciar.bat`.

## Próximos pasos

- Evaluación objetiva: comparar modelos e instrucciones midiendo tiempo, cobertura de secciones y porcentaje de citas verificadas.
- Fichas de repaso y esquemas.
- Varios documentos a la vez (RAG).
- Apuntes escaneados o fotos, aprovechando que Gemini puede leer imágenes.
