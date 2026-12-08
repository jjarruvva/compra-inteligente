from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
import pandas as pd
import requests

BASE_DIR = Path(__file__).resolve().parent.parent
RUTA_DF_STEAM = BASE_DIR / "data" / "df_steam.csv"
RUTA_ESTADO_STEAM = BASE_DIR / "data" / "steam_estado.json"
RUTA_COLA_PENDIENTES = BASE_DIR / "data" / "steam_cola_pendientes.json"
STEAM_API_KEY_DEFECTO = "F2F86F4A33E68B7FEDF65EB0F6FBABBC"
MARGEN_SEGURIDAD_MODIFICACION_SEG = 600

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

MESES_NOMBRE_A_NUM = {
    "ene": 1,
    "enero": 1,
    "jan": 1,
    "january": 1,
    "feb": 2,
    "febrero": 2,
    "february": 2,
    "mar": 3,
    "marzo": 3,
    "march": 3,
    "abr": 4,
    "abril": 4,
    "apr": 4,
    "april": 4,
    "may": 5,
    "mayo": 5,
    "jun": 6,
    "junio": 6,
    "june": 6,
    "jul": 7,
    "julio": 7,
    "july": 7,
    "ago": 8,
    "agosto": 8,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "septiembre": 9,
    "setiembre": 9,
    "september": 9,
    "oct": 10,
    "octubre": 10,
    "october": 10,
    "nov": 11,
    "noviembre": 11,
    "november": 11,
    "dic": 12,
    "diciembre": 12,
    "dec": 12,
    "december": 12,
}


def _formatear_fecha_lanzamiento(valor: object) -> str | None:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    texto = str(valor).strip()
    if not texto or texto.lower() in {"coming soon", "pronto", "to be announced"}:
        return texto or None
    dt = pd.to_datetime(texto, errors="coerce", utc=True)
    if pd.notna(dt):
        return dt.strftime("%Y-%m-%d")
    return texto


def _extraer_anio_lanzamiento(valor: object) -> int | None:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    if isinstance(valor, (int, float)):
        anio = int(valor)
        return anio if 1970 <= anio <= 2035 else None
    texto = str(valor).strip()
    if not texto:
        return None
    dt = pd.to_datetime(texto, errors="coerce", utc=True)
    if pd.notna(dt):
        anio = int(dt.year)
        if 1970 <= anio <= 2035:
            return anio
    m_anio = re.search(r"\b(19\d{2}|20\d{2})\b", texto)
    if m_anio:
        anio = int(m_anio.group(1))
        if 1970 <= anio <= 2035:
            return anio
    return None


def _extraer_fecha_lanzamiento(valor: object) -> date | None:
    """Extrae una fecha exacta (date) cuando la cadena incluye día, mes y año."""
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    texto = str(valor).strip()
    if not texto:
        return None

    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", texto)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            return None

    m_dmy = re.search(r"\b(\d{1,2})\s+([a-záéíóú]+)\s+(\d{4})\b", texto.lower())
    if m_dmy:
        dia = int(m_dmy.group(1))
        mes = MESES_NOMBRE_A_NUM.get(m_dmy.group(2))
        anio = int(m_dmy.group(3))
        if mes:
            try:
                return date(anio, mes, dia)
            except ValueError:
                return None

    return None


def _fecha_actual(referencia: date | None = None) -> date:
    """Devuelve la fecha del día actual."""
    return referencia or datetime.now().date()


def _formatear_duracion(segundos: float) -> str:
    total_seg = max(0, int(round(segundos)))
    horas, resto = divmod(total_seg, 3600)
    minutos, segs = divmod(resto, 60)
    if horas > 0:
        return f"{horas}h {minutos}m {segs}s"
    if minutos > 0:
        return f"{minutos}m {segs}s"
    return f"{segs}s"


def _normalizar_valor_comparacion(val: object) -> str:
    if val is None or pd.isna(val):
        return ""
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:.4f}".rstrip("0").rstrip(".")
    return str(val).strip()


