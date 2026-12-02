from datetime import datetime
from pathlib import Path
import html
import re
import tempfile
import unicodedata
import urllib.parse
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

from stats import (
    RUTA_DF_TOTAL,
    cargar_df_total_stats,
    preparar_datos_estadisticas_globales,
    render_estadisticas_globales,
)

RAWG_API_KEY = "9b76070505d8443f87525f05232d4951"
RAWG_BASE_URL = "https://api.rawg.io/api"
BASE_DIR = Path(__file__).resolve().parent.parent
RUTA_INFORME_PDF = BASE_DIR / "data" / "informe_estadisticas_globales.pdf"
CARPETA_DATA = BASE_DIR / "data"

PLATAFORMAS_DISPONIBLES = ["Steam", "Epic"]
RANGO_DESCUENTO_DEFECTO = (0, 100)
RANGO_ACTUAL_DEFECTO = (0, 1999)
RANGO_ANIO_DEFECTO = (1990, 2100)
MAX_FILAS_RENDER_DIRECTO = 300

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
)


@st.cache_data(show_spinner="Cargando catálogo ...")
def cargar_df_total(ruta: Path) -> pd.DataFrame:
    if not ruta.exists():
        return pd.DataFrame()
    df = pd.read_csv(ruta)
    if df.empty:
        return df

    df["titulo"] = df["titulo"].fillna("").astype(str).str.strip()
    df = df[df["titulo"] != ""].copy()
    df["plataforma"] = df["plataforma"].fillna("").astype(str).str.strip()
    df["precio_lanzamiento"] = pd.to_numeric(df["precio_lanzamiento"], errors="coerce").fillna(0.0)
    df["precio_actual"] = pd.to_numeric(df["precio_actual"], errors="coerce").fillna(0.0)
    df["descuento_pct"] = pd.to_numeric(df["descuento_pct"], errors="coerce").fillna(0).astype(int)
    if "anio_lanzamiento" in df.columns:
        df["anio_lanzamiento"] = pd.to_numeric(df["anio_lanzamiento"], errors="coerce").fillna(1990).astype(int)
    else:
        df["anio_lanzamiento"] = 1990
    df["moneda"] = df["moneda"].fillna("EUR").astype(str).str.strip()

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

    return df.reset_index(drop=True)


def _slugificar_epic(titulo: str) -> str:
    """Convierte un título a formato slug para rutas /p/<slug> de Epic Games."""
    texto = unicodedata.normalize("NFKD", titulo)
    texto = "".join(ch for ch in texto if not unicodedata.combining(ch))
    texto = texto.lower()
    texto = re.sub(r"[®™©'’`´]", "", texto)
    texto = re.sub(r"[^a-z0-9]+", "-", texto).strip("-")
    return texto


