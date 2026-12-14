@echo off
REM Arranca el Asistente de estudio con doble clic.

REM Ir a la carpeta donde esta este archivo (la del proyecto)
cd /d "%~dp0"

REM Comprobar que existe el entorno virtual
if not exist ".venv\Scripts\python.exe" (
    echo No encuentro el entorno virtual .venv
    echo Crealo con: python -m venv .venv  y luego  pip install -r requirements.txt
    pause
    exit /b 1
)

REM Arrancar la app con el Python del entorno virtual
".venv\Scripts\python.exe" -m streamlit run app.py

REM Si la app se cierra con un error, deja la ventana abierta para poder leerlo
pause