def _construir_snapshot_steam(df: pd.DataFrame) -> dict[int, dict[str, str]]:
    if df is None or df.empty or "id_steam" not in df.columns:
        return {}
    snap: dict[int, dict[str, str]] = {}
    cols_comparar = [c for c in df.columns if c != "id_steam"]
    for _, row in df.iterrows():
        aid_num = pd.to_numeric(row.get("id_steam"), errors="coerce")
        if pd.isna(aid_num):
            continue
        aid_int = int(aid_num)
        snap[aid_int] = {c: _normalizar_valor_comparacion(row.get(c)) for c in cols_comparar}
    return snap


def _leer_estado_steam() -> dict:
    if not RUTA_ESTADO_STEAM.exists():
        return {}
    try:
        datos = json.loads(RUTA_ESTADO_STEAM.read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except Exception:
        return {}


def _leer_timestamp_csv(ruta_csv: Path) -> int | None:
    """
    Obtiene un timestamp UNIX de referencia a partir del CSV existente.
    Prioriza columnas de fecha/actualización si existieran; si no, usa la fecha
    de última modificación en disco del archivo CSV.
    """
    if not ruta_csv.exists():
        return None
    try:
        df = pd.read_csv(ruta_csv, low_memory=False)
        for col in ("fecha_actualizacion", "ultima_actualizacion", "actualizado_en", "timestamp"):
            if col in df.columns and not df[col].dropna().empty:
                serie_num = pd.to_numeric(df[col], errors="coerce").dropna()
                if not serie_num.empty:
                    val = int(serie_num.max())
                    if val > 1_000_000_000:
                        return val
                serie_dt = pd.to_datetime(df[col], errors="coerce", utc=True).dropna()
                if not serie_dt.empty:
                    return int(serie_dt.max().timestamp())
    except Exception:
        pass

    try:
        return int(ruta_csv.stat().st_mtime)
    except Exception:
        return None


def _leer_ultima_fecha_ts(ruta_csv: Path = RUTA_DF_STEAM) -> tuple[int | None, str]:
    """
    Devuelve (timestamp_unix, origen) priorizando steam_estado.json y cayendo en
    la fecha del CSV previo si el archivo de estado no existe o no tiene timestamp.
    """
    datos = _leer_estado_steam()
    ts = datos.get("ultima_actualizacion_ts")
    try:
        if ts is not None and int(ts) > 0:
            return int(ts), "steam_estado.json"
    except Exception:
        pass

    ts_csv = _leer_timestamp_csv(ruta_csv)
    if ts_csv is not None and ts_csv > 0:
        return ts_csv, f"fecha del CSV ({ruta_csv.name})"

    return None, "sin fecha previa"


def _guardar_estado_steam(
    ts: int,
    ultima_descarga_ok: bool,
    pendientes_restantes: int,
) -> None:
    RUTA_ESTADO_STEAM.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ultima_actualizacion_ts": int(ts),
        "ultima_actualizacion_iso": datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat(),
        "ultima_descarga_ok": bool(ultima_descarga_ok),
        "pendientes_restantes": int(pendientes_restantes),
    }
    RUTA_ESTADO_STEAM.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _cargar_cola_pendientes() -> dict[int, str]:
    """Carga los appids pendientes de una ejecución previa interrumpida o incompleta."""
    if not RUTA_COLA_PENDIENTES.exists():
        return {}
    try:
        datos = json.loads(RUTA_COLA_PENDIENTES.read_text(encoding="utf-8"))
        items = datos.get("pendientes") or {}
        return {int(k): str(v) for k, v in items.items()}
    except Exception:
        return {}


