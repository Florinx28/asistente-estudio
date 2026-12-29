"""
Compara modelos de IA leyendo el mismo examen: cuánto tardan y si sacan lo mismo.

Uso (en la carpeta del proyecto, con el entorno virtual activado):

    python evaluar_lectura.py "C:\\ruta\\examen.pdf" --asignatura "Psicología"

Opciones:
    --modelos gemini-3.8-flash gemini-3.1-flash-lite   (por defecto, estos dos)
    --repeticiones 2   (lee el examen varias veces con cada modelo, porque el
                        tiempo de respuesta de Google cambia mucho de una vez a otra)

Se pueden pasar varias fotos en lugar de un PDF: se tratan como un solo examen.
No guarda nada: solo lee el temario de la asignatura para clasificar las preguntas.

El primer modelo de la lista es la referencia: los demás se comparan con él.
"""

import argparse
import difflib
import os
import statistics
import sys
import tomllib
from pathlib import Path


def cargar_secretos() -> None:
    """Lee la clave de Gemini y la base de datos del mismo archivo que usa la app."""
    ruta = Path(__file__).parent / ".streamlit" / "secrets.toml"
    if not ruta.exists():
        return
    with open(ruta, "rb") as archivo:
        secretos = tomllib.load(archivo)
    for clave in ("GEMINI_API_KEY", "DATABASE_URL"):
        if clave in secretos:
            os.environ.setdefault(clave, str(secretos[clave]))


cargar_secretos()

import almacen  # noqa: E402  (después de cargar los secretos)
import config  # noqa: E402
import ia  # noqa: E402

MIME_POR_EXTENSION = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def elegir_asignatura(nombre: str | None) -> dict:
    asignaturas = almacen.listar_asignaturas()
    if nombre:
        for a in asignaturas:
            if a["nombre"].lower() == nombre.lower():
                return a
    elif len(asignaturas) == 1:
        return asignaturas[0]
    nombres = ", ".join(f"«{a['nombre']}»" for a in asignaturas) or "ninguna"
    sys.exit(f"Indica la asignatura con --asignatura. Las que hay son: {nombres}")


def leer_archivos(rutas: list[str]) -> list[tuple[bytes, str]]:
    archivos = []
    for ruta in map(Path, rutas):
        extension = ruta.suffix.lower()
        if extension not in MIME_POR_EXTENSION:
            sys.exit(f"No sé leer «{ruta.name}»: usa PDF, PNG, JPG o WEBP.")
        archivos.append((ruta.read_bytes(), MIME_POR_EXTENSION[extension]))
    if len(archivos) > 1 and any(m == "application/pdf" for _, m in archivos):
        sys.exit("Pasa un solo PDF, o varias fotos del mismo examen.")
    return archivos


def emparejar(referencia: list[dict], otra: list[dict]) -> list[tuple[dict, dict]]:
    """
    Empareja las preguntas de dos lecturas del mismo examen por su número
    ("1", "3.a"...). Si los números no sirven (vacíos o repetidos), por orden.
    """
    def numeros(preguntas):
        return [p.get("numero", "").strip().lower() for p in preguntas]

    num_ref, num_otra = numeros(referencia), numeros(otra)
    if all(num_ref) and len(set(num_ref)) == len(num_ref) and len(set(num_otra)) == len(num_otra):
        por_numero = dict(zip(num_otra, otra))
        return [(p, por_numero[n]) for n, p in zip(num_ref, referencia) if n in por_numero]
    return list(zip(referencia, otra))