@st.cache_data(show_spinner="Consultando estadísticas ...")
def obtener_estadisticas_rawg(titulo: str, api_key: str = RAWG_API_KEY, timeout: int = 15) -> dict:
    """
    Consulta la API de RAWG para obtener estadísticas de opiniones/valoraciones
    """
    tit = (titulo or "").strip()
    if not tit:
        return {"error": "Título vacío."}
    if not api_key:
        return {"error": "Falta la API key de RAWG.", "url_busqueda": f"https://rawg.io/games?search={urllib.parse.quote_plus(tit)}"}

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
        url_rawg = f"https://rawg.io/games/{slug}" if slug else f"https://rawg.io/games?search={urllib.parse.quote_plus(tit)}"

        etiquetas_categoria = {
            "exceptional": "Exceptional",
            "recommended": "Recommended",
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
    """
    Construye una URL válida para abrir en ventana emergente según la plataforma.
    """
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


def abrir_ventana_emergente(url: str, nombre_ventana: str = "ficha_juego_popup", ancho: int = 1100, alto: int = 760) -> None:
    """
    Intenta abrir una ventana emergente (popup) mediante window.open en el navegador del usuario.
    Si el bloqueador de popups impide window.open, muestra un enlace directo con target='_blank'.
    """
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


def _extraer_palabras_genero(df: pd.DataFrame) -> list[str]:
    if "genero" not in df.columns:
        return ["sin genero"]
    generos: set[str] = set()
    for val in df["genero"].dropna():
        for parte in str(val).split(","):
            limpia = re.sub(r"\s+", " ", parte.strip().lower()).strip()
            if limpia and not limpia.isdigit():
                generos.add(limpia)
    generos.add("sin genero")
    return sorted(generos)


def _mascara_proximamente(df: pd.DataFrame) -> pd.Series:
    """
    Detecta registros no lanzados / próximos o marcadores equivalentes en Steam y Epic:
    - Steam: fecha_lanzamiento en {"próximamente", "proximamente", "por confirmarse"}.
    - Epic: fecha_lanzamiento con año 2099 o posterior a la fecha de referencia (2026-11-30),
            anio_lanzamiento > 2026, o offer_type_epic == "OTHERS".
    """
    cond = pd.Series(False, index=df.index)

    if "fecha_lanzamiento" in df.columns:
        fecha_str = df["fecha_lanzamiento"].fillna("").astype(str).str.strip()
        fecha_norm = fecha_str.str.lower()
        cond_steam = fecha_norm.isin({"próximamente", "proximamente", "por confirmarse"})
        cond_epic_fecha = fecha_str.str.startswith("2099") | (fecha_str > "2026-11-30")
        cond = cond | cond_steam | cond_epic_fecha

    if "anio_lanzamiento" in df.columns:
        anio_num = pd.to_numeric(df["anio_lanzamiento"], errors="coerce")
        cond = cond | (anio_num > 2026)

    if "offer_type_epic" in df.columns:
        offer_norm = df["offer_type_epic"].fillna("").astype(str).str.strip().str.upper()
        cond = cond | (offer_norm == "OTHERS")

    return cond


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
        generos_sel = [
            re.sub(r"\s+", " ", str(g).strip().lower()).strip()
            for g in generos
            if str(g).strip()
        ]
        if generos_sel:
            genero_normalizado = df["genero"].fillna("sin genero").astype(str).str.lower()
            genero_normalizado = genero_normalizado.str.replace(r"\s+", " ", regex=True).str.strip()
            genero_normalizado = genero_normalizado.where(genero_normalizado != "", "sin genero")

            mascara_genero = pd.Series(False, index=df.index)
            for gen_item in generos_sel:
                patron = rf"(?<![\wÀ-ÿ]){re.escape(gen_item)}(?![\wÀ-ÿ])"
                mascara_genero = mascara_genero | genero_normalizado.str.contains(patron, regex=True)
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

    cond_oferta = pd.to_numeric(df["descuento_pct"], errors="coerce").fillna(0) > 0
    cond_proximamente = _mascara_proximamente(df)

    if en_oferta and proximamente:
        mascara = mascara & (cond_oferta | cond_proximamente)
    elif en_oferta:
        mascara = mascara & cond_oferta
    elif proximamente:
        mascara = mascara & cond_proximamente

    return df[mascara].copy().reset_index(drop=True)


def ordenar_ofertas(df: pd.DataFrame, columna: str | None, ascendente: bool) -> pd.DataFrame:
    if not columna or columna not in df.columns or df.empty:
        return df.reset_index(drop=True)

    if columna in {"titulo", "titulo_norm", "plataforma", "genero", "fecha_lanzamiento"}:
        df_ord = df.assign(_clave_orden=df[columna].astype(str).str.lower())
        df_ord = df_ord.sort_values(by="_clave_orden", ascending=ascendente, kind="mergesort").drop(columns=["_clave_orden"])
        return df_ord.reset_index(drop=True)

    return df.sort_values(by=columna, ascending=ascendente, kind="mergesort").reset_index(drop=True)


def alternar_orden(columna: str) -> None:
    if st.session_state.get("orden_col") == columna:
        st.session_state["orden_asc"] = not bool(st.session_state.get("orden_asc", True))
    else:
        st.session_state["orden_col"] = columna
        st.session_state["orden_asc"] = True


def _formatear_df_renderizado_csv(df_ordenado: pd.DataFrame) -> pd.DataFrame:
    """
    Construye un DataFrame con exactamente las columnas y formatos de texto
    que aparecen renderizados en los resultados de la pantalla para todos los registros.
    Precios: sin espacio y punto decimal con 2 decimales (ej. 19.99€).
    Porcentajes: sin espacio y sin decimales (ej. -25%).
    """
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
        fec_val = str(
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


def _guardar_busqueda_csv(df_ordenado: pd.DataFrame, carpeta_data: Path = CARPETA_DATA) -> Path:
    """
    Guarda en disco en la carpeta data un CSV con el nombre
    busqueda_DD-MM-AAAA_HH-MM.csv (reflejando DD-MM-AAAA y HH-MM).
    """
    carpeta_data.mkdir(parents=True, exist_ok=True)
    ahora = datetime.now()
    nombre_archivo = f"busqueda_{ahora.strftime('%d-%m-%Y')}_{ahora.strftime('%H-%M')}.csv"
    ruta_salida = carpeta_data / nombre_archivo
    df_csv = _formatear_df_renderizado_csv(df_ordenado)
    df_csv.to_csv(ruta_salida, index=False, encoding="utf-8-sig")
    return ruta_salida


def _sincronizar_filtros_activos() -> None:
    plataformas_actuales = list(st.session_state.get("filtro_plataformas") or [])
    if not plataformas_actuales:
        return
    st.session_state["filtros_activos"] = {
        "texto_titulo": str(st.session_state.get("filtro_titulo", "")),
        "plataformas": plataformas_actuales,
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
    st.session_state["filtro_plataformas"] = list(PLATAFORMAS_DISPONIBLES)
    st.session_state["filtro_genero"] = list(st.session_state.get("generos_disponibles") or [])
    st.session_state["filtro_actual"] = RANGO_ACTUAL_DEFECTO
    st.session_state["filtro_anio"] = RANGO_ANIO_DEFECTO
    st.session_state["filtro_en_oferta"] = False
    st.session_state["filtro_proximamente"] = False


def aplicar_filtros_callback() -> None:
    plataformas_actuales = list(st.session_state.get("filtro_plataformas") or [])
    if not plataformas_actuales:
        return
    _sincronizar_filtros_activos()
    st.session_state["modo_estadisticas"] = False
    st.session_state["ocultar_sidebar_estadisticas"] = False
    st.session_state["ocultar_sidebar_busqueda"] = True
    st.session_state["ocultar_sidebar_opiniones"] = False
    st.session_state["restaurar_sidebar_pendiente"] = False
    st.session_state["reiniciar_ventana_derecha_pendiente"] = True
    st.session_state["juego_seleccionado"] = None
    st.session_state["opinion_rawg_activa"] = None
    st.session_state["busqueda_lanzada"] = True
    st.session_state["debe_actualizar_resultados"] = True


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
    st.session_state["modo_estadisticas"] = False
    st.session_state["ocultar_sidebar_estadisticas"] = False
    st.session_state["ocultar_sidebar_busqueda"] = False
    st.session_state["ocultar_sidebar_opiniones"] = False
    st.session_state["restaurar_sidebar_pendiente"] = True
    if es_opinion:
        st.session_state["modo_opiniones"] = False
        st.session_state["juego_seleccionado"] = None
        st.session_state["opinion_rawg_activa"] = {
            "titulo": titulo,
            "plataforma": plataforma,
            "id_externo": id_externo,
        }
        st.session_state["scroll_arriba_rawg"] = True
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
    st.session_state["modo_estadisticas"] = True
    st.session_state["ocultar_sidebar_estadisticas"] = True
    st.session_state["ocultar_sidebar_busqueda"] = False
    st.session_state["ocultar_sidebar_opiniones"] = False
    st.session_state["restaurar_sidebar_pendiente"] = False
    st.session_state["reiniciar_ventana_derecha_pendiente"] = True
    st.session_state["modo_opiniones"] = False
    st.session_state["juego_seleccionado"] = None
    st.session_state["opinion_rawg_activa"] = None


def _activar_modo_opiniones() -> None:
    st.session_state["modo_estadisticas"] = False
    st.session_state["ocultar_sidebar_estadisticas"] = False
    st.session_state["ocultar_sidebar_busqueda"] = False
    st.session_state["ocultar_sidebar_opiniones"] = True
    st.session_state["restaurar_sidebar_pendiente"] = False
    st.session_state["reiniciar_ventana_derecha_pendiente"] = True
    st.session_state["modo_opiniones"] = True
    st.session_state["juego_seleccionado"] = None
    st.session_state["opinion_rawg_activa"] = None


def _volver_a_mostrar_sidebar() -> None:
    """Restaura la ventana lateral izquierda al instante y sale del modo oculto."""
    st.session_state["modo_estadisticas"] = False
    st.session_state["ocultar_sidebar_estadisticas"] = False
    st.session_state["ocultar_sidebar_busqueda"] = False
    st.session_state["ocultar_sidebar_opiniones"] = False
    st.session_state["restaurar_sidebar_pendiente"] = True
    st.session_state["reiniciar_ventana_derecha_pendiente"] = False


def _ocultar_barra_lateral_manualmente() -> None:
    """Oculta la barra lateral en el DOM sin alterar su estado interno de colapso."""
    components.html(
        """
        <script>
        (function() {
            const win = window.parent || window;
            const doc = win.document;
            const sidebar = doc.querySelector('[data-testid="stSidebar"]');
            if (sidebar) {
                sidebar.style.setProperty('display', 'none', 'important');
                sidebar.style.setProperty('visibility', 'hidden', 'important');
            }
        })();
        </script>
        """,
        height=0,
    )


def _mostrar_barra_lateral_manualmente() -> None:
    """Hace reaparecer la barra lateral izquierda al instante con reintentos breves."""
    components.html(
        """
        <script>
        (function() {
            const win = window.parent || window;
            const doc = win.document;

            function restaurarSidebar() {
                const sidebar = doc.querySelector('[data-testid="stSidebar"]');
                if (sidebar) {
                    sidebar.style.removeProperty('display');
                    sidebar.style.removeProperty('visibility');
                    sidebar.style.removeProperty('width');
                    sidebar.style.removeProperty('min-width');
                    sidebar.style.removeProperty('transform');
                }

                const expandBtn =
                    doc.querySelector('[data-testid="stSidebarExpandButton"] button') ||
                    doc.querySelector('[data-testid="stSidebarExpandButton"]') ||
                    doc.querySelector('[data-testid="collapsedControl"] button') ||
                    doc.querySelector('[data-testid="collapsedControl"]') ||
                    doc.querySelector('button[aria-label*="Open" i]') ||
                    doc.querySelector('button[aria-label*="Expand" i]') ||
                    doc.querySelector('button[data-testid*="expand" i]');

                if (expandBtn && sidebar) {
                    const isHidden =
                        sidebar.getAttribute('aria-expanded') === 'false' ||
                        win.getComputedStyle(sidebar).display === 'none' ||
                        sidebar.offsetWidth === 0;
                    if (isHidden && typeof expandBtn.click === 'function') {
                        expandBtn.click();
                    }
                }
            }

            restaurarSidebar();
            [30, 100, 220, 400].forEach((ms) => setTimeout(restaurarSidebar, ms));
        })();
        </script>
        """,
        height=0,
    )


def _generar_informe_pdf_estadisticas(ruta_csv: Path, ruta_pdf: Path) -> Path:
    """Genera un informe PDF multipágina con tablas y gráficos estadísticos globales."""
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    df_fuente = cargar_df_total_stats(ruta_csv)
    if df_fuente.empty:
        raise ValueError(f"No se ha encontrado o está vacío el archivo `{ruta_csv}`.")

    anio_actual = datetime.now().year
    datos = preparar_datos_estadisticas_globales(df_fuente, anio_actual=anio_actual)

    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "sans-serif"]
    plt.rcParams["axes.edgecolor"] = "#CBD5E1"
    plt.rcParams["axes.linewidth"] = 0.8

    color_primario = "#1B2838"
    color_secundario = "#0078F2"
    color_steam = "#1B2838"
    color_epic = "#0078F2"

    ruta_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=ruta_pdf.parent, suffix=".pdf", delete=False) as tmp_f:
        tmp_path = Path(tmp_f.name)

    def _agregar_pagina_tabla(pdf_pages: PdfPages, titulo: str, subtitulo: str, df_tab: pd.DataFrame | None) -> None:
        fig, ax = plt.subplots(figsize=(11.69, 8.27))
        fig.patch.set_facecolor("white")
        ax.axis("off")
        fig.suptitle(titulo, fontsize=14, fontweight="bold", color=color_primario, y=0.96)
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
            for (row_idx, _), cell in tabla.get_celld().items():
                cell.set_edgecolor("#CCCCCC")
                if row_idx == 0:
                    cell.set_facecolor(color_primario)
                    cell.set_text_props(color="white", fontweight="bold")
                elif row_idx % 2 == 0:
                    cell.set_facecolor("#F7F9FC")

        plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.92])
        pdf_pages.savefig(fig, bbox_inches="tight")
        plt.close(fig)

    try:
        with PdfPages(tmp_path) as pdf:
            fig_portada, ax_p = plt.subplots(figsize=(11.69, 8.27))
            fig_portada.patch.set_facecolor("white")
            ax_p.axis("off")
            ax_p.text(
                0.5,
                0.84,
                "Informe de Estadísticas Globales — Compra Inteligente",
                ha="center",
                va="center",
                fontsize=18,
                fontweight="bold",
                color=color_primario,
            )
            ax_p.text(
                0.5,
                0.77,
                f"Generado el {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Fuente: {ruta_csv.name} | Total registros: {len(df_fuente):,}",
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
            pdf.savefig(fig_portada, bbox_inches="tight")
            plt.close(fig_portada)

            _agregar_pagina_tabla(
                pdf,
                "Resumen General por Plataforma",
                "Precios (> 0 €), descuentos, ahorro medio y peso sobre el catálogo total",
                datos.get("resumen_precios"),
            )

            fig_1, (ax_1a, ax_1b) = plt.subplots(1, 2, figsize=(11.69, 8.27))
            fig_1.patch.set_facecolor("white")
            fig_1.suptitle("Pestaña 1 — Precios (> 0 €) y Tramos de Descuento", fontsize=14, fontweight="bold", color=color_primario)

            df_1a = datos.get("df_1a_long")
            if df_1a is not None and not df_1a.empty:
                piv_1a = df_1a.pivot(index="Plataforma", columns="Métrica", values="Precio (€)")
                piv_1a.plot(kind="bar", ax=ax_1a, color=[color_steam, color_epic, "#E67E22"])
                ax_1a.set_title("Casuística 1.A: Precio medio, mediana y moda (€)")
                ax_1a.set_ylabel("Precio (€)")
                ax_1a.tick_params(axis="x", rotation=0)
            else:
                ax_1a.text(0.5, 0.5, "Sin datos de precios > 0 €", ha="center", va="center")
                ax_1a.axis("off")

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
                ax_1b.set_title("Casuística 1.B: % sobre títulos con descuento por tramo")
                ax_1b.set_ylabel("% con descuento")
                ax_1b.tick_params(axis="x", rotation=0)
            else:
                ax_1b.text(0.5, 0.5, "Sin datos de tramos de descuento", ha="center", va="center")
                ax_1b.axis("off")

            plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.93])
            pdf.savefig(fig_1, bbox_inches="tight")
            plt.close(fig_1)

            fig_2, (ax_2a, ax_2b) = plt.subplots(1, 2, figsize=(11.69, 8.27))
            fig_2.patch.set_facecolor("white")
            fig_2.suptitle("Pestaña 2 — Mismo Juego en Ambas Plataformas", fontsize=14, fontweight="bold", color=color_primario)

            df_pares_p = datos.get("df_pares_precio")
            if df_pares_p is not None and not df_pares_p.empty:
                ax_2a.scatter(df_pares_p["precio_epic"], df_pares_p["precio_steam"], alpha=0.5, s=14, color=color_secundario)
                max_lim = float(max(df_pares_p["precio_steam"].quantile(0.99), df_pares_p["precio_epic"].quantile(0.99), 60.0))
                ax_2a.plot([0, max_lim], [0, max_lim], linestyle="--", color="#E74C3C", label="Paridad")
                ax_2a.set_xlim(0, max_lim)
                ax_2a.set_ylim(0, max_lim)
                ax_2a.set_xlabel("Precio en Epic (€)")
                ax_2a.set_ylabel("Precio en Steam (€)")
                ax_2a.set_title("Casuística 2.A: Steam vs. Epic (> 0 €)")
                ax_2a.legend()
            else:
                ax_2a.text(0.5, 0.5, "Sin pares comparables", ha="center", va="center")
                ax_2a.axis("off")

            df_pares = datos.get("df_pares")
            if df_pares is not None and not df_pares.empty:
                cont_cruz = df_pares["estado_oferta_cruzada"].value_counts()
                cont_cruz.plot(kind="barh", ax=ax_2b, color=color_steam)
                ax_2b.set_title("Casuística 2.B: Estado de oferta cruzada")
                ax_2b.set_xlabel("Nº de títulos compartidos")
            else:
                ax_2b.text(0.5, 0.5, "Sin datos de oferta cruzada", ha="center", va="center")
                ax_2b.axis("off")

            plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.93])
            pdf.savefig(fig_2, bbox_inches="tight")
            plt.close(fig_2)

            fig_3, (ax_3a, ax_3b) = plt.subplots(1, 2, figsize=(11.69, 8.27))
            fig_3.patch.set_facecolor("white")
            fig_3.suptitle(f"Pestaña 3 — Juegos Futuros (> {anio_actual})", fontsize=14, fontweight="bold", color=color_primario)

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
                piv_3a.plot(kind="bar", ax=ax_3a, color=[color_steam, color_epic][: len(piv_3a.columns)])
                ax_3a.set_title("Casuística 3.A: Futuros por año y plataforma")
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
                ax_3b.set_title("Casuística 3.B: % con precio fijado (> 0 €)")
                ax_3b.set_ylabel("% de títulos futuros")
                ax_3b.tick_params(axis="x", rotation=0)
            else:
                ax_3a.text(0.5, 0.5, "Sin títulos futuros", ha="center", va="center")
                ax_3a.axis("off")
                ax_3b.text(0.5, 0.5, "Sin datos de precio futuro", ha="center", va="center")
                ax_3b.axis("off")

            plt.tight_layout(rect=[0.02, 0.03, 0.98, 0.93])
            pdf.savefig(fig_3, bbox_inches="tight")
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
                fig_4.patch.set_facecolor("white")
                ax_4.barh(top_gen["genero"], top_gen["n_titulos"], color=color_secundario)
                ax_4.set_title("Pestaña 4 — Top 20 Géneros por Número de Títulos (excluyendo 'sin género')")
                ax_4.set_xlabel("Nº de títulos")
                plt.tight_layout()
                pdf.savefig(fig_4, bbox_inches="tight")
                plt.close(fig_4)

                _agregar_pagina_tabla(
                    pdf,
                    "Detalle de Géneros por Plataforma",
                    "Número de títulos y precio medio (> 0 €) por género y plataforma",
                    df_gen_tree.sort_values("n_titulos", ascending=False),
                )

        tmp_path.replace(ruta_pdf)
    except Exception:
        plt.close("all")
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return ruta_pdf