def _guardar_cola_pendientes(pendientes_map: dict[int, str]) -> None:
    RUTA_COLA_PENDIENTES.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "total_pendientes": len(pendientes_map),
        "actualizado_iso": datetime.now(timezone.utc).isoformat(),
        "pendientes": {str(k): v for k, v in pendientes_map.items()},
    }
    RUTA_COLA_PENDIENTES.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def _obtener_apps_incrementales(
    session: requests.Session,
    api_key: str,
    if_modified_since: int | None = None,
    solo_juegos: bool = True,
) -> dict[int, str]:
    apps_map: dict[int, str] = {}
    last_appid = 0
    url = "https://api.steampowered.com/IStoreService/GetAppList/v1/"

    while True:
        params = {
            "key": api_key,
            "max_results": 50000,
            "last_appid": last_appid,
        }
        if if_modified_since is not None:
            params["if_modified_since"] = max(0, int(if_modified_since) - MARGEN_SEGURIDAD_MODIFICACION_SEG)
        if solo_juegos:
            params["include_games"] = 1
            params["include_dlc"] = 0
            params["include_software"] = 0
            params["include_videos"] = 0
            params["include_hardware"] = 0

        try:
            resp = session.get(url, params=params, timeout=30)
            if not resp.ok:
                print(f"   [Steam] IStoreService devolvió HTTP {resp.status_code}")
                break

            data = (resp.json() or {}).get("response") or {}
            lote = data.get("apps") or []
            if not lote:
                break

            max_id_lote = last_appid
            for item in lote:
                aid = item.get("appid")
                nom = str(item.get("name") or "").strip()
                if aid:
                    aid_int = int(aid)
                    if aid_int > max_id_lote:
                        max_id_lote = aid_int
                    if nom and aid_int not in apps_map:
                        apps_map[aid_int] = nom

            print(
                f"   [Steam] Página ({len(lote)} items) | "
                f"Acumulados con nombre: {len(apps_map)} | último appid: {max_id_lote}"
            )

            if not data.get("have_more_results") or max_id_lote <= last_appid:
                break
            last_appid = max_id_lote
            time.sleep(0.15)
        except Exception as exc:
            print(f"   [Steam] Error en IStoreService: {exc}")
            break

    return apps_map


def _peticion_appdetails_combinada(
    session: requests.Session,
    appid: int,
    cc: str = "es",
    incluir_fecha: bool = True,
    pausa: float = 0.5,
    max_reintentos: int = 5,
    pausa_actual: float | None = None,
    consecutivos_429_previos: int = 0,
    sin_429_consecutivos_previos: int = 0,
    paso_pausa: float = 0.5,
    pausa_minima: float = 0.5,
    apps_sin_429_para_reducir: int = 20,
) -> tuple[bool, dict | None, float, int, int]:
    url = "https://store.steampowered.com/api/appdetails"
    params = {
        "appids": str(appid),
        "cc": cc,
        "l": "spanish",
        "filters": "price_overview,release_date,genres" if incluir_fecha else "price_overview,genres",
    }

    pausa_item = float(pausa if pausa_actual is None else pausa_actual)
    pausa_item = max(pausa_minima, pausa_item)
    consec_429 = int(consecutivos_429_previos)
    sin_429 = int(sin_429_consecutivos_previos)
    hubo_429_en_este_appid = False

    for intento in range(max_reintentos):
        try:
            resp = session.get(url, params=params, timeout=20)
            if resp.status_code == 429:
                hubo_429_en_este_appid = True
                sin_429 = 0
                consec_429 += 1
                if consec_429 >= 2:
                    pausa_item = max(pausa_minima, round(pausa_item + paso_pausa, 4))
                    print(
                        f"   [Steam] Dos 429 consecutivos: aumentando pausa por ítem a {pausa_item:.2f}s."
                    )
                espera = min(120, 10 * (2 ** intento))
                print(
                    f"   [Steam] Rate limit (429) en appid={appid} "
                    f"(intento {intento + 1}/{max_reintentos}). Esperando {espera}s..."
                )
                time.sleep(espera)
                continue

            if resp.status_code >= 500:
                espera = min(30, 3 * (intento + 1))
                time.sleep(espera)
                continue

            if not resp.ok:
                if not hubo_429_en_este_appid:
                    consec_429 = 0
                    sin_429 += 1
                    if sin_429 >= apps_sin_429_para_reducir:
                        pausa_item = max(pausa_minima, round(pausa_item - paso_pausa, 4))
                        sin_429 = 0
                if pausa_item > 0:
                    time.sleep(pausa_item)
                return False, None, pausa_item, consec_429, sin_429

            payload = resp.json() or {}
            info = payload.get(str(appid))
            if not hubo_429_en_este_appid:
                consec_429 = 0
                sin_429 += 1
                if sin_429 >= apps_sin_429_para_reducir:
                    pausa_item = max(pausa_minima, round(pausa_item - paso_pausa, 4))
                    sin_429 = 0
            if pausa_item > 0:
                time.sleep(pausa_item)

            if not isinstance(info, dict):
                return False, None, pausa_item, consec_429, sin_429

            if not info.get("success"):
                return True, None, pausa_item, consec_429, sin_429

            data = info.get("data")
            return True, data if isinstance(data, dict) else None, pausa_item, consec_429, sin_429
        except requests.RequestException:
            espera = min(30, 2 * (intento + 1))
            time.sleep(espera)
        except Exception:
            if pausa_item > 0:
                time.sleep(pausa_item)

    if not hubo_429_en_este_appid:
        consec_429 = 0
        sin_429 += 1
        if sin_429 >= apps_sin_429_para_reducir:
            pausa_item = max(pausa_minima, round(pausa_item - paso_pausa, 4))
            sin_429 = 0
    return False, None, pausa_item, consec_429, sin_429