def contar_tipos(preguntas: list[dict]) -> str:
    tipos = [p["tipo"] for p in preguntas]
    return f"{tipos.count('test')}/{tipos.count('verdadero_falso')}/{tipos.count('desarrollo')}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Compara modelos leyendo el mismo examen.")
    parser.add_argument("archivos", nargs="+", help="El PDF del examen, o las fotos de sus páginas")
    parser.add_argument("--asignatura", help="Nombre de la asignatura (para usar su temario)")
    parser.add_argument("--modelos", nargs="+", default=[config.MODELO, config.MODELO_RESPALDO])
    parser.add_argument("--repeticiones", type=int, default=1)
    args = parser.parse_args()

    almacen.inicializar()
    asignatura = elegir_asignatura(args.asignatura)
    temas = almacen.listar_temas(asignatura["id"])
    if not temas:
        sys.exit("Esa asignatura aún no tiene temario: sube antes un examen desde la app.")
    titulo_tema = {t["id"]: t["titulo"] for t in temas}
    archivos = leer_archivos(args.archivos)

    print(f"Asignatura «{asignatura['nombre']}», {len(temas)} temas. {almacen.descripcion()}\n")

    # 1) Leer el examen con cada modelo
    lecturas = {}  # modelo -> lista de (preguntas, medicion)
    for modelo in args.modelos:
        lecturas[modelo] = []
        for vez in range(1, args.repeticiones + 1):
            print(f"Leyendo con {modelo} ({vez}/{args.repeticiones})…", flush=True)
            try:
                lecturas[modelo].append(ia.extraer_examen_medido(archivos, temas, modelo))
            except Exception as error:
                print(f"  ❌ Ha fallado: {error}")

    # 2) Tabla de tiempos y resultados
    print(f"\n{'Modelo':<26}{'Tiempo':>9}{'Preguntas':>11}{'Test/VF/Des':>13}{'Sin tema':>10}{'Escribe':>9}  Fin")
    for modelo, resultados in lecturas.items():
        if not resultados:
            print(f"{modelo:<26}{'(todas las lecturas han fallado)':>40}")
            continue
        tiempos = [m["segundos"] for _, m in resultados]
        tiempo = f"{statistics.median(tiempos):.0f} s"
        if len(tiempos) > 1:
            tiempo += f" ({min(tiempos):.0f}-{max(tiempos):.0f})"
        preguntas, medicion = resultados[0]
        sin_tema = sum(p["tema_id"] is None for p in preguntas)
        print(
            f"{modelo:<26}{tiempo:>9}{len(preguntas):>11}{contar_tipos(preguntas):>13}"
            f"{sin_tema:>10}{medicion.get('escribe', 0):>9}  {medicion.get('fin', '?')}"
        )

    # 3) Comparar cada modelo con el primero (la referencia)
    referencia_modelo = args.modelos[0]
    if not lecturas.get(referencia_modelo):
        return
    referencia = lecturas[referencia_modelo][0][0]
    for modelo in args.modelos[1:]:
        if not lecturas.get(modelo):
            continue
        parejas = emparejar(referencia, lecturas[modelo][0][0])
        if not parejas:
            print(f"\n{modelo}: no he podido emparejar ninguna pregunta con {referencia_modelo}.")
            continue
        mismo_tipo = sum(a["tipo"] == b["tipo"] for a, b in parejas)
        mismo_tema = sum(a["tema_id"] == b["tema_id"] for a, b in parejas)
        parecido = statistics.mean(
            difflib.SequenceMatcher(None, a["enunciado"], b["enunciado"]).ratio() for a, b in parejas
        )
        print(f"\n{modelo} comparado con {referencia_modelo} ({len(parejas)} preguntas emparejadas):")
        print(f"  Mismo tipo:  {mismo_tipo}/{len(parejas)}")
        print(f"  Mismo tema:  {mismo_tema}/{len(parejas)}")
        print(f"  Enunciados:  {parecido:.0%} de parecido medio")
        diferencias = [(a, b) for a, b in parejas if a["tema_id"] != b["tema_id"] or a["tipo"] != b["tipo"]]
        for a, b in diferencias[:10]:
            print(f"  · Pregunta {a.get('numero') or '?'}: {a['enunciado'][:60]}…")
            print(f"      {referencia_modelo}: {a['tipo']}, {titulo_tema.get(a['tema_id'], 'sin tema')}")
            print(f"      {modelo}: {b['tipo']}, {titulo_tema.get(b['tema_id'], 'sin tema')}")


if __name__ == "__main__":
    main()
