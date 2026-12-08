from datetime import datetime
from pathlib import Path
import time
import pandas as pd

import epic

BASE_DIR = Path(__file__).resolve().parent.parent
CARPETA_DATA = BASE_DIR / "data"
RUTA_EPIC = CARPETA_DATA / "df_epic.csv"


def _formatear_duracion(segundos: float) -> str:
    total_seg = max(0, int(round(segundos)))
    horas, resto = divmod(total_seg, 3600)
    minutos, segs = divmod(resto, 60)
    if horas > 0:
        return f"{horas}h {minutos}m {segs}s"
    if minutos > 0:
        return f"{minutos}m {segs}s"
    return f"{segs}s"


def _normalizar_valor(val: object) -> str:
    if val is None or pd.isna(val):
        return ""
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:.4f}".rstrip("0").rstrip(".")
    return str(val).strip()


def _cargar_snapshot(ruta: Path, cols_clave: list[str]) -> dict[tuple[str, ...], dict[str, str]]:
    """
    Carga una foto del CSV previo indexada por clave primaria, normalizando valores
    para detectar con precisión filas nuevas y filas actualizadas tras la descarga.
    """
    if not ruta.exists():
        return {}
    try:
        df = pd.read_csv(ruta, low_memory=False)
    except Exception:
        return {}

    if df.empty or not set(cols_clave).issubset(df.columns):
        return {}

    cols_comparar = [c for c in df.columns if c not in cols_clave]
    snapshot: dict[tuple[str, ...], dict[str, str]] = {}

    for _, row in df.iterrows():
        clave = tuple(_normalizar_valor(row.get(c)) for c in cols_clave)
        if not any(clave):
            continue
        snapshot[clave] = {c: _normalizar_valor(row.get(c)) for c in cols_comparar}

    return snapshot


def _calcular_diff_catalogo(
    snap_antes: dict[tuple[str, ...], dict[str, str]],
    ruta_despues: Path,
    cols_clave: list[str],
) -> tuple[dict[str, int], pd.DataFrame]:
    """
    Compara el estado posterior de un CSV frente a su foto previa y devuelve:
    - diccionario con previos, totales, nuevos y actualizados
    - DataFrame con todas las columnas de las filas nuevas
    """
    if not ruta_despues.exists():
        return {
            "previos": len(snap_antes),
            "totales": 0,
            "nuevos": 0,
            "actualizados": 0,
        }, pd.DataFrame()

    try:
        df_despues = pd.read_csv(ruta_despues, low_memory=False)
    except Exception:
        return {
            "previos": len(snap_antes),
            "totales": 0,
            "nuevos": 0,
            "actualizados": 0,
        }, pd.DataFrame()

    if df_despues.empty or not set(cols_clave).issubset(df_despues.columns):
        return {
            "previos": len(snap_antes),
            "totales": len(df_despues),
            "nuevos": 0,
            "actualizados": 0,
        }, pd.DataFrame()

    cols_comparar = [c for c in df_despues.columns if c not in cols_clave]
    snap_despues: dict[tuple[str, ...], dict[str, str]] = {}
    nuevos = 0
    actualizados = 0
    indices_nuevos: list[int] = []
    claves_vistas_nuevas: set[tuple[str, ...]] = set()

    for idx, row in df_despues.iterrows():
        clave = tuple(_normalizar_valor(row.get(c)) for c in cols_clave)
        if not any(clave):
            continue
        campos_despues = {c: _normalizar_valor(row.get(c)) for c in cols_comparar}
        snap_despues[clave] = campos_despues

        if clave not in snap_antes:
            nuevos += 1
            if clave not in claves_vistas_nuevas:
                claves_vistas_nuevas.add(clave)
                indices_nuevos.append(idx)
        else:
            campos_antes = snap_antes[clave]
            todas_cols = set(campos_antes.keys()) | set(campos_despues.keys())
            if any(campos_antes.get(c, "") != campos_despues.get(c, "") for c in todas_cols):
                actualizados += 1

    df_nuevos = df_despues.loc[indices_nuevos].copy() if indices_nuevos else pd.DataFrame()

    return {
        "previos": len(snap_antes),
        "totales": len(snap_despues),
        "nuevos": nuevos,
        "actualizados": actualizados,
    }, df_nuevos


def _guardar_nuevos_csv(df_nuevos: pd.DataFrame, prefijo: str, carpeta_data: Path = CARPETA_DATA) -> Path | None:
    """
    Guarda las filas nuevas con todas sus columnas en <prefijo>_nuevos_DDMMAA_HHMM.csv.
    Si no hay filas nuevas, no crea ningún archivo y devuelve None.
    """
    if df_nuevos is None or df_nuevos.empty:
        return None

    carpeta_data.mkdir(parents=True, exist_ok=True)
    marca_tiempo = datetime.now().strftime("%d%m%y_%H%M")
    ruta_salida = carpeta_data / f"{prefijo}_nuevos_{marca_tiempo}.csv"
    df_nuevos.to_csv(ruta_salida, index=False, encoding="utf-8-sig")
    return ruta_salida


def ejecutar_carga_epic() -> None:
    t_inicio_total = time.perf_counter()
    print("==========================================")
    print("     INICIANDO CARGA DE EPIC (EPIC)       ")
    print("==========================================")

    # 1. Foto previa del catálogo de Epic
    snap_epic_antes = _cargar_snapshot(RUTA_EPIC, ["namespace_epic", "id_epic"])

    # 2. Descarga de Epic (manteniendo intacto su resumen por consola)
    estado_epic = "OK"
    error_epic: str | None = None
    print("\n>>> Ejecutando descarga de Epic Games (epic.py)...")
    try:
        epic.descargar_df_epic()
    except KeyboardInterrupt:
        estado_epic = "INTERRUMPIDO"
        error_epic = "Interrupción manual del usuario (KeyboardInterrupt)"
        print(f"\n[AVISO] {error_epic} durante Epic.")
    except Exception as exc:
        estado_epic = "ERROR"
        error_epic = f"{type(exc).__name__}: {exc}"
        print(f"\n[ERROR] Fallo en descarga de Epic ({error_epic}).")

    # 3. Comparativa antes/después contra df_epic.csv y exportación de novedades
    stats_epic, df_nuevos_epic = _calcular_diff_catalogo(snap_epic_antes, RUTA_EPIC, ["namespace_epic", "id_epic"])
    ruta_nuevos = _guardar_nuevos_csv(df_nuevos_epic, prefijo="epic", carpeta_data=CARPETA_DATA)
    duracion_total = _formatear_duracion(time.perf_counter() - t_inicio_total)

    # 4. Informe final de carga_epic.py
    print("\n==========================================")
    print("   INFORME FINAL DE CARGA (carga_epic.py)  ")
    print("==========================================")
    print(f"Tiempo total invertido: {duracion_total}")
    print(f"Estado ejecución Epic : {estado_epic}" + (f" ({error_epic})" if error_epic else ""))

    print("\n--- EPIC GAMES (df_epic.csv) ---")
    print(f"Total juegos existentes: {stats_epic['totales']} (previos: {stats_epic['previos']})")
    print(f"Juegos nuevos          : {stats_epic['nuevos']}")
    print(f"Juegos actualizados    : {stats_epic['actualizados']}")
    if ruta_nuevos is not None:
        print(f"CSV juegos nuevos      : {ruta_nuevos}")
    print("==========================================")


if __name__ == "__main__":
    ejecutar_carga_epic()