def _construir_registro_app(appid: int, titulo: str, data: dict | None, incluir_fecha: bool) -> dict:
    price = data.get("price_overview") if isinstance(data, dict) else None
    if isinstance(price, dict):
        p_base = round(float(price.get("initial", 0)) / 100.0, 2)
        p_act = round(float(price.get("final", 0)) / 100.0, 2)
        dto = int(price.get("discount_percent", 0))
        moneda = price.get("currency", "EUR")
    else:
        p_base = 0.0
        p_act = 0.0
        dto = 0
        moneda = "EUR"

    fecha_lan = None
    anio_lan = None
    if incluir_fecha and isinstance(data, dict):
        release_info = data.get("release_date")
        fecha_raw = release_info.get("date") if isinstance(release_info, dict) else None
        fecha_lan = _formatear_fecha_lanzamiento(fecha_raw)
        anio_lan = _extraer_anio_lanzamiento(fecha_raw)

    generos_lista: list[str] = []
    if isinstance(data, dict) and isinstance(data.get("genres"), list):
        for g in data["genres"]:
            if isinstance(g, dict):
                desc = str(g.get("description") or "").strip()
                if desc and desc not in generos_lista:
                    generos_lista.append(desc)
    genero_steam = ", ".join(generos_lista) if generos_lista else None

    return {
        "id_steam": appid,
        "titulo": titulo,
        "plataforma": "Steam",
        "genero_steam": genero_steam,
        "precio_lanzamiento": p_base,
        "precio_actual": p_act,
        "descuento_pct": dto,
        "moneda": moneda,
        "fecha_lanzamiento": fecha_lan,
        "anio_lanzamiento": anio_lan,
    }


