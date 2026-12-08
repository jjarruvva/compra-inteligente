from datetime import datetime
from pathlib import Path
import base64
import html
import math
import re
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

from stats import RUTA_DF_TOTAL, render_estadisticas_globales

RAWG_API_KEY = "9b76070505d8443f87525f05232d4951"
RAWG_BASE_URL = "https://api.rawg.io/api"
BASE_DIR = Path(__file__).resolve().parent.parent
RUTA_INFORME_PDF = BASE_DIR / "data" / "informe_estadisticas_globales.pdf"
CARPETA_DATA = BASE_DIR / "data"
RUTA_CARATULA = Path(__file__).resolve().parent / "caratula.jpg"

MENSAJE_ERROR_PLATAFORMA = "Al menos se ha de seleccionar una plataforma"
MENSAJE_ERROR_CHECK_O_GENERO = (
    'Los filtros no están configurados correctamente: si no se selecciona al menos un género, '
    'se ha de chequear "en oferta" o bien "próximamente" o incluso ambos'
)

PLATAFORMAS_DISPONIBLES = ["Steam", "Epic"]
PLATAFORMAS_DEFECTO = list(PLATAFORMAS_DISPONIBLES)
RANGO_DESCUENTO_DEFECTO = (0, 100)
RANGO_ACTUAL_DEFECTO = (0, 1999)
RANGO_ANIO_DEFECTO = (1990, 2100)
TAMANO_PAGINA = 50
ANCHO_SIDEBAR_PX = 430

COLUMNAS_PRESENTADAS = [
    "titulo_norm",
    "plataforma",
    "genero",
    "precio_lanzamiento",
    "precio_actual",
    "descuento_pct",
    "fecha_lanzamiento",
    "anio_lanzamiento",
]

COLUMNAS_ORDEN = [
    ("titulo_norm", "Título"),
    ("plataforma", "Plataforma"),
    ("genero", "Género"),
    ("precio_lanzamiento", "Precio lanz."),
    ("precio_actual", "Precio actual"),
    ("descuento_pct", "Descuento"),
    ("fecha_lanzamiento", "Fecha"),
    ("anio_lanzamiento", "Año"),
]

ANCHO_COLUMNAS_RESULTADOS = [3.2, 1.1, 2.0, 1.2, 1.2, 1.0, 1.2, 0.9]

st.set_page_config(
    page_title="Compra inteligente",
    page_icon="🎮",
    layout="wide",
    initial_sidebar_state="expanded",
)

_MESES_ES = {
    "ene": "01", "enero": "01", "jan": "01", "january": "01",
    "feb": "02", "febrero": "02", "february": "02",
    "mar": "03", "marzo": "03", "march": "03",
    "abr": "04", "abril": "04", "apr": "04", "april": "04",
    "may": "05", "mayo": "05",
    "jun": "06", "junio": "06", "june": "06",
    "jul": "07", "julio": "07", "july": "07",
    "ago": "08", "agosto": "08", "aug": "08", "august": "08",
    "sep": "09", "sept": "09", "septiembre": "09", "setiembre": "09", "september": "09",
    "oct": "10", "octubre": "10", "october": "10",
    "nov": "11", "noviembre": "11", "november": "11",
    "dic": "12", "diciembre": "12", "dec": "12", "december": "12",
}

_CARGA_LOCK = threading.Lock()
_CARGA_ESTADO: dict[str, object] = {
    "iniciada": False,
    "completada": False,
    "error": None,
    "df": None,
    "generos": ["sin genero"],
}

_CARATULA_B64_CACHE: str | None = None


def _obtener_caratula_base64(ruta: Path = RUTA_CARATULA) -> str | None:
    global _CARATULA_B64_CACHE
    if _CARATULA_B64_CACHE is not None:
        return _CARATULA_B64_CACHE
    if not ruta.exists():
        return None
    try:
        datos = ruta.read_bytes()
        _CARATULA_B64_CACHE = base64.b64encode(datos).decode("ascii")
        return _CARATULA_B64_CACHE
    except OSError:
        return None


def _obtener_vista_congelada() -> dict[str, object] | None:
    snap = st.session_state.get("vista_congelada")
    return snap if isinstance(snap, dict) else None


def _guardar_vista_congelada(
    *,
    modo: str,
    df_resultados: pd.DataFrame | None = None,
    orden_col: str | None = None,
    orden_asc: bool = True,
    pagina_actual: int = 1,
    opinion_activa: dict[str, str] | None = None,
    error_msg: str | None = None,
    modo_opiniones: bool | None = None,
) -> None:
    df_copia = df_resultados.copy() if isinstance(df_resultados, pd.DataFrame) else None
    opinion_copia = dict(opinion_activa) if isinstance(opinion_activa, dict) else None
    if modo_opiniones is None:
        snap_prev = _obtener_vista_congelada() or {}
        modo_opiniones_val = bool(snap_prev.get("modo_opiniones", False))
    else:
        modo_opiniones_val = bool(modo_opiniones)

    st.session_state["vista_congelada"] = {
        "modo": modo,
        "df_resultados": df_copia,
        "orden_col": orden_col,
        "orden_asc": bool(orden_asc),
        "pagina_actual": max(1, int(pagina_actual or 1)),
        "opinion_activa": opinion_copia,
        "error_msg": error_msg,
        "modo_opiniones": modo_opiniones_val,
    }


def _es_estado_inicial_caratula() -> bool:
    return _obtener_vista_congelada() is None


def _marcar_caratula_boton() -> None:
    st.session_state["mostrar_caratula_click"] = True


def _desactivar_modo_opiniones() -> None:
    st.session_state["modo_opiniones"] = False
    st.session_state["opinion_rawg_activa"] = None


def _hay_busqueda_activa_con_resultados() -> bool:
    snap = _obtener_vista_congelada()
    if not snap or snap.get("modo") != "resultados":
        return False
    df_snap = snap.get("df_resultados")
    return isinstance(df_snap, pd.DataFrame) and len(df_snap) > 0


