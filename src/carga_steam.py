from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import pandas as pd
import requests

import steam

BASE_DIR = Path(__file__).resolve().parent.parent
CARPETA_DATA = BASE_DIR / "data"
RUTA_STEAM = CARPETA_DATA / "df_steam.csv"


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


def _limpiar_cola_pendientes_steam() -> int:
    """
    Limpia automáticamente la cola pendiente previa de Steam para que la descarga
    parta únicamente de las novedades/modificaciones desde la fecha del CSV.
    Devuelve cuántas entradas pendientes había antes de limpiar.
    """
    ruta_cola = getattr(steam, "RUTA_COLA_PENDIENTES", CARPETA_DATA / "steam_cola_pendientes.json")
    previos = 0

    if ruta_cola.exists():
        try:
            datos = json.loads(ruta_cola.read_text(encoding="utf-8"))
            if isinstance(datos, dict):
                pendientes = datos.get("pendientes")
                if isinstance(pendientes, dict):
                    previos = len(pendientes)
                elif datos.get("total_pendientes") is not None:
                    previos = int(datos["total_pendientes"])
        except Exception:
            previos = 0

    guardar_fn = getattr(steam, "_guardar_cola_pendientes", None)
    if callable(guardar_fn):
        guardar_fn({})
    else:
        ruta_cola.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "total_pendientes": 0,
            "actualizado_iso": datetime.now(timezone.utc).isoformat(),
            "pendientes": {},
        }
        ruta_cola.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    return previos


def _inspeccionar_getapplist_desde_csv(
    ids_existentes_steam: set[str],
    solo_juegos: bool = True,
) -> tuple[int, int, int | None, str]:
    """
    Consulta GetAppList usando la fecha del CSV (o estado previo) antes de lanzar
    appdetails e imprime cuántas apps ha devuelto y cuántas de ellas son nuevas.
    Devuelve (total_devueltas, nuevas_respecto_csv, ts_referencia, origen_ts).
    """
    clave = (
        getattr(steam, "STEAM_API_KEY_DEFECTO", "")
        or os.getenv("STEAM_API_KEY")
        or ""
    ).strip()

    leer_ts_fn = getattr(steam, "_leer_ultima_fecha_ts", None)
    obtener_fn = getattr(steam, "_obtener_apps_incrementales", None)

    if callable(leer_ts_fn):
        try:
            res_ts = leer_ts_fn(RUTA_STEAM)
            if isinstance(res_ts, tuple) and len(res_ts) == 2:
                ts_ref, origen_ts = res_ts[0], str(res_ts[1])
            else:
                ts_ref, origen_ts = res_ts, "fecha previa"
        except TypeError:
            ts_ref = leer_ts_fn()
            origen_ts = "estado previo"
    else:
        ts_ref = int(RUTA_STEAM.stat().st_mtime) if RUTA_STEAM.exists() else None
        origen_ts = f"fecha del CSV ({RUTA_STEAM.name})" if ts_ref is not None else "sin fecha previa"

    if ts_ref is not None:
        fecha_legible = datetime.fromtimestamp(int(ts_ref), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        print(f"[Steam] Fecha de referencia para GetAppList ({origen_ts}): {fecha_legible} (ts={int(ts_ref)})")
    else:
        print("[Steam] Sin fecha de referencia previa: GetAppList consultará sin filtro de fecha.")

    if not clave or not callable(obtener_fn):
        print("[Steam] No se pudo consultar GetAppList previamente (falta API key o función).")
        return 0, 0, int(ts_ref) if ts_ref is not None else None, origen_ts

    session = requests.Session()
    headers = getattr(steam, "HEADERS", None)
    if isinstance(headers, dict):
        session.headers.update(headers)

    apps_map = obtener_fn(
        session=session,
        api_key=clave,
        if_modified_since=int(ts_ref) if ts_ref is not None else None,
        solo_juegos=solo_juegos,
    ) or {}

    total_devueltas = len(apps_map)
    nuevas_count = sum(1 for aid in apps_map.keys() if str(aid).strip() not in ids_existentes_steam)
    existentes_en_lote = total_devueltas - nuevas_count

    print(
        f"[Steam] GetAppList devolvió {total_devueltas} apps desde la fecha del CSV "
        f"({nuevas_count} nuevas | {existentes_en_lote} ya presentes en df_steam.csv) "
        f"antes de lanzar appdetails."
    )
    return total_devueltas, nuevas_count, int(ts_ref) if ts_ref is not None else None, origen_ts


def ejecutar_carga_steam() -> None:
    t_inicio_total = time.perf_counter()
    print("==========================================")
    print("      INICIANDO CARGA DE STEAM (STEAM)    ")
    print("==========================================")

    # 1. Foto previa del catálogo de Steam
    snap_steam_antes = _cargar_snapshot(RUTA_STEAM, ["id_steam"])
    ids_steam_previos = {clave[0] for clave in snap_steam_antes.keys() if clave and clave[0]}

    # 2. Descarga de Steam: limpiar cola pendiente, comprobar GetAppList y ejecutar descarga
    estado_steam = "OK"
    error_steam: str | None = None
    print("\n>>> Ejecutando descarga de Steam (steam.py)...")
    try:
        pendientes_limpiados = _limpiar_cola_pendientes_steam()
        print(f"[Steam] Cola pendiente limpiada automáticamente ({pendientes_limpiados} pendientes anteriores eliminados).")

        _inspeccionar_getapplist_desde_csv(
            ids_existentes_steam=ids_steam_previos,
            solo_juegos=True,
        )

        steam.descargar_df_steam()
    except KeyboardInterrupt:
        estado_steam = "INTERRUMPIDO"
        error_steam = "Interrupción manual del usuario (KeyboardInterrupt)"
        print(f"\n[AVISO] {error_steam} durante Steam.")
    except Exception as exc:
        estado_steam = "ERROR"
        error_steam = f"{type(exc).__name__}: {exc}"
        print(f"\n[ERROR] Fallo en descarga de Steam ({error_steam}).")

    # 3. Comparativa antes/después contra df_steam.csv y exportación de novedades
    stats_steam, df_nuevos_steam = _calcular_diff_catalogo(snap_steam_antes, RUTA_STEAM, ["id_steam"])
    ruta_nuevos = _guardar_nuevos_csv(df_nuevos_steam, prefijo="steam", carpeta_data=CARPETA_DATA)
    duracion_total = _formatear_duracion(time.perf_counter() - t_inicio_total)

    # 4. Informe final de carga_steam.py
    print("\n==========================================")
    print("   INFORME FINAL DE CARGA (carga_steam.py) ")
    print("==========================================")
    print(f"Tiempo total invertido: {duracion_total}")
    print(f"Estado ejecución Steam: {estado_steam}" + (f" ({error_steam})" if error_steam else ""))

    print("\n--- STEAM (df_steam.csv) ---")
    print(f"Total juegos existentes: {stats_steam['totales']} (previos: {stats_steam['previos']})")
    print(f"Juegos nuevos          : {stats_steam['nuevos']}")
    print(f"Juegos actualizados    : {stats_steam['actualizados']}")
    if ruta_nuevos is not None:
        print(f"CSV juegos nuevos      : {ruta_nuevos}")
    print("==========================================")


if __name__ == "__main__":
    ejecutar_carga_steam()