def consultar_precios_lote_steam(
    session: requests.Session,
    lote_apps: list[dict],
    cc: str = "es",
    incluir_fecha: bool = True,
    pausa_item: float = 0.5,
    consecutivos_429: int = 0,
    sin_429_consecutivos: int = 0,
    max_workers: int = 4,
) -> tuple[list[dict], set[int], float, int, int]:
    pausa_actual = float(pausa_item)
    c_429 = int(consecutivos_429)
    s_429 = int(sin_429_consecutivos)

    if not lote_apps:
        return [], set(), pausa_actual, c_429, s_429

    resultados: list[dict] = []
    completados: set[int] = set()
    lock = threading.Lock()
    rate_limit_freno = threading.Event()

    def _worker(app: dict) -> None:
        nonlocal pausa_actual, c_429, s_429
        if rate_limit_freno.is_set():
            time.sleep(1.5)
        appid = int(app["id_steam"])
        titulo = str(app.get("titulo") or "")

        with lock:
            p_local = pausa_actual
            c_local = c_429
            s_local = s_429

        ok, data, p_nueva, c_nueva, s_nueva = _peticion_appdetails_combinada(
            session=session,
            appid=appid,
            cc=cc,
            incluir_fecha=incluir_fecha,
            pausa=p_local,
            pausa_actual=p_local,
            consecutivos_429_previos=c_local,
            sin_429_consecutivos_previos=s_local,
        )

        with lock:
            if p_nueva > pausa_actual:
                pausa_actual = p_nueva
                rate_limit_freno.set()
            elif p_nueva < pausa_actual:
                pausa_actual = p_nueva
                if pausa_actual <= 0.5:
                    rate_limit_freno.clear()
            c_429 = c_nueva
            s_429 = s_nueva
            if ok:
                completados.add(appid)
                resultados.append(_construir_registro_app(appid, titulo, data, incluir_fecha))

    workers = max(1, min(int(max_workers), len(lote_apps)))
    if workers == 1:
        for app in lote_apps:
            _worker(app)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_worker, app) for app in lote_apps]
            for fut in as_completed(futures):
                fut.result()

    return resultados, completados, pausa_actual, c_429, s_429


def _combinar_steam(df_base: pd.DataFrame, df_actualizaciones: pd.DataFrame) -> pd.DataFrame:
    if df_base is None or df_base.empty:
        return df_actualizaciones.copy() if df_actualizaciones is not None else pd.DataFrame()
    if df_actualizaciones is None or df_actualizaciones.empty:
        return df_base.copy()

    base = df_base.copy()
    act = df_actualizaciones.copy()
    base["id_steam"] = pd.to_numeric(base["id_steam"], errors="coerce")
    act["id_steam"] = pd.to_numeric(act["id_steam"], errors="coerce")
    base = base.dropna(subset=["id_steam"]).copy()
    act = act.dropna(subset=["id_steam"]).copy()
    base["id_steam"] = base["id_steam"].astype(int)
    act["id_steam"] = act["id_steam"].astype(int)

    for col in ("genero_steam", "fecha_lanzamiento", "anio_lanzamiento"):
        if col not in base.columns:
            base[col] = pd.NA
        if col not in act.columns:
            act[col] = pd.NA

    base_idx = base.drop_duplicates(subset=["id_steam"], keep="last").set_index("id_steam")
    act_idx = act.drop_duplicates(subset=["id_steam"], keep="last").set_index("id_steam")

    comunes = base_idx.index.intersection(act_idx.index)
    for col in ("genero_steam", "fecha_lanzamiento", "anio_lanzamiento"):
        nulos_en_act = act_idx.loc[comunes, col].isna() | (act_idx.loc[comunes, col].astype(str).str.strip() == "")
        ids_a_preservar = comunes[nulos_en_act]
        if len(ids_a_preservar) > 0:
            act_idx.loc[ids_a_preservar, col] = base_idx.loc[ids_a_preservar, col]

    for col_precio in ("precio_lanzamiento", "precio_actual"):
        if col_precio in base_idx.columns and col_precio in act_idx.columns:
            cero_en_act = pd.to_numeric(act_idx.loc[comunes, col_precio], errors="coerce").fillna(0.0) == 0.0
            positivo_en_base = pd.to_numeric(base_idx.loc[comunes, col_precio], errors="coerce").fillna(0.0) > 0.0
            ids_precio = comunes[cero_en_act & positivo_en_base]
            if len(ids_precio) > 0:
                act_idx.loc[ids_precio, col_precio] = base_idx.loc[ids_precio, col_precio]

    sin_modificar = base_idx.drop(index=comunes, errors="ignore")
    combinado = pd.concat([sin_modificar, act_idx], axis=0).reset_index()
    return combinado.drop_duplicates(subset=["id_steam"], keep="last").reset_index(drop=True)