def _render_vista_caratula_sola(contenedor: st.delta_generator.DeltaGenerator) -> None:
    b64_img = _obtener_caratula_base64(RUTA_CARATULA)
    if b64_img:
        contenedor.markdown(
            f"""
            <div style="
                display: flex;
                justify-content: center;
                align-items: flex-start;
                width: 100%;
                padding-top: 8px;
            ">
                <img
                    src="data:image/jpeg;base64,{b64_img}"
                    alt="Carátula Compra inteligente"
                    style="
                        width: 68%;
                        max-width: 920px;
                        height: auto;
                        border-radius: 6px;
                        display: block;
                    "
                />
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        contenedor.markdown(
            f'<p style="text-align:center;">No se encuentra: {html.escape(str(RUTA_CARATULA))}</p>',
            unsafe_allow_html=True,
        )


def _formatear_fecha_dd_mm_aaaa(valor: object) -> str:
    if valor is None or pd.isna(valor):
        return ""
    texto = str(valor).strip()
    if not texto or texto.lower() in {"nan", "nat", "none", "null"}:
        return ""

    if re.fullmatch(r"\d{2}-\d{2}-\d{4}", texto):
        return texto

    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$", texto)
    if m_iso:
        return f"{m_iso.group(3)}-{m_iso.group(2)}-{m_iso.group(1)}"

    m_barra_dmy = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", texto)
    if m_barra_dmy:
        return f"{m_barra_dmy.group(1).zfill(2)}-{m_barra_dmy.group(2).zfill(2)}-{m_barra_dmy.group(3)}"

    m_barra_ymd = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", texto)
    if m_barra_ymd:
        return f"{m_barra_ymd.group(3).zfill(2)}-{m_barra_ymd.group(2).zfill(2)}-{m_barra_ymd.group(1)}"

    texto_limpio = re.sub(r"\s+de\s+", " ", texto.lower(), flags=re.IGNORECASE)
    texto_limpio = texto_limpio.replace(",", " ").replace(".", " ")
    texto_limpio = re.sub(r"\s+", " ", texto_limpio).strip()

    m_dmy_txt = re.fullmatch(r"(\d{1,2})\s+([a-záéíóúñ]+)\s+(\d{4})", texto_limpio)
    if m_dmy_txt:
        mes = _MESES_ES.get(m_dmy_txt.group(2))
        if mes:
            return f"{m_dmy_txt.group(1).zfill(2)}-{mes}-{m_dmy_txt.group(3)}"

    m_mdy_txt = re.fullmatch(r"([a-záéíóúñ]+)\s+(\d{1,2})\s+(\d{4})", texto_limpio)
    if m_mdy_txt:
        mes = _MESES_ES.get(m_mdy_txt.group(1))
        if mes:
            return f"{m_mdy_txt.group(2).zfill(2)}-{mes}-{m_mdy_txt.group(3)}"

    return texto


def _formatear_serie_fechas_rapido(serie: pd.Series) -> pd.Series:
    resultado = serie.fillna("").astype(str).str.strip()
    resultado = resultado.where(~resultado.str.lower().isin({"nan", "nat", "none", "null"}), "")

    no_vacia = resultado != ""
    if not no_vacia.any():
        return resultado

    mask_dmy_guion = no_vacia & resultado.str.fullmatch(r"\d{2}-\d{2}-\d{4}")
    pendientes = no_vacia & (~mask_dmy_guion)

    if pendientes.any():
        m_iso = resultado.loc[pendientes].str.extract(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$")
        ok_iso = m_iso[0].notna()
        if ok_iso.any():
            idx_iso = m_iso.index[ok_iso]
            resultado.loc[idx_iso] = (
                m_iso.loc[ok_iso, 2] + "-" + m_iso.loc[ok_iso, 1] + "-" + m_iso.loc[ok_iso, 0]
            )
            pendientes.loc[idx_iso] = False

    if pendientes.any():
        m_sdmy = resultado.loc[pendientes].str.extract(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
        ok_sdmy = m_sdmy[0].notna()
        if ok_sdmy.any():
            idx_sdmy = m_sdmy.index[ok_sdmy]
            resultado.loc[idx_sdmy] = (
                m_sdmy.loc[ok_sdmy, 0].str.zfill(2)
                + "-"
                + m_sdmy.loc[ok_sdmy, 1].str.zfill(2)
                + "-"
                + m_sdmy.loc[ok_sdmy, 2]
            )
            pendientes.loc[idx_sdmy] = False

    if pendientes.any():
        m_symd = resultado.loc[pendientes].str.extract(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")
        ok_symd = m_symd[0].notna()
        if ok_symd.any():
            idx_symd = m_symd.index[ok_symd]
            resultado.loc[idx_symd] = (
                m_symd.loc[ok_symd, 2]
                + "-"
                + m_symd.loc[ok_symd, 1].str.zfill(2)
                + "-"
                + m_symd.loc[ok_symd, 0].str.zfill(2)
            )
            pendientes.loc[idx_symd] = False

    if pendientes.any():
        limpio_txt = (
            resultado.loc[pendientes]
            .str.lower()
            .str.replace(r"\s+de\s+", " ", regex=True)
            .str.replace(r"[,.]", " ", regex=True)
            .str.replace(r"\s+", " ", regex=True)
            .str.strip()
        )
        m_dmy_txt = limpio_txt.str.extract(r"^(\d{1,2})\s+([a-záéíóúñ]+)\s+(\d{4})$")
        mes_dmy = m_dmy_txt[1].map(_MESES_ES)
        ok_dmy_txt = m_dmy_txt[0].notna() & mes_dmy.notna()
        if ok_dmy_txt.any():
            idx_dmy_txt = m_dmy_txt.index[ok_dmy_txt]
            resultado.loc[idx_dmy_txt] = (
                m_dmy_txt.loc[ok_dmy_txt, 0].str.zfill(2)
                + "-"
                + mes_dmy.loc[ok_dmy_txt]
                + "-"
                + m_dmy_txt.loc[ok_dmy_txt, 2]
            )
            pendientes.loc[idx_dmy_txt] = False

    if pendientes.any():
        limpio_mdy = (
            resultado.loc[pendientes]
            .str.lower()
            .str.replace(r"[,.]", " ", regex=True)
            .str.replace(r"\s+", " ", regex=True)
            .str.strip()
        )
        m_mdy_txt = limpio_mdy.str.extract(r"^([a-záéíóúñ]+)\s+(\d{1,2})\s+(\d{4})$")
        mes_mdy = m_mdy_txt[0].map(_MESES_ES)
        ok_mdy_txt = m_mdy_txt[1].notna() & mes_mdy.notna()
        if ok_mdy_txt.any():
            idx_mdy_txt = m_mdy_txt.index[ok_mdy_txt]
            resultado.loc[idx_mdy_txt] = (
                m_mdy_txt.loc[ok_mdy_txt, 1].str.zfill(2)
                + "-"
                + mes_mdy.loc[ok_mdy_txt]
                + "-"
                + m_mdy_txt.loc[ok_mdy_txt, 2]
            )

    return resultado


def _normalizar_genero_texto(valor: object) -> str:
    if valor is None or pd.isna(valor):
        return "sin genero"
    texto = re.sub(r"\s+", " ", str(valor).strip().lower()).strip()
    if not texto or texto in {"nan", "none", "null", "sin género", "sin genero"}:
        return "sin genero"
    return texto


def _extraer_palabras_genero(df: pd.DataFrame) -> list[str]:
    if df is None or df.empty or "genero" not in df.columns:
        return ["sin genero"]
    generos: set[str] = set()
    for val in df["genero"].dropna().unique():
        for parte in str(val).split(","):
            limpia = _normalizar_genero_texto(parte)
            if limpia and not limpia.isdigit():
                generos.add(limpia)
    generos.add("sin genero")
    return sorted(generos)


def _leer_y_procesar_csv(ruta: Path) -> tuple[pd.DataFrame, list[str]]:
    if not ruta.exists():
        return pd.DataFrame(), ["sin genero"]
    df = pd.read_csv(ruta, low_memory=False)
    if df.empty:
        return df, ["sin genero"]

    df["titulo"] = df["titulo"].fillna("").astype(str).str.strip()
    df = df[df["titulo"] != ""].copy()
    df["plataforma"] = df["plataforma"].fillna("").astype(str).str.strip()
    df["precio_lanzamiento"] = pd.to_numeric(df["precio_lanzamiento"], errors="coerce").fillna(0.0)
    df["precio_actual"] = pd.to_numeric(df["precio_actual"], errors="coerce").fillna(0.0)
    df["descuento_pct"] = pd.to_numeric(df["descuento_pct"], errors="coerce").fillna(0).astype(int)
    if "fecha_lanzamiento" in df.columns:
        df["fecha_lanzamiento"] = _formatear_serie_fechas_rapido(df["fecha_lanzamiento"])
    if "anio_lanzamiento" in df.columns:
        df["anio_lanzamiento"] = pd.to_numeric(df["anio_lanzamiento"], errors="coerce").fillna(1990).astype(int)
    else:
        df["anio_lanzamiento"] = 1990
    df["moneda"] = df["moneda"].fillna("EUR").astype(str).str.strip() if "moneda" in df.columns else "EUR"

    if "genero" in df.columns:
        genero_limpio = df["genero"].fillna("sin genero").astype(str).str.strip()
        df["genero"] = genero_limpio.where(genero_limpio != "", "sin genero")
    else:
        df["genero"] = "sin genero"

    if "id_externo" in df.columns:
        df["id_externo"] = df["id_externo"].fillna("").astype(str).str.strip()
    else:
        df["id_externo"] = ""

    if "id_oferta" not in df.columns:
        id_ext = df["id_externo"] if "id_externo" in df.columns else df.index.astype(str)
        df["id_oferta"] = df["plataforma"].str.lower() + "_" + id_ext + "_" + df.index.astype(str)

    df_limpio = df.reset_index(drop=True)
    generos = _extraer_palabras_genero(df_limpio)
    return df_limpio, generos


def _worker_segundo_plano(ruta: Path) -> None:
    try:
        df_cargado, generos_cargados = _leer_y_procesar_csv(ruta)
        with _CARGA_LOCK:
            _CARGA_ESTADO["df"] = df_cargado
            _CARGA_ESTADO["generos"] = generos_cargados
            _CARGA_ESTADO["error"] = None
            _CARGA_ESTADO["completada"] = True
    except Exception as exc:
        with _CARGA_LOCK:
            _CARGA_ESTADO["error"] = str(exc)
            _CARGA_ESTADO["completada"] = True


def _arrancar_procesado_segundo_plano(ruta: Path = RUTA_DF_TOTAL) -> None:
    with _CARGA_LOCK:
        if _CARGA_ESTADO["iniciada"]:
            return
        _CARGA_ESTADO["iniciada"] = True
        _CARGA_ESTADO["completada"] = False
        _CARGA_ESTADO["error"] = None

    hilo = threading.Thread(
        target=_worker_segundo_plano,
        args=(ruta,),
        daemon=True,
        name="procesado_csv_segundo_plano",
    )
    hilo.start()


def _obtener_estado_segundo_plano() -> tuple[pd.DataFrame | None, list[str], str | None]:
    with _CARGA_LOCK:
        if not _CARGA_ESTADO["completada"]:
            return None, list(_CARGA_ESTADO["generos"]), None
        return _CARGA_ESTADO["df"], list(_CARGA_ESTADO["generos"]), _CARGA_ESTADO["error"]


@st.cache_data(show_spinner=False)
def _cargar_df_total_cacheado(ruta_str: str, mtime_ns: int) -> pd.DataFrame:
    df_cargado, _ = _leer_y_procesar_csv(Path(ruta_str))
    return df_cargado


def cargar_df_total(ruta: Path) -> pd.DataFrame:
    df_bg, _, error_bg = _obtener_estado_segundo_plano()
    if df_bg is not None and error_bg is None:
        return df_bg

    with _CARGA_LOCK:
        en_curso = bool(_CARGA_ESTADO["iniciada"]) and not bool(_CARGA_ESTADO["completada"])

    if en_curso:
        for _ in range(100):
            time.sleep(0.1)
            df_bg, _, error_bg = _obtener_estado_segundo_plano()
            if df_bg is not None and error_bg is None:
                return df_bg
            if error_bg is not None:
                break

    try:
        mtime_ns = ruta.stat().st_mtime_ns if ruta.exists() else 0
    except OSError:
        mtime_ns = 0
    return _cargar_df_total_cacheado(str(ruta.resolve()), mtime_ns)


def _obtener_generos_sin_bloquear() -> list[str]:
    df_bg, generos_bg, error_bg = _obtener_estado_segundo_plano()

    if error_bg is None and generos_bg and len(generos_bg) > 1:
        st.session_state["generos_disponibles"] = generos_bg
        return generos_bg

    actual_session = st.session_state.get("generos_disponibles")
    if isinstance(actual_session, list) and len(actual_session) > 1:
        return actual_session

    if error_bg is None and RUTA_DF_TOTAL.exists():
        try:
            df_rapido = pd.read_csv(RUTA_DF_TOTAL, usecols=["genero"], low_memory=False)
            generos_rapidos = _extraer_palabras_genero(df_rapido)
            if len(generos_rapidos) > 1:
                st.session_state["generos_disponibles"] = generos_rapidos
                return generos_rapidos
        except Exception:
            pass

    if isinstance(actual_session, list) and actual_session:
        return actual_session
    return list(generos_bg) if generos_bg else ["sin genero"]


@st.cache_data(show_spinner="Consultando estadísticas ...")
def obtener_estadisticas_rawg(titulo: str, api_key: str = RAWG_API_KEY, timeout: int = 15) -> dict:
    tit = (titulo or "").strip()
    if not tit:
        return {"error": "Título vacío."}
    if not api_key:
        return {
            "error": "Falta la API key de RAWG.",
            "url_busqueda": f"https://rawg.io/games?search={urllib.parse.quote_plus(tit)}",
        }

    try:
        resp_buscar = requests.get(
            f"{RAWG_BASE_URL}/games",
            params={"key": api_key, "search": tit, "page_size": 5},
            timeout=timeout,
        )
        resp_buscar.raise_for_status()
        resultados = resp_buscar.json().get("results", [])
        if not resultados:
            return {
                "error": f"No se encontraron resultados para «{tit}».",
                "url_busqueda": f"https://rawg.io/games?search={urllib.parse.quote_plus(tit)}",
            }

        juego_elegido = resultados[0]
        tit_lower = tit.lower()
        for item in resultados:
            nombre_item = str(item.get("name") or "").strip().lower()
            if nombre_item == tit_lower:
                juego_elegido = item
                break

        game_id = juego_elegido["id"]
        resp_detalle = requests.get(
            f"{RAWG_BASE_URL}/games/{game_id}",
            params={"key": api_key},
            timeout=timeout,
        )
        resp_detalle.raise_for_status()
        data = resp_detalle.json()

        slug = str(data.get("slug") or juego_elegido.get("slug") or "").strip()
        url_rawg = (
            f"https://rawg.io/games/{slug}"
            if slug
            else f"https://rawg.io/games?search={urllib.parse.quote_plus(tit)}"
        )

        etiquetas_categoria = {
            "exceptional": "Excepcional",
            "recommended": "Recomendado",
            "meh": "Regular",
            "skip": "Malo",
        }
        ratings_raw = data.get("ratings") or juego_elegido.get("ratings") or []
        filas_ratings = [
            {
                "Categoría": etiquetas_categoria.get(
                    str(r.get("title") or "").strip().lower(),
                    str(r.get("title") or "").strip().capitalize(),
                ),
                "Votos": int(r.get("count") or 0),
                "Porcentaje (%)": float(r.get("percent") or 0.0),
            }
            for r in ratings_raw
        ]

        return {
            "id": game_id,
            "name": data.get("name") or juego_elegido.get("name") or tit,
            "slug": slug,
            "url_rawg": url_rawg,
            "rating": data.get("rating"),
            "rating_top": data.get("rating_top") or 5,
            "ratings_count": int(data.get("ratings_count") or 0),
            "reviews_count": int(data.get("reviews_count") or 0),
            "metacritic": data.get("metacritic"),
            "added": int(data.get("added") or 0),
            "desglose_ratings": filas_ratings,
        }
    except requests.RequestException as exc:
        return {
            "error": f"Error al consultar la API de RAWG: {exc}",
            "url_busqueda": f"https://rawg.io/games?search={urllib.parse.quote_plus(tit)}",
        }


def construir_url_ficha_plataforma(
    plataforma: str,
    id_externo: str = "",
    titulo: str = "",
) -> str:
    plat = (plataforma or "").strip().lower()
    id_ext = (id_externo or "").strip()
    tit = (titulo or "").strip()

    if plat == "steam":
        if id_ext:
            id_limpio = id_ext.split(":")[-1].strip()
            if id_limpio.isdigit():
                return f"https://store.steampowered.com/app/{id_limpio}/?l=spanish&cc=es"
        if tit:
            return f"https://store.steampowered.com/search/?term={urllib.parse.quote_plus(tit)}&cc=es"
        return "https://store.steampowered.com/?cc=es"

    if plat == "epic":
        if tit:
            consulta = urllib.parse.quote_plus(tit)
            return f"https://store.epicgames.com/es-ES/browse?q={consulta}&sortBy=relevancy&sortDir=DESC&count=40"
        return "https://store.epicgames.com/es-ES/browse"

    if tit:
        return f"https://www.google.com/search?q={urllib.parse.quote_plus(f'{tit} {plataforma}')}"
    return "https://store.steampowered.com/?cc=es"


def abrir_ventana_emergente(
    url: str,
    nombre_ventana: str = "ficha_juego_popup",
    ancho: int = 1100,
    alto: int = 760,
) -> None:
    url_escapada_js = url.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
    nombre_escapado_js = nombre_ventana.replace("'", "\\'")
    url_escapada_html = html.escape(url, quote=True)

    html_popup = f"""
    <div style="font-family: sans-serif; font-size: 0.9rem; padding: 4px 0;">
        <a id="enlace_ficha_juego" href="{url_escapada_html}" target="_blank" rel="noopener noreferrer">
            Abrir ficha en la tienda correspondiente
        </a>
    </div>
    <script>
    (function() {{
        const targetUrl = "{url_escapada_js}";
        const winName = "{nombre_escapado_js}";
        const width = {ancho};
        const height = {alto};
        const left = Math.max(0, Math.floor((window.screen.width - width) / 2));
        const top = Math.max(0, Math.floor((window.screen.height - height) / 2));
        const features = `popup=yes,width=${{width}},height=${{height}},left=${{left}},top=${{top}},scrollbars=yes,resizable=yes`;

        try {{
            const popup = window.open(targetUrl, winName, features);
            if (popup) {{
                popup.focus();
            }}
        }} catch (e) {{
            console.error("No se pudo abrir la ventana emergente:", e);
        }}
    }})();
    </script>
    """
    components.html(html_popup, height=34)


def _mascara_proximamente(df: pd.DataFrame) -> pd.Series:
    cond = pd.Series(False, index=df.index)
    ahora = datetime.now()
    anio_actual = ahora.year
    mes_actual = ahora.month
    dia_actual = ahora.day

    mes_fila = pd.Series(float("nan"), index=df.index)
    dia_fila = pd.Series(float("nan"), index=df.index)
    anio_desde_fecha = pd.Series(float("nan"), index=df.index)

    if "fecha_lanzamiento" in df.columns:
        fecha_str = df["fecha_lanzamiento"].fillna("").astype(str).str.strip()
        fecha_norm = fecha_str.str.lower()
        cond = cond | fecha_norm.isin(
            {"próximamente", "proximamente", "por confirmarse", "coming soon", "to be announced", "tba"}
        )

        m_dmy = fecha_str.str.extract(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$")
        m_ymd = fecha_str.str.extract(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})")

        dia_fila = pd.to_numeric(m_dmy[0].fillna(m_ymd[2]), errors="coerce")
        mes_fila = pd.to_numeric(m_dmy[1].fillna(m_ymd[1]), errors="coerce")
        anio_desde_fecha = pd.to_numeric(m_dmy[2].fillna(m_ymd[0]), errors="coerce")

    if "anio_lanzamiento" in df.columns:
        anio_num = pd.to_numeric(df["anio_lanzamiento"], errors="coerce").fillna(anio_desde_fecha)
    else:
        anio_num = anio_desde_fecha

    cond = cond | (anio_num > anio_actual).fillna(False)

    es_anio_actual = (anio_num == anio_actual).fillna(False)
    if es_anio_actual.any():
        mes_posterior = mes_fila > mes_actual
        mismo_mes_dia_posterior = (mes_fila == mes_actual) & (dia_fila.fillna(31) >= dia_actual)
        cond = cond | (es_anio_actual & (mes_posterior | mismo_mes_dia_posterior)).fillna(False)

    return cond


def _validar_filtros_busqueda(filtros: dict[str, object]) -> str | None:
    plats = [str(p).strip() for p in (filtros.get("plataformas") or []) if str(p).strip()]
    if not plats:
        return MENSAJE_ERROR_PLATAFORMA

    gens = [str(g).strip() for g in (filtros.get("generos") or []) if str(g).strip()]
    en_oferta = bool(filtros.get("en_oferta", False))
    proximamente = bool(filtros.get("proximamente", False))
    if not (en_oferta or proximamente or bool(gens)):
        return MENSAJE_ERROR_CHECK_O_GENERO

    return None


def _fila_coincide_generos(valor_genero: object, generos_sel_set: set[str]) -> bool:
    if not generos_sel_set:
        return True
    if valor_genero is None or pd.isna(valor_genero):
        return "sin genero" in generos_sel_set
    partes = [
        _normalizar_genero_texto(parte)
        for parte in str(valor_genero).split(",")
        if _normalizar_genero_texto(parte)
    ]
    if not partes:
        return "sin genero" in generos_sel_set
    return any(p in generos_sel_set for p in partes)


def filtrar_ofertas(
    df: pd.DataFrame,
    texto_titulo: str,
    plataformas: list[str],
    generos: list[str],
    rango_actual: tuple[float, float],
    rango_anio: tuple[int, int],
    en_oferta: bool,
    proximamente: bool = False,
) -> pd.DataFrame:
    mascara = df["plataforma"].isin(plataformas)

    if generos and "genero" in df.columns:
        generos_sel_set = {
            _normalizar_genero_texto(g)
            for g in generos
            if str(g).strip()
        }
        generos_sel_set.discard("")
        if generos_sel_set:
            mascara_genero = df["genero"].map(lambda val: _fila_coincide_generos(val, generos_sel_set))
            mascara = mascara & mascara_genero

    palabras = [p.strip().lower() for p in texto_titulo.split() if p.strip()]
    if palabras:
        titulo_lower = df["titulo"].str.lower()
        for palabra in palabras:
            mascara = mascara & titulo_lower.str.contains(palabra, regex=False)

    mascara = (
        mascara
        & (df["precio_actual"] >= rango_actual[0])
        & (df["precio_actual"] <= rango_actual[1])
    )

    if not proximamente:
        mascara = (
            mascara
            & (df["anio_lanzamiento"] >= rango_anio[0])
            & (df["anio_lanzamiento"] <= rango_anio[1])
        )

    if en_oferta:
        cond_oferta = pd.to_numeric(df["descuento_pct"], errors="coerce").fillna(0) > 0
        mascara = mascara & cond_oferta

    if proximamente:
        mascara = mascara & _mascara_proximamente(df)

    return df[mascara].copy().reset_index(drop=True)


@st.cache_data(show_spinner=False)
def _ordenar_df_cacheado(df: pd.DataFrame, columna: str | None, ascendente: bool) -> pd.DataFrame:
    if df is None or df.empty or not columna or columna not in df.columns:
        return df.reset_index(drop=True) if df is not None else pd.DataFrame()

    if columna == "fecha_lanzamiento":
        serie_str = df[columna].fillna("").astype(str).str.strip()
        m_dmy = serie_str.str.extract(r"^(\d{2})-(\d{2})-(\d{4})$")
        clave_fecha = (m_dmy[2] + m_dmy[1] + m_dmy[0]).fillna("99999999")
        return (
            df.assign(_ord_fecha=clave_fecha)
            .sort_values(by="_ord_fecha", ascending=ascendente, kind="mergesort")
            .drop(columns=["_ord_fecha"])
            .reset_index(drop=True)
        )

    if columna in {"titulo", "titulo_norm", "plataforma", "genero"}:
        serie_ord = df[columna].fillna("").astype(str).str.lower()
        return (
            df.assign(_ord_key=serie_ord)
            .sort_values(by="_ord_key", ascending=ascendente, kind="mergesort")
            .drop(columns=["_ord_key"])
            .reset_index(drop=True)
        )

    if columna in {"precio_lanzamiento", "precio_actual", "descuento_pct", "anio_lanzamiento"}:
        serie_num = pd.to_numeric(df[columna], errors="coerce").fillna(0.0)
        return (
            df.assign(_ord_num=serie_num)
            .sort_values(by="_ord_num", ascending=ascendente, kind="mergesort")
            .drop(columns=["_ord_num"])
            .reset_index(drop=True)
        )

    return df.sort_values(by=columna, ascending=ascendente, kind="mergesort").reset_index(drop=True)


def ordenar_ofertas(df: pd.DataFrame, columna: str | None, ascendente: bool) -> pd.DataFrame:
    if df is None or df.empty or not columna or columna not in df.columns:
        return df.reset_index(drop=True) if df is not None else pd.DataFrame()
    return _ordenar_df_cacheado(df.reset_index(drop=True), columna, bool(ascendente))


def alternar_orden(columna: str) -> None:
    snap = _obtener_vista_congelada()
    if not snap or snap.get("modo") != "resultados":
        return
    actual_col = snap.get("orden_col")
    actual_asc = bool(snap.get("orden_asc", True))
    if actual_col == columna:
        nueva_col = columna
        nuevo_asc = not actual_asc
    else:
        nueva_col = columna
        nuevo_asc = True

    _guardar_vista_congelada(
        modo="resultados",
        df_resultados=snap.get("df_resultados"),
        orden_col=nueva_col,
        orden_asc=nuevo_asc,
        pagina_actual=1,
        opinion_activa=snap.get("opinion_activa"),
        error_msg=snap.get("error_msg"),
        modo_opiniones=bool(snap.get("modo_opiniones", False)),
    )


def _cambiar_pagina(nueva_pagina: int) -> None:
    snap = _obtener_vista_congelada()
    if not snap or snap.get("modo") != "resultados":
        return
    _guardar_vista_congelada(
        modo="resultados",
        df_resultados=snap.get("df_resultados"),
        orden_col=snap.get("orden_col"),
        orden_asc=bool(snap.get("orden_asc", True)),
        pagina_actual=max(1, int(nueva_pagina)),
        opinion_activa=snap.get("opinion_activa"),
        error_msg=snap.get("error_msg"),
        modo_opiniones=bool(snap.get("modo_opiniones", False)),
    )


def _render_controles_paginacion(
    pagina_actual: int,
    total_paginas: int,
    total_registros: int,
    tamano_pagina: int,
    sufijo: str,
) -> None:
    if total_paginas <= 1:
        return

    inicio_num = (pagina_actual - 1) * tamano_pagina + 1
    fin_num = min(pagina_actual * tamano_pagina, total_registros)

    col_prev, col_info, col_next = st.columns([1.5, 7.0, 1.5], vertical_alignment="center")
    with col_prev:
        st.button(
            "Anterior",
            key=f"btn_pag_prev_{sufijo}",
            disabled=pagina_actual <= 1,
            use_container_width=True,
            on_click=_cambiar_pagina,
            args=(pagina_actual - 1,),
        )
    with col_info:
        st.markdown(
            f"<p style='text-align:center; margin:0; font-weight:600;'>"
            f"Página {pagina_actual} de {total_paginas} ({inicio_num}–{fin_num} de {total_registros})"
            f"</p>",
            unsafe_allow_html=True,
        )
    with col_next:
        st.button(
            "Siguiente",
            key=f"btn_pag_next_{sufijo}",
            disabled=pagina_actual >= total_paginas,
            use_container_width=True,
            on_click=_cambiar_pagina,
            args=(pagina_actual + 1,),
        )


def _formatear_df_renderizado_csv(df_ordenado: pd.DataFrame) -> pd.DataFrame:
    filas_formateadas: list[dict[str, str]] = []
    for _, fila in df_ordenado.iterrows():
        tit_norm = str(
            fila.get("titulo_norm")
            if "titulo_norm" in fila and pd.notna(fila.get("titulo_norm"))
            else fila["titulo"]
        )
        gen_val = str(
            fila.get("genero")
            if "genero" in fila and pd.notna(fila.get("genero"))
            else "sin genero"
        )
        if gen_val.strip() == "":
            gen_val = "sin genero"
        fec_val = _formatear_fecha_dd_mm_aaaa(
            fila.get("fecha_lanzamiento")
            if "fecha_lanzamiento" in fila and pd.notna(fila.get("fecha_lanzamiento"))
            else ""
        )
        anio_val = str(
            fila.get("anio_lanzamiento")
            if "anio_lanzamiento" in fila and pd.notna(fila.get("anio_lanzamiento"))
            else ""
        )

        filas_formateadas.append(
            {
                "Título": tit_norm,
                "Plataforma": str(fila["plataforma"]),
                "Género": gen_val,
                "Precio lanz.": f"{float(fila['precio_lanzamiento']):.2f}€",
                "Precio actual": f"{float(fila['precio_actual']):.2f}€",
                "Descuento": f"-{int(fila['descuento_pct'])}%",
                "Fecha": fec_val,
                "Año": anio_val,
            }
        )

    return pd.DataFrame(filas_formateadas)


def _leer_filtros_actuales_sidebar() -> dict[str, object]:
    return {
        "texto_titulo": str(st.session_state.get("filtro_titulo", "")),
        "plataformas": list(st.session_state.get("filtro_plataformas") or []),
        "generos": list(st.session_state.get("filtro_genero") or []),
        "rango_actual": tuple(st.session_state.get("filtro_actual", RANGO_ACTUAL_DEFECTO)),
        "rango_anio": tuple(st.session_state.get("filtro_anio", RANGO_ANIO_DEFECTO)),
        "en_oferta": bool(st.session_state.get("filtro_en_oferta", False)),
        "proximamente": bool(st.session_state.get("filtro_proximamente", False)),
    }


def resetear_selector_callback(clave_widget: str, valor_defecto: object) -> None:
    st.session_state[clave_widget] = list(valor_defecto) if isinstance(valor_defecto, list) else valor_defecto


def resetear_todos_los_filtros_callback() -> None:
    st.session_state["filtro_titulo"] = ""
    st.session_state["filtro_plataformas"] = list(PLATAFORMAS_DEFECTO)
    st.session_state["filtro_genero"] = []
    st.session_state["filtro_actual"] = RANGO_ACTUAL_DEFECTO
    st.session_state["filtro_anio"] = RANGO_ANIO_DEFECTO
    st.session_state["filtro_en_oferta"] = False
    st.session_state["filtro_proximamente"] = False


def aplicar_filtros_callback() -> None:
    _desactivar_modo_opiniones()
    st.session_state["modo_estadisticas"] = False
    st.session_state["juego_seleccionado"] = None

    filtros = _leer_filtros_actuales_sidebar()
    error_validacion = _validar_filtros_busqueda(filtros)
    if error_validacion is not None:
        st.session_state["df_filtrado_guardado"] = None
        _guardar_vista_congelada(
            modo="resultados",
            df_resultados=None,
            orden_col=None,
            orden_asc=True,
            pagina_actual=1,
            opinion_activa=None,
            error_msg=error_validacion,
            modo_opiniones=False,
        )
        return

    df_total = cargar_df_total(RUTA_DF_TOTAL)
    if df_total.empty:
        msg_vacio = f"No se ha encontrado o está vacío el archivo `{RUTA_DF_TOTAL}`."
        st.session_state["df_filtrado_guardado"] = pd.DataFrame()
        _guardar_vista_congelada(
            modo="resultados",
            df_resultados=pd.DataFrame(),
            orden_col=None,
            orden_asc=True,
            pagina_actual=1,
            opinion_activa=None,
            error_msg=msg_vacio,
            modo_opiniones=False,
        )
        return

    df_filtrado = filtrar_ofertas(
        df=df_total,
        texto_titulo=str(filtros.get("texto_titulo", "")),
        plataformas=list(filtros.get("plataformas") or []),
        generos=list(filtros.get("generos") or []),
        rango_actual=tuple(filtros.get("rango_actual", RANGO_ACTUAL_DEFECTO)),
        rango_anio=tuple(filtros.get("rango_anio", RANGO_ANIO_DEFECTO)),
        en_oferta=bool(filtros.get("en_oferta", False)),
        proximamente=bool(filtros.get("proximamente", False)),
    )
    st.session_state["df_filtrado_guardado"] = df_filtrado
    _guardar_vista_congelada(
        modo="resultados",
        df_resultados=df_filtrado,
        orden_col=None,
        orden_asc=True,
        pagina_actual=1,
        opinion_activa=None,
        error_msg=None,
        modo_opiniones=False,
    )


def _render_selector_con_reset(
    render_fn,
    clave_widget: str,
    valor_defecto: object,
    clave_reset: str,
    ayuda_reset: str = "Restablecer valor por defecto",
) -> None:
    col_ctrl, col_btn = st.columns([6, 1], vertical_alignment="bottom")
    with col_ctrl:
        render_fn()
    with col_btn:
        st.markdown('<span class="btn-reset-marker"></span>', unsafe_allow_html=True)
        st.button(
            "↺",
            key=clave_reset,
            help=ayuda_reset,
            use_container_width=True,
            on_click=resetear_selector_callback,
            args=(clave_widget, valor_defecto),
        )


def _seleccionar_titulo_callback(
    titulo: str,
    plataforma: str,
    id_externo: str,
    es_opinion: bool,
) -> None:
    snap = _obtener_vista_congelada() or {}
    if es_opinion:
        opinion_info = {
            "titulo": titulo,
            "plataforma": plataforma,
            "id_externo": id_externo,
        }
        st.session_state["modo_opiniones"] = True
        st.session_state["juego_seleccionado"] = None
        st.session_state["opinion_rawg_activa"] = opinion_info
        st.session_state["scroll_arriba_rawg"] = True
        _guardar_vista_congelada(
            modo="resultados",
            df_resultados=snap.get("df_resultados"),
            orden_col=snap.get("orden_col"),
            orden_asc=bool(snap.get("orden_asc", True)),
            pagina_actual=int(snap.get("pagina_actual", 1) or 1),
            opinion_activa=opinion_info,
            error_msg=snap.get("error_msg"),
            modo_opiniones=True,
        )
    else:
        st.session_state["opinion_rawg_activa"] = None
        url_destino = construir_url_ficha_plataforma(
            plataforma=plataforma,
            id_externo=id_externo,
            titulo=titulo,
        )
        st.session_state["juego_seleccionado"] = {
            "titulo": titulo,
            "plataforma": plataforma,
            "id_externo": id_externo,
            "url_ficha": url_destino,
        }


def _activar_modo_estadisticas() -> None:
    _desactivar_modo_opiniones()
    _arrancar_procesado_segundo_plano(RUTA_DF_TOTAL)
    st.session_state["modo_estadisticas"] = True
    st.session_state["juego_seleccionado"] = None
    _guardar_vista_congelada(modo="estadisticas", modo_opiniones=False)


def _alternar_modo_opiniones() -> None:
    _arrancar_procesado_segundo_plano(RUTA_DF_TOTAL)
    snap = _obtener_vista_congelada()
    if not snap or snap.get("modo") != "resultados":
        return
    df_snap = snap.get("df_resultados")
    if not isinstance(df_snap, pd.DataFrame) or df_snap.empty:
        return

    nuevo_estado_opiniones = not bool(snap.get("modo_opiniones", False))
    st.session_state["modo_estadisticas"] = False
    st.session_state["modo_opiniones"] = nuevo_estado_opiniones
    st.session_state["juego_seleccionado"] = None
    opinion_actual = snap.get("opinion_activa") if nuevo_estado_opiniones else None
    st.session_state["opinion_rawg_activa"] = opinion_actual

    _guardar_vista_congelada(
        modo="resultados",
        df_resultados=df_snap,
        orden_col=snap.get("orden_col"),
        orden_asc=bool(snap.get("orden_asc", True)),
        pagina_actual=int(snap.get("pagina_actual", 1) or 1),
        opinion_activa=opinion_actual,
        error_msg=snap.get("error_msg"),
        modo_opiniones=nuevo_estado_opiniones,
    )


def _es_entorno_local() -> bool:
    import os
    for var_nube in (
        "STREAMLIT_SHARING_MODE",
        "SPACE_ID",
        "RENDER",
        "RAILWAY_ENVIRONMENT",
        "FLY_APP_NAME",
        "DYNO",
        "K_SERVICE",
    ):
        if os.environ.get(var_nube):
            return False
    server_addr = str(os.environ.get("STREAMLIT_SERVER_ADDRESS") or "").strip().lower()
    if server_addr and server_addr not in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return False
    return True


def _abrir_dialogo_guardar_local(nombre_sugerido: str, extension: str, descripcion_filtro: str) -> Path | None:
    if not _es_entorno_local():
        return None
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        root.update()

        ext_limpia = extension if extension.startswith(".") else f".{extension}"
        ruta_elegida = filedialog.asksaveasfilename(
            title="Elegir dónde guardar el archivo",
            initialfile=nombre_sugerido,
            defaultextension=ext_limpia,
            initialdir=str(CARPETA_DATA.resolve()) if CARPETA_DATA.exists() else str(Path.home()),
            filetypes=[(descripcion_filtro, f"*{ext_limpia}"), ("Todos los archivos", "*.*")],
        )
        root.destroy()

        if not ruta_elegida:
            return None
        destino = Path(ruta_elegida)
        if destino.suffix == "":
            destino = destino.with_suffix(ext_limpia)
        return destino
    except Exception:
        return None


def _construir_csv_bytes(df_ordenado: pd.DataFrame) -> tuple[bytes, str]:
    ahora = datetime.now()
    nombre_archivo = f"busqueda_{ahora.strftime('%d-%m-%Y')}_{ahora.strftime('%H-%M')}.csv"
    df_csv = _formatear_df_renderizado_csv(df_ordenado)
    contenido_bytes = df_csv.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
    return contenido_bytes, nombre_archivo


def _construir_informe_pdf_bytes(ruta_csv: Path = RUTA_DF_TOTAL) -> tuple[bytes, str]:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_f:
        ruta_tmp = Path(tmp_f.name)
    try:
        _generar_informe_pdf_estadisticas(ruta_csv=ruta_csv, ruta_pdf=ruta_tmp)
        datos_pdf = ruta_tmp.read_bytes()
    finally:
        if ruta_tmp.exists():
            try:
                ruta_tmp.unlink()
            except OSError:
                pass
    nombre_pdf = f"informe_estadisticas_globales_{datetime.now().strftime('%d-%m-%Y')}.pdf"
    return datos_pdf, nombre_pdf


def _generar_informe_pdf_estadisticas(ruta_csv: Path = RUTA_DF_TOTAL, ruta_pdf: Path = RUTA_INFORME_PDF) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    import stats as stats_mod

    df_fuente = stats_mod.cargar_df_total_stats(ruta_csv)
    if df_fuente.empty:
        raise ValueError(f"No se encontraron datos en {ruta_csv} para generar el informe.")

    anio_actual = stats_mod.datetime.now().year
    datos = stats_mod.preparar_datos_estadisticas_globales(df_fuente, anio_actual=anio_actual)

    ruta_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_f:
        tmp_path = Path(tmp_f.name)

    def _agregar_pagina_tabla(pdf_pages: PdfPages, titulo: str, subtitulo: str, df_tab: pd.DataFrame) -> None:
        fig, ax = plt.subplots(figsize=(11.69, 8.27))
        ax.axis("off")
        fig.suptitle(titulo, fontsize=14, fontweight="bold", y=0.96)
        ax.text(0.0, 0.99, subtitulo, fontsize=9.5, color="#333333", transform=ax.transAxes, va="top")

        if df_tab is None or df_tab.empty:
            ax.text(0.5, 0.5, "Sin datos disponibles para esta tabla.", ha="center", va="center", fontsize=11)
        else:
            df_limpio = df_tab.head(28).copy()
            for col in df_limpio.columns:
                df_limpio[col] = df_limpio[col].apply(
                    lambda v: "" if pd.isna(v) else (f"{v:.2f}" if isinstance(v, float) else str(v))
                )
            tabla = ax.table(
                cellText=df_limpio.values,
                colLabels=list(df_limpio.columns),
                loc="center",
                cellLoc="center",
            )
            tabla.auto_set_font_size(False)
            tabla.set_fontsize(8)
            tabla.scale(1.0, 1.35)
            for (row_idx, col_idx), cell in tabla.get_celld().items():
                cell.set_edgecolor("#CCCCCC")
                if row_idx == 0:
                    cell.set_facecolor("#1B2838")
                    cell.set_text_props(color="white", fontweight="bold")
                elif row_idx % 2 == 0:
                    cell.set_facecolor("#F7F9FC")

        plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.92])
        pdf_pages.savefig(fig)
        plt.close(fig)

    with PdfPages(tmp_path) as pdf:
        fig_portada, ax_p = plt.subplots(figsize=(11.69, 8.27))
        ax_p.axis("off")
        ax_p.text(
            0.5,
            0.84,
            "Informe de Estadísticas Globales — Compra Inteligente",
            ha="center",
            va="center",
            fontsize=18,
            fontweight="bold",
        )
        ax_p.text(
            0.5,
            0.77,
            f"Generado el {stats_mod.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Fuente: {ruta_csv.name} | Total registros: {len(df_fuente):,}",
            ha="center",
            va="center",
            fontsize=10.5,
            color="#444444",
        )
        lineas_resumen = [
            "Resumen general del catálogo (excluyendo 0 € en métricas de precio y sin año en métricas temporales):",
            f"• Total de ofertas en catálogo: {len(df_fuente):,}",
            f"• Títulos con precio > 0 €: {len(datos['df_precio_pos']):,}",
            f"• Títulos en oferta: {len(datos['df_oferta']):,}",
            f"• Títulos compartidos entre Steam y Epic: {len(datos['df_pares']):,} (comparables > 0 €: {len(datos['df_pares_precio']):,})",
            f"• Títulos futuros (> {anio_actual}, agrupando {datos['horizonte_plus']}+): {len(datos['df_futuros']):,}",
            f"• Géneros únicos detectados (excluyendo sin género): {len(datos['generos_disponibles']):,}",
        ]
        ax_p.text(0.08, 0.62, "\n".join(lineas_resumen), ha="left", va="top", fontsize=11, linespacing=1.6)
        pdf.savefig(fig_portada)
        plt.close(fig_portada)

        _agregar_pagina_tabla(
            pdf,
            "Resumen General por Plataforma",
            "Precios (> 0 €), descuentos, ahorro medio y peso sobre el catálogo total",
            datos.get("resumen_precios"),
        )

        fig_1, (ax_1a, ax_1b) = plt.subplots(1, 2, figsize=(11.69, 8.27))
        fig_1.suptitle("Pestaña 1 — Precios (> 0 €) y Tramos de Descuento", fontsize=14, fontweight="bold")

        df_1a = datos.get("df_1a_long")
        if df_1a is not None and not df_1a.empty:
            piv_1a = df_1a.pivot(index="Plataforma", columns="Métrica", values="Precio (€)")
            piv_1a.plot(kind="bar", ax=ax_1a, color=["#1B2838", "#0078F2", "#E67E22"])
            ax_1a.set_title("Precio medio, mediana y moda (€)")
            ax_1a.set_ylabel("Precio (€)")
            ax_1a.tick_params(axis="x", rotation=0)
        else:
            ax_1a.text(0.5, 0.5, "Sin datos de precios > 0 €", ha="center", va="center")

        df_tramos = datos.get("df_tramos_dto")
        if df_tramos is not None and not df_tramos.empty:
            piv_1b = df_tramos.pivot_table(
                index="plataforma",
                columns="tramo_descuento",
                values="pct_con_dto",
                aggfunc="sum",
                fill_value=0.0,
            )
            piv_1b.plot(kind="bar", stacked=True, ax=ax_1b)
            ax_1b.set_title("% sobre títulos con descuento por tramo")
            ax_1b.set_ylabel("% con descuento")
            ax_1b.tick_params(axis="x", rotation=0)
        else:
            ax_1b.text(0.5, 0.5, "Sin datos de tramos de descuento", ha="center", va="center")

        plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.93])
        pdf.savefig(fig_1)
        plt.close(fig_1)

        fig_2, (ax_2a, ax_2b) = plt.subplots(1, 2, figsize=(11.69, 8.27))
        fig_2.suptitle("Pestaña 2 — Mismo Juego en Ambas Plataformas", fontsize=14, fontweight="bold")

        df_pares_p = datos.get("df_pares_precio")
        if df_pares_p is not None and not df_pares_p.empty:
            ax_2a.scatter(df_pares_p["precio_epic"], df_pares_p["precio_steam"], alpha=0.5, s=14, color="#0078F2")
            max_lim = float(
                max(df_pares_p["precio_steam"].quantile(0.99), df_pares_p["precio_epic"].quantile(0.99), 60.0)
            )
            ax_2a.plot([0, max_lim], [0, max_lim], linestyle="--", color="#E74C3C", label="Paridad")
            ax_2a.set_xlim(0, max_lim)
            ax_2a.set_ylim(0, max_lim)
            ax_2a.set_xlabel("Precio en Epic (€)")
            ax_2a.set_ylabel("Precio en Steam (€)")
            ax_2a.set_title("Steam vs. Epic (> 0 €)")
            ax_2a.legend()
        else:
            ax_2a.text(0.5, 0.5, "Sin pares comparables", ha="center", va="center")

        df_pares = datos.get("df_pares")
        if df_pares is not None and not df_pares.empty:
            cont_cruz = df_pares["estado_oferta_cruzada"].value_counts()
            cont_cruz.plot(kind="barh", ax=ax_2b, color="#1B2838")
            ax_2b.set_title("Estado de oferta cruzada")
            ax_2b.set_xlabel("Nº de títulos compartidos")
        else:
            ax_2b.text(0.5, 0.5, "Sin datos de oferta cruzada", ha="center", va="center")

        plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.93])
        pdf.savefig(fig_2)
        plt.close(fig_2)

        fig_3, (ax_3a, ax_3b) = plt.subplots(1, 2, figsize=(11.69, 8.27))
        fig_3.suptitle(f"Pestaña 3 — Juegos Futuros (> {anio_actual})", fontsize=14, fontweight="bold")

        df_fut = datos.get("df_futuros")
        if df_fut is not None and not df_fut.empty:
            orden_anios = sorted(df_fut["anio_agrupado"].unique(), key=lambda x: ("+" in x, int(x.replace("+", ""))))
            piv_3a = df_fut.pivot_table(
                index="anio_agrupado",
                columns="plataforma",
                values="id_oferta",
                aggfunc="count",
                fill_value=0,
            ).reindex(orden_anios)
            piv_3a.plot(kind="bar", ax=ax_3a, color=["#1B2838", "#0078F2"])
            ax_3a.set_title("Futuros por año y plataforma")
            ax_3a.set_ylabel("Nº de títulos")
            ax_3a.tick_params(axis="x", rotation=0)

            piv_3b = df_fut.pivot_table(
                index="plataforma",
                columns="estado_precio",
                values="id_oferta",
                aggfunc="count",
                fill_value=0,
            )
            piv_3b_pct = piv_3b.div(piv_3b.sum(axis=1).replace(0, 1), axis=0) * 100.0
            piv_3b_pct.plot(kind="bar", stacked=True, ax=ax_3b, color=["#27AE60", "#BDC3C7"])
            ax_3b.set_title("% con precio fijado (> 0 €)")
            ax_3b.set_ylabel("% de títulos futuros")
            ax_3b.tick_params(axis="x", rotation=0)
        else:
            ax_3a.text(0.5, 0.5, "Sin títulos futuros", ha="center", va="center")
            ax_3b.text(0.5, 0.5, "Sin datos de precio futuro", ha="center", va="center")

        plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.93])
        pdf.savefig(fig_3)
        plt.close(fig_3)

        df_gen_tree = datos.get("df_generos_tree")
        if df_gen_tree is not None and not df_gen_tree.empty:
            top_gen = (
                df_gen_tree.groupby("genero", as_index=False)["n_titulos"]
                .sum()
                .sort_values("n_titulos", ascending=False)
                .head(20)
                .sort_values("n_titulos", ascending=True)
            )
            fig_4, ax_4 = plt.subplots(figsize=(11.69, 8.27))
            ax_4.barh(top_gen["genero"], top_gen["n_titulos"], color="#0078F2")
            ax_4.set_title("Pestaña 4 — Top 20 Géneros por Número de Títulos (excluyendo 'sin género')")
            ax_4.set_xlabel("Nº de títulos")
            plt.tight_layout()
            pdf.savefig(fig_4)
            plt.close(fig_4)

            _agregar_pagina_tabla(
                pdf,
                "Detalle de Géneros por Plataforma",
                "Número de títulos y precio medio (> 0 €) por género y plataforma",
                df_gen_tree.sort_values("n_titulos", ascending=False),
            )

    tmp_path.replace(ruta_pdf)
    return ruta_pdf


def _ejecutar_generacion_informe_pdf() -> None:
    snap = _obtener_vista_congelada()
    if not snap or snap.get("modo") != "estadisticas":
        return
    try:
        pdf_bytes, nombre_pdf = _construir_informe_pdf_bytes(ruta_csv=RUTA_DF_TOTAL)
        st.session_state["descarga_pdf_lista"] = {
            "bytes": pdf_bytes,
            "file_name": nombre_pdf,
        }
    except Exception as exc:
        st.session_state["error_sidebar_accion"] = f"Error al generar el informe PDF: {exc}"


def _ejecutar_guardado_busqueda_csv() -> None:
    snap = _obtener_vista_congelada()
    if not snap or snap.get("modo") != "resultados":
        return
    df_filtrado = snap.get("df_resultados")
    if not isinstance(df_filtrado, pd.DataFrame) or len(df_filtrado) == 0:
        return
    try:
        orden_col = snap.get("orden_col")
        orden_asc = bool(snap.get("orden_asc", True))
        df_ordenado = ordenar_ofertas(df_filtrado, orden_col, orden_asc)
        csv_bytes, nombre_csv = _construir_csv_bytes(df_ordenado)
        st.session_state["descarga_csv_lista"] = {
            "bytes": csv_bytes,
            "file_name": nombre_csv,
        }
    except Exception as exc:
        st.session_state["error_sidebar_accion"] = f"Error al preparar el CSV: {exc}"


def _desplazar_arriba_estadisticas() -> None:
    components.html(
        """
        <script>
        (function() {
            const win = window.parent || window;
            const doc = win.document;
            const targets = [
                doc.querySelector('[data-testid="stAppViewContainer"]'),
                doc.querySelector('[data-testid="stMain"]'),
                doc.querySelector('section.main'),
                doc.documentElement,
                doc.body,
            ];
            for (const el of targets) {
                if (el && typeof el.scrollTo === "function") {
                    el.scrollTo({ top: 0, behavior: "smooth" });
                }
            }
            if (win && typeof win.scrollTo === "function") {
                win.scrollTo({ top: 0, behavior: "smooth" });
            }
        })();
        </script>
        """,
        height=0,
    )


def _render_panel_estadisticas_rawg(titulo_juego: str) -> None:
    stats = obtener_estadisticas_rawg(titulo_juego, api_key=RAWG_API_KEY)
    with st.container(border=True):
        col_titulo, col_cerrar = st.columns([8, 1], vertical_alignment="center")
        with col_titulo:
            st.subheader(f"Estadísticas de opiniones: {stats.get('name', titulo_juego)}")
        with col_cerrar:
            if st.button("✕", key="btn_cerrar_panel_rawg", use_container_width=True):
                st.session_state["opinion_rawg_activa"] = None
                snap = _obtener_vista_congelada()
                if snap and snap.get("modo") == "resultados":
                    _guardar_vista_congelada(
                        modo="resultados",
                        df_resultados=snap.get("df_resultados"),
                        orden_col=snap.get("orden_col"),
                        orden_asc=bool(snap.get("orden_asc", True)),
                        pagina_actual=int(snap.get("pagina_actual", 1) or 1),
                        opinion_activa=None,
                        error_msg=snap.get("error_msg"),
                        modo_opiniones=bool(snap.get("modo_opiniones", False)),
                    )
                st.rerun()

        if "error" in stats:
            st.warning(stats["error"])
            if stats.get("url_busqueda"):
                st.markdown(f"[Buscar «{html.escape(titulo_juego)}» en RAWG.io]({stats['url_busqueda']})")
            return

        c1, c2, c3, c4 = st.columns(4)
        rating_val = stats.get("rating")
        rating_top = stats.get("rating_top", 5)
        c1.metric("Puntuación media", f"{rating_val} / {rating_top}" if rating_val is not None else "N/D")
        c2.metric("Total valoraciones", f"{stats.get('ratings_count', 0):,}".replace(",", "."))
        c3.metric("Total reseñas", f"{stats.get('reviews_count', 0):,}".replace(",", "."))
        meta_val = stats.get("metacritic")
        c4.metric("Metacritic", str(meta_val) if meta_val is not None else "N/D")

        desglose = stats.get("desglose_ratings") or []
        if desglose:
            df_desglose = pd.DataFrame(desglose)
            st.dataframe(df_desglose, use_container_width=True, hide_index=True)

        if stats.get("url_rawg"):
            st.markdown(
                f"[Abrir ficha verificada en RAWG.io ({html.escape(stats.get('slug') or stats.get('name', ''))})]({stats['url_rawg']})"
            )


def _render_ventana_derecha_congelada(slot_caratula: st.delta_generator.DeltaGenerator) -> None:
    snap = _obtener_vista_congelada()
    if snap is None:
        _render_vista_caratula_sola(slot_caratula)
        return

    slot_caratula.empty()
    modo = str(snap.get("modo") or "")
    modo_estadisticas_activo = modo == "estadisticas"
    modo_opiniones_activo = modo == "resultados" and bool(snap.get("modo_opiniones", False))

    color_fondo = (
        "#FEF08A"
        if modo_estadisticas_activo
        else ("#E9D5FF" if modo_opiniones_activo else "var(--secondary-background-color)")
    )
    st.markdown(
        f"""
        <style>
        [data-testid="stAppViewContainer"] > .main,
        section.main,
        [data-testid="stMainBlockContainer"] {{
            background-color: {color_fondo} !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )

    if modo_estadisticas_activo:
        render_estadisticas_globales(ruta=RUTA_DF_TOTAL)
        return

    error_msg = snap.get("error_msg")
    if error_msg:
        st.error(str(error_msg))
        return

    df_filtrado = snap.get("df_resultados")
    if not isinstance(df_filtrado, pd.DataFrame):
        return

    total_encontrados = len(df_filtrado)
    if total_encontrados == 0:
        st.info("No se han encontrado ofertas con los criterios seleccionados.")
        return

    orden_col = snap.get("orden_col")
    orden_asc = bool(snap.get("orden_asc", True))
    df_ordenado = ordenar_ofertas(df_filtrado, orden_col, orden_asc)

    total_paginas = max(1, math.ceil(total_encontrados / TAMANO_PAGINA))
    pagina_actual = int(snap.get("pagina_actual", 1) or 1)
    if pagina_actual > total_paginas:
        pagina_actual = total_paginas
    elif pagina_actual < 1:
        pagina_actual = 1

    inicio = (pagina_actual - 1) * TAMANO_PAGINA
    fin = inicio + TAMANO_PAGINA
    df_mostrar = df_ordenado.iloc[inicio:fin]

    st.success(
        f"Mostrando **{total_encontrados}** vídeojuegos "
        f"(página **{pagina_actual}** de **{total_paginas}**, {TAMANO_PAGINA} por página). "
        "Pulsa en el encabezado de una columna para ordenar o sobre el título para abrir su ficha en la tienda."
    )

    if modo_opiniones_activo:
        st.markdown(
            """
            <div style="
                background-color: #E9D5FF;
                color: #2E1065;
                border-left: 5px solid #9333EA;
                padding: 12px 16px;
                border-radius: 6px;
                margin-bottom: 12px;
                font-weight: 500;
            ">
                Modo opiniones activado: pulsa sobre un título para ver las recomendaciones.
            </div>
            """,
            unsafe_allow_html=True,
        )

    opinion_activa = snap.get("opinion_activa")
    if modo_opiniones_activo and isinstance(opinion_activa, dict) and opinion_activa.get("titulo"):
        if st.session_state.get("scroll_arriba_rawg"):
            _desplazar_arriba_estadisticas()
            st.session_state["scroll_arriba_rawg"] = False
        _render_panel_estadisticas_rawg(str(opinion_activa["titulo"]))

    _render_controles_paginacion(
        pagina_actual=pagina_actual,
        total_paginas=total_paginas,
        total_registros=total_encontrados,
        tamano_pagina=TAMANO_PAGINA,
        sufijo="sup",
    )

    cols_cabecera = st.columns(ANCHO_COLUMNAS_RESULTADOS)
    for col_ui, (campo_df, titulo_col) in zip(cols_cabecera, COLUMNAS_ORDEN):
        with col_ui:
            st.button(
                titulo_col,
                key=f"btn_orden_{campo_df}",
                on_click=alternar_orden,
                args=(campo_df,),
                use_container_width=True,
            )

    for idx, fila in enumerate(df_mostrar.itertuples(index=False)):
        (
            col_tit_norm,
            col_plat,
            col_gen,
            col_base,
            col_act,
            col_dto,
            col_fec,
            col_anio,
        ) = st.columns(ANCHO_COLUMNAS_RESULTADOS)
        id_of = str(getattr(fila, "id_oferta", inicio + idx))
        id_ext = str(getattr(fila, "id_externo", "") or "")
        tit_raw = str(getattr(fila, "titulo", "") or "")
        tit_norm_raw = getattr(fila, "titulo_norm", None)
        tit_norm = str(tit_norm_raw) if pd.notna(tit_norm_raw) and str(tit_norm_raw).strip() != "" else tit_raw
        gen_raw = getattr(fila, "genero", None)
        gen_val = str(gen_raw).strip() if pd.notna(gen_raw) and str(gen_raw).strip() != "" else "sin genero"
        fec_raw = getattr(fila, "fecha_lanzamiento", None)
        fec_val = _formatear_fecha_dd_mm_aaaa(fec_raw)
        anio_raw = getattr(fila, "anio_lanzamiento", None)
        anio_val = str(anio_raw) if pd.notna(anio_raw) else ""
        plat_val = str(getattr(fila, "plataforma", "") or "")
        p_base = float(getattr(fila, "precio_lanzamiento", 0.0) or 0.0)
        p_act = float(getattr(fila, "precio_actual", 0.0) or 0.0)
        dto_val = int(getattr(fila, "descuento_pct", 0) or 0)

        with col_tit_norm:
            st.button(
                tit_norm,
                key=f"btn_orden_fila_{id_of}_{inicio + idx}",
                use_container_width=True,
                on_click=_seleccionar_titulo_callback,
                args=(tit_raw, plat_val, id_ext, modo_opiniones_activo),
            )

        col_plat.markdown(f"**{plat_val}**")
        col_gen.markdown(gen_val)
        col_base.markdown(f"{p_base:.2f} €")
        col_act.markdown(f"**{p_act:.2f} €**")
        col_dto.markdown(f"-{dto_val}%")
        col_fec.markdown(fec_val)
        col_anio.markdown(anio_val)

    _render_controles_paginacion(
        pagina_actual=pagina_actual,
        total_paginas=total_paginas,
        total_registros=total_encontrados,
        tamano_pagina=TAMANO_PAGINA,
        sufijo="inf",
    )

    seleccion = st.session_state.get("juego_seleccionado")
    if seleccion:
        url_objetivo = seleccion.get("url_ficha") or construir_url_ficha_plataforma(
            plataforma=seleccion.get("plataforma", ""),
            id_externo=seleccion.get("id_externo", ""),
            titulo=seleccion.get("titulo", ""),
        )
        abrir_ventana_emergente(url=url_objetivo)
        st.session_state["juego_seleccionado"] = None


def _render_barra_lateral_completa(generos_ui: list[str]) -> None:
    snap = _obtener_vista_congelada()
    modo_estadisticas_activo = bool(snap and snap.get("modo") == "estadisticas")
    hay_resultados_activos = _hay_busqueda_activa_con_resultados()
    modo_opiniones_activo = bool(
        snap and snap.get("modo") == "resultados" and bool(snap.get("modo_opiniones", False))
    )

    with st.sidebar:
        st.markdown(
            """
            <link rel="preconnect" href="https://fonts.googleapis.com">
            <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
            <link href="https://fonts.googleapis.com/css2?family=Rajdhani:wght@700&display=swap" rel="stylesheet">
            <style>
            [data-testid="stSidebar"] [data-testid="stSidebarContent"] {
                display: flex;
                flex-direction: column;
                min-height: 100%;
                width: 100% !important;
                box-sizing: border-box;
                padding-top: 0.75rem !important;
            }
            [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
                display: flex;
                flex-direction: column;
                justify-content: flex-start;
                gap: 0.65rem;
                flex: 1 1 auto;
                min-height: 100%;
                width: 100% !important;
                box-sizing: border-box;
                padding-top: 0.35rem !important;
            }
            [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div {
                width: 100% !important;
                max-width: 100% !important;
                margin-top: 0 !important;
                margin-bottom: 0 !important;
                box-sizing: border-box;
            }
            .titulo-hud-sidebar-wrapper {
                width: 100%;
                text-align: center;
                margin-bottom: 0.45rem !important;
                padding: 0.65rem 0.75rem 0.5rem 0.75rem;
                background: rgba(15, 23, 42, 0.72);
                border: 1px solid rgba(148, 163, 184, 0.28);
                border-radius: 8px;
                box-sizing: border-box;
            }
            .titulo-hud-sidebar-texto {
                font-family: 'Rajdhani', 'Arial Narrow', 'Trebuchet MS', sans-serif;
                font-size: 1.55rem;
                font-weight: 700;
                letter-spacing: 0.11em;
                line-height: 1.05;
                text-transform: uppercase;
                color: #F8FAFC;
                text-shadow: 2px 2px 0px #090C12;
                margin: 0 0 0.45rem 0;
            }
            .titulo-hud-barra-segmentada {
                display: grid;
                grid-template-columns: 1fr 1fr 1fr;
                gap: 3px;
                height: 4px;
                width: 92%;
                margin: 0 auto;
                border-radius: 2px;
                overflow: hidden;
            }
            .titulo-hud-seg-amarillo {
                background-color: #FACC15;
            }
            .titulo-hud-seg-rojo {
                background-color: #EF4444;
            }
            .titulo-hud-seg-morado {
                background-color: #9333EA;
            }
            [data-testid="stSidebar"] .stButton,
            [data-testid="stSidebar"] .stButton > div,
            [data-testid="stSidebar"] .stButton button,
            [data-testid="stSidebar"] .stDownloadButton,
            [data-testid="stSidebar"] .stDownloadButton > div,
            [data-testid="stSidebar"] .stDownloadButton button,
            [data-testid="stSidebar"] [data-testid="stBaseButton-primary"],
            [data-testid="stSidebar"] [data-testid="stBaseButton-secondary"] {
                width: 100% !important;
                max-width: 100% !important;
                flex: 1 1 100% !important;
                box-sizing: border-box;
            }
            [data-testid="stSidebar"] [data-testid="stHorizontalBlock"] {
                width: 100% !important;
                max-width: 100% !important;
                gap: 0.45rem !important;
                box-sizing: border-box;
            }
            .btn-top-amarillo-marker,
            .btn-top-rojo-marker,
            .btn-top-morado-marker,
            .btn-top-morado-activo-marker,
            .btn-reset-marker {
                display: none;
            }
            [data-testid="stSidebar"] div:has(.btn-top-amarillo-marker) + div button {
                background-color: #FDE047 !important;
                color: #FFFFFF !important;
                border: 2px solid #EAB308 !important;
                font-weight: 700 !important;
                text-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
                white-space: normal !important;
                word-break: break-word !important;
                line-height: 1.15 !important;
                min-height: 2.5rem !important;
                padding: 0.35rem 0.45rem !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-amarillo-marker) + div button:hover:not(:disabled) {
                background-color: #FACC15 !important;
                color: #FFFFFF !important;
                border-color: #CA8A04 !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-amarillo-marker) + div button:disabled {
                opacity: 0.48 !important;
                cursor: not-allowed !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-rojo-marker) + div button {
                background-color: #EF4444 !important;
                color: #FFFFFF !important;
                border: 2px solid #DC2626 !important;
                font-weight: 700 !important;
                white-space: normal !important;
                word-break: break-word !important;
                line-height: 1.15 !important;
                min-height: 2.5rem !important;
                padding: 0.35rem 0.45rem !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-rojo-marker) + div button:hover:not(:disabled) {
                background-color: #DC2626 !important;
                color: #FFFFFF !important;
                border-color: #B91C1C !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-rojo-marker) + div button:disabled {
                opacity: 0.48 !important;
                cursor: not-allowed !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-morado-marker) + div button {
                background-color: #7E22CE !important;
                color: #FFFFFF !important;
                border: 2px solid #4C1D95 !important;
                font-weight: 700 !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-morado-marker) + div button:hover:not(:disabled) {
                background-color: #6B21A8 !important;
                color: #FFFFFF !important;
                border-color: #4C1D95 !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-morado-marker) + div button:disabled {
                opacity: 0.48 !important;
                cursor: not-allowed !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-morado-activo-marker) + div button {
                background-color: #581C87 !important;
                color: #FFFFFF !important;
                border: 3px solid #2E1065 !important;
                box-shadow: 0 0 0 2px #C084FC inset !important;
                font-weight: 800 !important;
            }
            [data-testid="stSidebar"] div:has(.btn-top-morado-activo-marker) + div button:hover:not(:disabled) {
                background-color: #4C1D95 !important;
                color: #FFFFFF !important;
                border-color: #2E1065 !important;
            }
            [data-testid="stSidebar"] div:has(.btn-reset-marker) + div button {
                background-color: var(--secondary-background-color) !important;
                color: var(--text-color) !important;
                border: 1px solid rgba(49, 51, 63, 0.25) !important;
                box-shadow: none !important;
                font-weight: 600 !important;
                text-shadow: none !important;
            }
            [data-testid="stSidebar"] div:has(.btn-reset-marker) + div button:hover:not(:disabled) {
                background-color: var(--background-color) !important;
                color: var(--text-color) !important;
                border-color: rgba(49, 51, 63, 0.45) !important;
            }
            .caja-filtros-marker {
                display: none;
            }
            [data-testid="stSidebar"] [data-testid="stVerticalBlockBorderWrapper"]:has(.caja-filtros-marker) {
                background-color: rgba(148, 163, 184, 0.14) !important;
                border: 1px solid rgba(148, 163, 184, 0.25) !important;
                border-radius: 10px !important;
                padding: 0.75rem 0.75rem 0.9rem 0.75rem !important;
            }
            </style>
            <div class="titulo-hud-sidebar-wrapper">
                <div class="titulo-hud-sidebar-texto">COMPRA INTELIGENTE</div>
                <div class="titulo-hud-barra-segmentada">
                    <span class="titulo-hud-seg-amarillo"></span>
                    <span class="titulo-hud-seg-rojo"></span>
                    <span class="titulo-hud-seg-morado"></span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        pdf_bytes_listo: bytes | str = b""
        nombre_pdf_listo = f"informe_estadisticas_globales_{datetime.now().strftime('%d-%m-%Y')}.pdf"
        if modo_estadisticas_activo:
            try:
                pdf_bytes_listo, nombre_pdf_listo = _construir_informe_pdf_bytes(ruta_csv=RUTA_DF_TOTAL)
            except Exception as exc:
                st.session_state["error_sidebar_accion"] = f"Error al generar el informe PDF: {exc}"

        csv_bytes_listo: bytes | str = b""
        nombre_csv_listo = (
            f"busqueda_{datetime.now().strftime('%d-%m-%Y')}_{datetime.now().strftime('%H-%M')}.csv"
        )
        if hay_resultados_activos and snap is not None:
            try:
                df_snap_res = snap.get("df_resultados")
                if isinstance(df_snap_res, pd.DataFrame) and len(df_snap_res) > 0:
                    df_ord_csv = ordenar_ofertas(
                        df_snap_res,
                        snap.get("orden_col"),
                        bool(snap.get("orden_asc", True)),
                    )
                    csv_bytes_listo, nombre_csv_listo = _construir_csv_bytes(df_ord_csv)
            except Exception as exc:
                st.session_state["error_sidebar_accion"] = f"Error al preparar el CSV: {exc}"

        col_top_1, col_top_2, col_top_3 = st.columns(3, vertical_alignment="top")

        with col_top_1:
            st.markdown('<span class="btn-top-amarillo-marker"></span>', unsafe_allow_html=True)
            st.button(
                "estadísticas",
                key="btn_estadisticas_globales",
                use_container_width=True,
                on_click=_activar_modo_estadisticas,
            )
            st.markdown('<span class="btn-top-amarillo-marker"></span>', unsafe_allow_html=True)
            st.download_button(
                label="informe",
                data=pdf_bytes_listo,
                file_name=nombre_pdf_listo,
                mime="application/pdf",
                disabled=not modo_estadisticas_activo or not bool(pdf_bytes_listo),
                use_container_width=True,
                key="btn_generar_informe_pdf",
            )

        with col_top_2:
            st.markdown('<span class="btn-top-rojo-marker"></span>', unsafe_allow_html=True)
            st.button(
                "buscar",
                key="btn_actualizar_busqueda",
                use_container_width=True,
                on_click=aplicar_filtros_callback,
            )
            st.markdown('<span class="btn-top-rojo-marker"></span>', unsafe_allow_html=True)
            st.download_button(
                label="guardar",
                data=csv_bytes_listo,
                file_name=nombre_csv_listo,
                mime="text/csv",
                disabled=not hay_resultados_activos or not bool(csv_bytes_listo),
                use_container_width=True,
                key="btn_guardar_busqueda_csv",
            )

        with col_top_3:
            clase_opiniones = (
                "btn-top-morado-activo-marker"
                if modo_opiniones_activo
                else "btn-top-morado-marker"
            )
            st.markdown(f'<span class="{clase_opiniones}"></span>', unsafe_allow_html=True)
            st.button(
                "opiniones",
                key="btn_opiniones_rawg",
                disabled=not hay_resultados_activos,
                use_container_width=True,
                on_click=_alternar_modo_opiniones,
            )

        error_accion = st.session_state.pop("error_sidebar_accion", None)
        if error_accion:
            st.error(error_accion)

        with st.container(border=True):
            st.markdown('<span class="caja-filtros-marker"></span>', unsafe_allow_html=True)

            col_hdr_txt, col_hdr_btn = st.columns([5, 1], vertical_alignment="center")
            with col_hdr_txt:
                st.header("Filtros")
            with col_hdr_btn:
                st.markdown('<span class="btn-reset-marker"></span>', unsafe_allow_html=True)
                st.button(
                    "↺",
                    key="btn_reset_todos_filtros",
                    help="Restablecer todos los filtros a sus valores por defecto",
                    use_container_width=True,
                    on_click=resetear_todos_los_filtros_callback,
                )

            _render_selector_con_reset(
                lambda: st.text_input(
                    "Palabras en el título",
                    value="",
                    key="filtro_titulo",
                    placeholder="Ej.: grand theft auto v enhanced",
                ),
                clave_widget="filtro_titulo",
                valor_defecto="",
                clave_reset="btn_reset_titulo",
            )

            _render_selector_con_reset(
                lambda: st.multiselect(
                    "Plataforma",
                    options=PLATAFORMAS_DISPONIBLES,
                    default=PLATAFORMAS_DEFECTO,
                    key="filtro_plataformas",
                ),
                clave_widget="filtro_plataformas",
                valor_defecto=PLATAFORMAS_DEFECTO,
                clave_reset="btn_reset_plataformas",
            )

            _render_selector_con_reset(
                lambda: st.multiselect(
                    "Género",
                    options=generos_ui,
                    default=[],
                    key="filtro_genero",
                ),
                clave_widget="filtro_genero",
                valor_defecto=[],
                clave_reset="btn_reset_genero",
            )

            _render_selector_con_reset(
                lambda: st.slider(
                    "precio actual (€)",
                    min_value=0,
                    max_value=1999,
                    value=RANGO_ACTUAL_DEFECTO,
                    key="filtro_actual",
                ),
                clave_widget="filtro_actual",
                valor_defecto=RANGO_ACTUAL_DEFECTO,
                clave_reset="btn_reset_actual",
            )

            _render_selector_con_reset(
                lambda: st.slider(
                    "año de lanzamiento",
                    min_value=1990,
                    max_value=2100,
                    value=RANGO_ANIO_DEFECTO,
                    key="filtro_anio",
                ),
                clave_widget="filtro_anio",
                valor_defecto=RANGO_ANIO_DEFECTO,
                clave_reset="btn_reset_anio",
            )

            st.checkbox(
                "en oferta",
                value=False,
                key="filtro_en_oferta",
            )

            st.checkbox(
                "próximamente",
                value=False,
                key="filtro_proximamente",
            )


def _aplicar_estilos_base_sidebar(ancho_px: int = ANCHO_SIDEBAR_PX) -> None:
    st.markdown(
        f"""
        <style>
        [data-testid="stAppViewContainer"] > .main,
        section.main,
        [data-testid="stMainBlockContainer"] {{
            background-color: var(--secondary-background-color) !important;
        }}
        [data-testid="stSidebar"],
        [data-testid="stSidebar"][aria-expanded="true"],
        [data-testid="stSidebar"][aria-expanded="false"] {{
            display: flex !important;
            visibility: visible !important;
            width: {ancho_px}px !important;
            min-width: {ancho_px}px !important;
            max-width: {ancho_px}px !important;
            flex: 0 0 {ancho_px}px !important;
            transform: none !important;
            margin-left: 0 !important;
            transition: none !important;
        }}
        [data-testid="stSidebarCollapseButton"],
        [data-testid="collapsedControl"],
        button[kind="headerNoPadding"] {{
            display: none !important;
            visibility: hidden !important;
            pointer-events: none !important;
        }}
        [data-testid="stSidebar"] > div:first-child {{
            width: {ancho_px}px !important;
            min-width: {ancho_px}px !important;
            max-width: {ancho_px}px !important;
        }}
        [data-testid="stSidebar"] [data-testid="stSidebarResizeHandle"],
        [data-testid="stSidebarResizeHandle"] {{
            display: none !important;
            pointer-events: none !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def main() -> None:
    if "juego_seleccionado" not in st.session_state:
        st.session_state["juego_seleccionado"] = None

    if "modo_estadisticas" not in st.session_state:
        st.session_state["modo_estadisticas"] = False

    if "modo_opiniones" not in st.session_state:
        st.session_state["modo_opiniones"] = False

    if "opinion_rawg_activa" not in st.session_state:
        st.session_state["opinion_rawg_activa"] = None

    if "vista_congelada" not in st.session_state:
        st.session_state["vista_congelada"] = None

    _arrancar_procesado_segundo_plano(RUTA_DF_TOTAL)
    _aplicar_estilos_base_sidebar(ANCHO_SIDEBAR_PX)

    slot_caratula = st.empty()
    es_portada = _es_estado_inicial_caratula()
    if es_portada:
        _render_vista_caratula_sola(slot_caratula)

    with _CARGA_LOCK:
        error_bg = _CARGA_ESTADO["error"]

    generos_ui = _obtener_generos_sin_bloquear()

    _render_barra_lateral_completa(generos_ui)

    if error_bg and not es_portada:
        st.error(f"Error al procesar `{RUTA_DF_TOTAL}`: {error_bg}")

    if not es_portada:
        with st.container():
            _render_ventana_derecha_congelada(slot_caratula=slot_caratula)


if __name__ == "__main__":
    main()