def _desplazar_arriba_estadisticas() -> None:
    """Desplaza la vista arriba del todo cuando se muestran las estadísticas de RAWG."""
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
            st.markdown(f"[Abrir ficha verificada en RAWG.io ({html.escape(stats.get('slug') or stats.get('name', ''))})]({stats['url_rawg']})")


def _aplicar_fondo_ventana_derecha(modo_estadisticas: bool, modo_opiniones: bool) -> None:
    """Cambia el color de fondo de la ventana de la derecha a amarillo (estadísticas) o lila (opiniones)."""
    color_fondo = None
    if modo_estadisticas:
        color_fondo = "#FEF08A"
    elif modo_opiniones:
        color_fondo = "#E9D5FF"

    if not color_fondo:
        return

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


def _aplicar_estado_barra_lateral_estadisticas(ocultar: bool, restaurar_pendiente: bool) -> None:
    """Controla la ocultación o restauración inmediata de la barra lateral izquierda."""
    if ocultar:
        st.markdown(
            """
            <style>
            [data-testid="stSidebar"] {
                display: none !important;
                visibility: hidden !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        _ocultar_barra_lateral_manualmente()
    elif restaurar_pendiente:
        st.markdown(
            """
            <style>
            [data-testid="stSidebar"] {
                display: flex !important;
                visibility: visible !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        _mostrar_barra_lateral_manualmente()
        st.session_state["restaurar_sidebar_pendiente"] = False


def _render_ventana_derecha(df_total: pd.DataFrame, generos_disponibles: list[str]) -> None:
    modo_estadisticas_activo = bool(st.session_state.get("modo_estadisticas"))
    modo_opiniones_activo = bool(st.session_state.get("modo_opiniones"))
    ocultar_sidebar_est = bool(st.session_state.get("ocultar_sidebar_estadisticas"))
    ocultar_sidebar_busq = bool(st.session_state.get("ocultar_sidebar_busqueda"))
    ocultar_sidebar_op = bool(st.session_state.get("ocultar_sidebar_opiniones"))
    restaurar_sidebar_pendiente = bool(st.session_state.get("restaurar_sidebar_pendiente"))
    reiniciar_ventana_derecha = bool(st.session_state.get("reiniciar_ventana_derecha_pendiente"))
    _aplicar_estado_barra_lateral_estadisticas(
        ocultar=(modo_estadisticas_activo and ocultar_sidebar_est) or ocultar_sidebar_busq or ocultar_sidebar_op,
        restaurar_pendiente=restaurar_sidebar_pendiente,
    )
    _aplicar_fondo_ventana_derecha(modo_estadisticas_activo, modo_opiniones_activo)

    if reiniciar_ventana_derecha:
        st.session_state["reiniciar_ventana_derecha_pendiente"] = False
        st.markdown(
            """
            <style>
            [data-testid="stMainBlockContainer"] > div {
                opacity: 0 !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        st.rerun()

    if modo_estadisticas_activo:
        st.markdown(
            """
            <style>
            .volver-estadisticas-marker,
            .informe-estadisticas-marker {
                display: none;
            }
            div:has(.volver-estadisticas-marker) + div button,
            div:has(.informe-estadisticas-marker) + div button {
                background-color: #CA8A04 !important;
                color: #FFFFFF !important;
                border: 2px solid #A16207 !important;
                font-weight: 700 !important;
            }
            div:has(.volver-estadisticas-marker) + div button:hover,
            div:has(.informe-estadisticas-marker) + div button:hover {
                background-color: #A16207 !important;
                color: #FFFFFF !important;
                border-color: #854D0E !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        col_top_izq, col_top_centro, col_top_der = st.columns([1.8, 6.2, 2.0], vertical_alignment="center")
        with col_top_izq:
            st.markdown('<span class="volver-estadisticas-marker"></span>', unsafe_allow_html=True)
            st.button(
                "volver",
                key="btn_volver_ventana_lateral",
                use_container_width=True,
                on_click=_volver_a_mostrar_sidebar,
            )
        with col_top_der:
            st.markdown('<span class="informe-estadisticas-marker"></span>', unsafe_allow_html=True)
            if st.button("informe", key="btn_generar_informe_pdf", use_container_width=True):
                try:
                    ruta_generada = _generar_informe_pdf_estadisticas(
                        ruta_csv=RUTA_DF_TOTAL,
                        ruta_pdf=RUTA_INFORME_PDF,
                    )
                    st.success(f"Informe PDF guardado en disco: `{ruta_generada}`")
                except Exception as exc:
                    st.error(f"Error al generar el informe PDF: {exc}")

        render_estadisticas_globales(ruta=RUTA_DF_TOTAL)
        return

    st.title("Compra inteligente")
    st.write(
        'Pulsa "estadísticas" para ver las estadísticas globales.'
    )

    st.write(
        'Configura los "Filtros" y pulsa "buscar" para ver los resultados.'
    )

    st.write(
        'Pulsa "opiniones" para ver las opiniones de un título al pulsar sobre él en los resultados de la búsqueda.'
    )

    if "debe_actualizar_resultados" not in st.session_state:
        st.session_state["debe_actualizar_resultados"] = False

    if "df_filtrado_guardado" not in st.session_state:
        st.session_state["df_filtrado_guardado"] = None

    if not st.session_state.get("busqueda_lanzada") and not st.session_state["debe_actualizar_resultados"] and st.session_state["df_filtrado_guardado"] is None:
        if modo_opiniones_activo:
            st.markdown(
                """
                <style>
                .volver-opiniones-marker {
                    display: none;
                }
                div:has(.volver-opiniones-marker) + div button {
                    background-color: #7E22CE !important;
                    color: #FFFFFF !important;
                    border: 2px solid #4C1D95 !important;
                    font-weight: 700 !important;
                }
                div:has(.volver-opiniones-marker) + div button:hover {
                    background-color: #6B21A8 !important;
                    color: #FFFFFF !important;
                    border-color: #4C1D95 !important;
                }
                </style>
                """,
                unsafe_allow_html=True,
            )
            col_volver_op, _ = st.columns([1.8, 8.2], vertical_alignment="center")
            with col_volver_op:
                st.markdown('<span class="volver-opiniones-marker"></span>', unsafe_allow_html=True)
                st.button(
                    "volver",
                    key="btn_volver_opiniones_sin_busqueda",
                    use_container_width=True,
                    on_click=_volver_a_mostrar_sidebar,
                )

            st.markdown(
                """
                <div style="
                    background-color: #7E22CE;
                    color: #FFFFFF;
                    border: 2px solid #4C1D95;
                    border-left: 8px solid #FFFFFF;
                    padding: 18px 22px;
                    border-radius: 10px;
                    margin-top: 16px;
                    margin-bottom: 16px;
                    font-size: 1.35rem;
                    line-height: 1.45;
                    font-weight: 700;
                    box-shadow: 0 4px 12px rgba(76, 29, 149, 0.25);
                ">
                    Para ver las opiniones de un juego, previamente tienes que haber lanzado una búsqueda y pulsar sobre el título del juego del cual quieras consultar sus opiniones.
                </div>
                """,
                unsafe_allow_html=True,
            )
        return

    filtros_guardados = st.session_state["filtros_activos"]
    if not filtros_guardados["plataformas"]:
        st.warning("Debes seleccionar al menos una plataforma (Steam o Epic) y pulsar **buscar**.")
        return

    if st.session_state["debe_actualizar_resultados"]:
        st.session_state["df_filtrado_guardado"] = filtrar_ofertas(
            df=df_total,
            texto_titulo=filtros_guardados["texto_titulo"],
            plataformas=filtros_guardados["plataformas"],
            generos=filtros_guardados.get("generos", list(generos_disponibles)),
            rango_actual=filtros_guardados["rango_actual"],
            rango_anio=filtros_guardados.get("rango_anio", RANGO_ANIO_DEFECTO),
            en_oferta=bool(filtros_guardados.get("en_oferta", False)),
            proximamente=bool(filtros_guardados.get("proximamente", False)),
        )
        st.session_state["debe_actualizar_resultados"] = False

    df_filtrado = st.session_state["df_filtrado_guardado"]
    if df_filtrado is None:
        return

    total_encontrados = len(df_filtrado)
    orden_col = st.session_state.get("orden_col")
    orden_asc = bool(st.session_state.get("orden_asc", True))
    df_ordenado = ordenar_ofertas(df_filtrado, orden_col, orden_asc)

    col_volver_busq, _, col_guardar = st.columns([1.8, 6.4, 1.8], vertical_alignment="center")
    with col_volver_busq:
        st.button(
            "volver",
            key="btn_volver_resultados_busqueda",
            type="primary",
            use_container_width=True,
            on_click=_volver_a_mostrar_sidebar,
        )
    with col_guardar:
        if total_encontrados > 0 and st.button("guardar", key="btn_guardar_busqueda_csv", type="primary", use_container_width=True):
            try:
                ruta_csv_guardada = _guardar_busqueda_csv(df_ordenado, carpeta_data=CARPETA_DATA)
                st.success(f"Búsqueda guardada en: `{ruta_csv_guardada}`")
            except Exception as exc:
                st.error(f"Error al guardar el CSV: {exc}")

    if total_encontrados == 0:
        st.info("No se han encontrado ofertas con los criterios seleccionados.")
        return

    st.success(
        f"Mostrando **{total_encontrados}** vídeojuegos. "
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

    opinion_activa = st.session_state.get("opinion_rawg_activa")
    if opinion_activa and opinion_activa.get("titulo"):
        if st.session_state.get("scroll_arriba_rawg"):
            _desplazar_arriba_estadisticas()
            st.session_state["scroll_arriba_rawg"] = False
        _render_panel_estadisticas_rawg(str(opinion_activa["titulo"]))

    if total_encontrados > MAX_FILAS_RENDER_DIRECTO:
        st.info(
            f"Encontrados {total_encontrados} vídeojuegos. Se muestran los primeros {MAX_FILAS_RENDER_DIRECTO}."
        )
        df_mostrar = df_ordenado.head(MAX_FILAS_RENDER_DIRECTO)
    else:
        df_mostrar = df_ordenado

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

    for _, fila in df_mostrar.iterrows():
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
        id_of = str(fila["id_oferta"])
        id_ext = str(fila.get("id_externo") or "")
        tit_norm = str(fila.get("titulo_norm") if "titulo_norm" in fila and pd.notna(fila.get("titulo_norm")) else fila["titulo"])
        gen_val = str(fila.get("genero") if "genero" in fila and pd.notna(fila.get("genero")) else "sin genero")
        if gen_val.strip() == "":
            gen_val = "sin genero"
        fec_val = str(fila.get("fecha_lanzamiento") if "fecha_lanzamiento" in fila and pd.notna(fila.get("fecha_lanzamiento")) else "")
        anio_val = str(fila.get("anio_lanzamiento") if "anio_lanzamiento" in fila and pd.notna(fila.get("anio_lanzamiento")) else "")

        with col_tit_norm:
            st.button(
                tit_norm,
                key=f"btn_{id_of}",
                use_container_width=True,
                on_click=_seleccionar_titulo_callback,
                args=(str(fila["titulo"]), str(fila["plataforma"]), id_ext, modo_opiniones_activo),
            )

        col_plat.markdown(f"**{fila['plataforma']}**")
        col_gen.markdown(gen_val)
        col_base.markdown(f"{fila['precio_lanzamiento']:.2f} €")
        col_act.markdown(f"**{fila['precio_actual']:.2f} €**")
        col_dto.markdown(f"-{int(fila['descuento_pct'])}%")
        col_fec.markdown(fec_val)
        col_anio.markdown(anio_val)

    seleccion = st.session_state.get("juego_seleccionado")
    if seleccion:
        url_objetivo = seleccion.get("url_ficha") or construir_url_ficha_plataforma(
            plataforma=seleccion.get("plataforma", ""),
            id_externo=seleccion.get("id_externo", ""),
            titulo=seleccion.get("titulo", ""),
        )
        abrir_ventana_emergente(url=url_objetivo)
        st.session_state["juego_seleccionado"] = None


def main() -> None:
    df_total = cargar_df_total(RUTA_DF_TOTAL)
    if df_total.empty:
        st.error(f"No se ha encontrado o está vacío el archivo `{RUTA_DF_TOTAL}`.")
        return

    if "juego_seleccionado" not in st.session_state:
        st.session_state["juego_seleccionado"] = None

    if "modo_estadisticas" not in st.session_state:
        st.session_state["modo_estadisticas"] = False

    if "ocultar_sidebar_estadisticas" not in st.session_state:
        st.session_state["ocultar_sidebar_estadisticas"] = False

    if "ocultar_sidebar_busqueda" not in st.session_state:
        st.session_state["ocultar_sidebar_busqueda"] = False

    if "ocultar_sidebar_opiniones" not in st.session_state:
        st.session_state["ocultar_sidebar_opiniones"] = False

    if "restaurar_sidebar_pendiente" not in st.session_state:
        st.session_state["restaurar_sidebar_pendiente"] = False

    if "reiniciar_ventana_derecha_pendiente" not in st.session_state:
        st.session_state["reiniciar_ventana_derecha_pendiente"] = False

    if "modo_opiniones" not in st.session_state:
        st.session_state["modo_opiniones"] = False

    if "opinion_rawg_activa" not in st.session_state:
        st.session_state["opinion_rawg_activa"] = None

    if "busqueda_lanzada" not in st.session_state:
        st.session_state["busqueda_lanzada"] = False

    if "orden_col" not in st.session_state:
        st.session_state["orden_col"] = None

    if "orden_asc" not in st.session_state:
        st.session_state["orden_asc"] = True

    generos_disponibles = _extraer_palabras_genero(df_total)
    st.session_state["generos_disponibles"] = generos_disponibles

    if "filtros_activos" not in st.session_state:
        st.session_state["filtros_activos"] = {
            "texto_titulo": "",
            "plataformas": list(PLATAFORMAS_DISPONIBLES),
            "generos": list(generos_disponibles),
            "rango_actual": RANGO_ACTUAL_DEFECTO,
            "rango_anio": RANGO_ANIO_DEFECTO,
            "en_oferta": False,
            "proximamente": False,
        }

    with st.sidebar:
        st.markdown(
            """
            <style>
            [data-testid="stSidebar"] [data-testid="stSidebarContent"] {
                display: flex;
                flex-direction: column;
                min-height: 100%;
                width: 100% !important;
                box-sizing: border-box;
            }
            [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
                display: flex;
                flex-direction: column;
                justify-content: space-between;
                gap: 0.75rem;
                flex: 1 1 auto;
                min-height: 100%;
                width: 100% !important;
                box-sizing: border-box;
            }
            [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div {
                width: 100% !important;
                max-width: 100% !important;
                margin-top: 0 !important;
                margin-bottom: 0 !important;
                box-sizing: border-box;
            }
            [data-testid="stSidebar"] .stButton,
            [data-testid="stSidebar"] .stButton > div,
            [data-testid="stSidebar"] .stButton button,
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
                gap: 0.5rem !important;
                box-sizing: border-box;
            }
            .acciones-sidebar-marker,
            .estadisticas-btn-marker,
            .opiniones-footer-marker {
                display: none;
            }
            [data-testid="stSidebar"] div:has(.acciones-sidebar-marker) + div button {
                font-weight: 600 !important;
            }
            [data-testid="stSidebar"] div:has(.estadisticas-btn-marker) + div button {
                background-color: #CA8A04 !important;
                color: #FFFFFF !important;
                border: 2px solid #A16207 !important;
                font-weight: 700 !important;
            }
            [data-testid="stSidebar"] div:has(.estadisticas-btn-marker) + div button:hover {
                background-color: #A16207 !important;
                color: #FFFFFF !important;
                border-color: #854D0E !important;
            }
            [data-testid="stSidebar"] div:has(.opiniones-footer-marker) + div button {
                background-color: #7E22CE !important;
                color: #FFFFFF !important;
                border: 2px solid #4C1D95 !important;
                font-weight: 700 !important;
            }
            [data-testid="stSidebar"] div:has(.opiniones-footer-marker) + div button:hover {
                background-color: #6B21A8 !important;
                color: #FFFFFF !important;
                border-color: #4C1D95 !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )

        col_hdr_txt, col_hdr_btn = st.columns([5, 1], vertical_alignment="center")
        with col_hdr_txt:
            st.header("Filtros")
        with col_hdr_btn:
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
                placeholder="Ej.: cyberpunk 2077",
            ),
            clave_widget="filtro_titulo",
            valor_defecto="",
            clave_reset="btn_reset_titulo",
        )

        _render_selector_con_reset(
            lambda: st.multiselect(
                "Plataforma",
                options=PLATAFORMAS_DISPONIBLES,
                default=PLATAFORMAS_DISPONIBLES,
                key="filtro_plataformas",
            ),
            clave_widget="filtro_plataformas",
            valor_defecto=list(PLATAFORMAS_DISPONIBLES),
            clave_reset="btn_reset_plataformas",
        )
        plataformas_sel = st.session_state.get("filtro_plataformas") or []

        _render_selector_con_reset(
            lambda: st.multiselect(
                "Genero",
                options=generos_disponibles,
                default=generos_disponibles,
                key="filtro_genero",
            ),
            clave_widget="filtro_genero",
            valor_defecto=list(generos_disponibles),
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

        if not plataformas_sel:
            st.warning("Debes seleccionar al menos una plataforma (Steam o Epic).")

        st.markdown(
            '<span class="acciones-sidebar-marker"></span><span class="estadisticas-btn-marker"></span>',
            unsafe_allow_html=True,
        )
        st.button(
            "estadísticas",
            key="btn_estadisticas_globales",
            type="primary",
            use_container_width=True,
            on_click=_activar_modo_estadisticas,
        )

        st.markdown('<span class="acciones-sidebar-marker"></span>', unsafe_allow_html=True)
        st.button(
            "buscar",
            key="btn_actualizar_busqueda",
            type="primary",
            use_container_width=True,
            disabled=not plataformas_sel,
            on_click=aplicar_filtros_callback,
        )

        st.markdown(
            '<span class="acciones-sidebar-marker"></span><span class="opiniones-footer-marker"></span>',
            unsafe_allow_html=True,
        )
        st.button(
            "opiniones",
            key="btn_opiniones_rawg",
            type="primary",
            use_container_width=True,
            on_click=_activar_modo_opiniones,
        )

    with st.container():
        _render_ventana_derecha(df_total, generos_disponibles)


if __name__ == "__main__":
    main()