def descargar_df_steam(
    api_key: str = STEAM_API_KEY_DEFECTO,
    forzar_completa: bool = False,
    solo_juegos: bool = True,
    refrescar_existentes: bool = False,
    actualizar_dia_actual: bool = True,
    tamano_lote: int = 50,
    pausa_segundos: float = 0.25,
    pausa_item: float = 0.5,
    guardar_cada_lotes: int = 4,
    incluir_fecha: bool = True,
    max_apps: int | None = None,
    priorizar_recientes: bool = True,
    max_workers: int = 4,
) -> pd.DataFrame:
    clave = (api_key or os.getenv("STEAM_API_KEY") or "").strip()
    if not clave:
        print("-> [Steam] Falta STEAM_API_KEY.")
        return pd.DataFrame()

    ts_inicio_consulta = int(time.time())
    t_inicio_perf = time.perf_counter()
    estado_previo = _leer_estado_steam()
    ultima_ts, origen_ts = (None, "forzar_completa") if forzar_completa else _leer_ultima_fecha_ts(RUTA_DF_STEAM)

    df_existente = pd.DataFrame()
    if RUTA_DF_STEAM.exists():
        try:
            df_existente = pd.read_csv(RUTA_DF_STEAM, low_memory=False)
        except Exception:
            df_existente = pd.DataFrame()

    snap_previo_existentes = _construir_snapshot_steam(df_existente)
    ids_previos_existentes = set(snap_previo_existentes.keys())
    ids_modificados_sesion: set[int] = set()
    ids_nuevos_sesion: set[int] = set()

    pendientes_map = {} if forzar_completa else _cargar_cola_pendientes()
    hay_pendientes_previos = len(pendientes_map) > 0
    if hay_pendientes_previos:
        print(f"-> [Steam] Reanudando {len(pendientes_map)} apps pendientes de ejecución anterior.")

    ultima_descarga_ok_previa = bool(estado_previo.get("ultima_descarga_ok", False))
    if ultima_ts is not None and not df_existente.empty and (ultima_descarga_ok_previa or not hay_pendientes_previos):
        fecha_legible = datetime.fromtimestamp(ultima_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        print(
            f"-> [Steam] Modo incremental ({origen_ts}): solo modificaciones/novedades desde "
            f"{fecha_legible} (ts={ultima_ts}, margen={MARGEN_SEGURIDAD_MODIFICACION_SEG}s)."
        )
    elif hay_pendientes_previos and not forzar_completa:
        print("-> [Steam] Descarga incremental previa pendiente de completarse: priorizando cola pendiente.")
    else:
        ultima_ts = None
        print("-> [Steam] Modo descarga completa (sin fecha previa ni CSV).")

    session = requests.Session()
    session.headers.update(HEADERS)
    adapter = requests.adapters.HTTPAdapter(pool_connections=max_workers * 2, pool_maxsize=max_workers * 2)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    if forzar_completa or not hay_pendientes_previos:
        nuevas_apps_map = _obtener_apps_incrementales(
            session=session,
            api_key=clave,
            if_modified_since=ultima_ts,
            solo_juegos=solo_juegos,
        )
        pendientes_map.update(nuevas_apps_map)

    if not df_existente.empty and "id_steam" in df_existente.columns:
        ids_exist = pd.to_numeric(df_existente["id_steam"], errors="coerce").dropna().astype(int)
        titulos_exist = (
            df_existente.assign(_id_steam_num=ids_exist)
            .dropna(subset=["_id_steam_num"])
            .assign(_id_steam_int=lambda d: d["_id_steam_num"].astype(int))
            .set_index("_id_steam_int")["titulo"]
            .fillna("")
            .astype(str)
            .to_dict()
            if "titulo" in df_existente.columns
            else {}
        )

        if refrescar_existentes:
            for aid_int in ids_exist.tolist():
                if aid_int not in pendientes_map:
                    pendientes_map[aid_int] = titulos_exist.get(aid_int, "")
        elif actualizar_dia_actual and "fecha_lanzamiento" in df_existente.columns:
            hoy = _fecha_actual()
            mascara_hoy = df_existente["fecha_lanzamiento"].apply(
                lambda val: _extraer_fecha_lanzamiento(val) == hoy
            )
            ids_hoy = (
                pd.to_numeric(df_existente.loc[mascara_hoy, "id_steam"], errors="coerce")
                .dropna()
                .astype(int)
                .tolist()
            )
            agregados_hoy = 0
            for aid_int in ids_hoy:
                if aid_int not in pendientes_map:
                    pendientes_map[aid_int] = titulos_exist.get(aid_int, "")
                    agregados_hoy += 1
            print(
                f"-> [Steam] Lanzamientos del día actual ({hoy}): "
                f"{agregados_hoy} apps existentes añadidas a revisión."
            )

    _guardar_cola_pendientes(pendientes_map)

    apps = [{"id_steam": k, "titulo": v} for k, v in pendientes_map.items()]
    if priorizar_recientes and apps:
        apps = sorted(apps, key=lambda x: int(x["id_steam"]), reverse=True)
    if max_apps is not None and max_apps > 0:
        apps = apps[:max_apps]

    total_apps = len(apps)
    print(f"-> [Steam] Apps modificadas/nuevas a consultar en esta ejecución: {total_apps}")

    df_steam = df_existente.copy()
    interrumpido = False
    total_guardados_sesion = 0
    pausa_item_actual = float(pausa_item)
    consecutivos_429_actual = 0
    sin_429_consecutivos_actual = 0
    buffer_filas: list[dict] = []
    lotes_sin_guardar = 0

    def _volcar_buffer(forzar: bool = False) -> None:
        nonlocal df_steam, df_existente, buffer_filas, lotes_sin_guardar
        if not forzar and lotes_sin_guardar < max(1, int(guardar_cada_lotes)):
            return
        if buffer_filas:
            df_lote_comb = pd.DataFrame(buffer_filas)
            ids_lote = [
                int(x)
                for x in pd.to_numeric(df_lote_comb.get("id_steam"), errors="coerce").dropna().astype(int)
            ]
            ids_candidatos_existentes = {aid for aid in ids_lote if aid in ids_previos_existentes}
            ids_nuevos_lote = {aid for aid in ids_lote if aid not in ids_previos_existentes}

            df_steam = _combinar_steam(df_steam, df_lote_comb)
            if ids_candidatos_existentes and "id_steam" in df_steam.columns:
                df_post_idx = df_steam.drop_duplicates(subset=["id_steam"], keep="last").set_index("id_steam")
                for aid in ids_candidatos_existentes:
                    if aid not in df_post_idx.index:
                        continue
                    fila_post = df_post_idx.loc[aid]
                    campos_antes = snap_previo_existentes.get(aid, {})
                    cols_chk = set(campos_antes.keys()) | set(df_post_idx.columns)
                    if any(
                        campos_antes.get(c, "") != _normalizar_valor_comparacion(fila_post.get(c))
                        for c in cols_chk
                    ):
                        ids_modificados_sesion.add(aid)

            if ids_nuevos_lote and "id_steam" in df_steam.columns:
                ids_en_df_post = {
                    int(x)
                    for x in pd.to_numeric(df_steam["id_steam"], errors="coerce").dropna().astype(int)
                }
                ids_nuevos_sesion.update(aid for aid in ids_nuevos_lote if aid in ids_en_df_post)

            df_existente = df_steam
            buffer_filas = []
            RUTA_DF_STEAM.parent.mkdir(parents=True, exist_ok=True)
            df_steam.to_csv(RUTA_DF_STEAM, index=False, encoding="utf-8")
        _guardar_cola_pendientes(pendientes_map)
        lotes_sin_guardar = 0

    try:
        if total_apps > 0:
            total_lotes = (total_apps + tamano_lote - 1) // tamano_lote
            for num_lote, inicio in enumerate(range(0, total_apps, tamano_lote), start=1):
                lote = apps[inicio : inicio + tamano_lote]
                filas_lote, completados_lote, pausa_item_actual, consecutivos_429_actual, sin_429_consecutivos_actual = consultar_precios_lote_steam(
                    session=session,
                    lote_apps=lote,
                    cc="es",
                    incluir_fecha=incluir_fecha,
                    pausa_item=pausa_item_actual,
                    consecutivos_429=consecutivos_429_actual,
                    sin_429_consecutivos=sin_429_consecutivos_actual,
                    max_workers=max_workers,
                )

                for aid in completados_lote:
                    pendientes_map.pop(aid, None)

                if filas_lote:
                    buffer_filas.extend(filas_lote)
                    total_guardados_sesion += len(filas_lote)
                lotes_sin_guardar += 1

                if num_lote == 1 or num_lote % 2 == 0 or num_lote == total_lotes:
                    print(
                        f"   [Lote {num_lote}/{total_lotes}] "
                        f"Procesados: {min(inicio + tamano_lote, total_apps)}/{total_apps} | "
                        f"En lote: {len(filas_lote)} | "
                        f"Pendientes en cola: {len(pendientes_map)}"
                    )

                _volcar_buffer(forzar=False)

                if pausa_segundos > 0 and num_lote < total_lotes:
                    time.sleep(pausa_segundos)
    except KeyboardInterrupt:
        interrumpido = True
        print("\n   [Steam] Ejecución interrumpida por el usuario. Guardando progreso y cola de pendientes...")
    finally:
        _volcar_buffer(forzar=True)
        session.close()

    descarga_completa_ok = (not interrumpido) and (len(pendientes_map) == 0)

    if descarga_completa_ok:
        _guardar_estado_steam(
            ts=ts_inicio_consulta,
            ultima_descarga_ok=True,
            pendientes_restantes=0,
        )
        print("-> [Steam] Actualización incremental completada al 100%. Marca de tiempo actualizada.")
    else:
        ts_a_conservar = ultima_ts if ultima_ts is not None else ts_inicio_consulta
        _guardar_estado_steam(
            ts=ts_a_conservar,
            ultima_descarga_ok=False,
            pendientes_restantes=len(pendientes_map),
        )
        print(
            f"-> [Steam] Quedan {len(pendientes_map)} apps en {RUTA_COLA_PENDIENTES}. "
            "Se reanudarán automáticamente en la próxima ejecución sin perder modificaciones."
        )

    duracion_str = _formatear_duracion(time.perf_counter() - t_inicio_perf)
    print("\n--- RESUMEN df_steam ---")
    print(f"Tiempo invertido: {duracion_str}")
    print(f"Registros actualizados/añadidos en esta sesión: {total_guardados_sesion}")
    print(f"Registros existentes actualizados: {len(ids_modificados_sesion)}")
    print(f"Registros nuevos incorporados: {len(ids_nuevos_sesion)}")
    print(f"Filas totales en df_steam: {len(df_steam)}")
    if not df_steam.empty:
        print(f"Columnas: {list(df_steam.columns)}")
        ids_num = pd.to_numeric(df_steam["id_steam"], errors="coerce") if "id_steam" in df_steam.columns else pd.Series(dtype="float64")

        print("\nTITULOS EXISTENTES ACTUALIZADOS")
        if ids_modificados_sesion and not ids_num.empty:
            df_actualizados = df_steam[ids_num.isin(ids_modificados_sesion)].copy()
            print(df_actualizados.to_string(index=False))
        else:
            print("No se han actualizado registros existentes en esta sesión.")

        print("\nTITULOS NUEVOS INCORPORADOS")
        if ids_nuevos_sesion and not ids_num.empty:
            df_nuevos = df_steam[ids_num.isin(ids_nuevos_sesion)].copy()
            print(df_nuevos.to_string(index=False))
        else:
            print("No se han incorporado registros nuevos en esta sesión.")
    print(f"-> Guardado en: {RUTA_DF_STEAM}")
    return df_steam


if __name__ == "__main__":
    descargar_df_steam(
        forzar_completa=False,
        solo_juegos=True,
        refrescar_existentes=False,
        actualizar_dia_actual=True,
        incluir_fecha=True,
        priorizar_recientes=True,
    )