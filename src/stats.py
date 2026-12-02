from datetime import datetime
from pathlib import Path
import re
import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent.parent
RUTA_DF_TOTAL = BASE_DIR / "data" / "df_total.csv"

MAPA_GENEROS_ES: dict[str, str] = {
    "action": "acción",
    "acciones": "acción",
    "accion": "acción",
    "adventure": "aventura",
    "aventuras": "aventura",
    "strategy": "estrategia",
    "estrategias": "estrategia",
    "rpg": "rol",
    "role-playing": "rol",
    "role playing": "rol",
    "role-playing (rpg)": "rol",
    "simulation": "simulación",
    "simulacion": "simulación",
    "simulaciones": "simulación",
    "sports": "deportes",
    "sport": "deportes",
    "deporte": "deportes",
    "racing": "carreras",
    "carrera": "carreras",
    "puzzle": "puzle",
    "puzzles": "puzle",
    "casual": "casual",
    "indie": "indie",
    "shooter": "disparos",
    "shooters": "disparos",
    "fps": "disparos",
    "platformer": "plataformas",
    "platform": "plataformas",
    "fighting": "lucha",
    "horror": "terror",
    "survival": "supervivencia",
    "sandbox": "mundo abierto",
    "open world": "mundo abierto",
    "arcade": "arcade",
    "card game": "cartas",
    "board games": "tablero",
    "mmo": "mmo",
    "massively multiplayer": "multijugador masivo",
    "multiplayer": "multijugador",
    "singleplayer": "un jugador",
    "single-player": "un jugador",
    "early launch": "acceso anticipado",
    "early access": "acceso anticipado",
    "free to play": "gratuito",
    "free-to-play": "gratuito",
    "music": "música",
    "musica": "música",
    "educational": "educativo",
    "family": "familiar",
    "stealth": "sigilo",
    "party": "fiesta",
    "trivia": "trivial",
    "utilities": "utilidades",
    "video production": "producción de vídeo",
    "animation & modeling": "animación y modelado",
    "design & illustration": "diseño e ilustración",
    "photo editing": "edición fotográfica",
    "audio production": "producción de audio",
    "game development": "desarrollo de juegos",
    "web publishing": "publicación web",
    "software training": "formación de software",
    "accounting": "contabilidad",
    "documentary": "documental",
}


def _normalizar_genero_es(raw_gen: object) -> str:
    """Limpia y unifica un género individual al idioma español en minúsculas."""
    if raw_gen is None or (isinstance(raw_gen, float) and np.isnan(raw_gen)):
        return ""
    limpia = re.sub(r"\s+", " ", str(raw_gen).strip().lower()).strip()
    if not limpia or limpia.isdigit() or limpia in {"nan", "none", "sin genero", "sin género"}:
        return ""
    return MAPA_GENEROS_ES.get(limpia, limpia)


def _normalizar_lista_generos_es(serie_genero: pd.Series) -> pd.Series:
    """Convierte cada celda de género a una lista de géneros únicos unificados en español."""
    def _parsear(val: object) -> list[str]:
        if val is None or (isinstance(val, float) and np.isnan(val)):
            return []
        vistos: list[str] = []
        for parte in str(val).split(","):
            gen_es = _normalizar_genero_es(parte)
            if gen_es and gen_es not in vistos:
                vistos.append(gen_es)
        return vistos

    return serie_genero.apply(_parsear)


@st.cache_data(show_spinner="Cargando catálogo para estadísticas...")
def cargar_df_total_stats(ruta: Path = RUTA_DF_TOTAL) -> pd.DataFrame:
    """Lee directamente df_total.csv conservando nulos reales en columnas como anio_lanzamiento."""
    if not ruta.exists():
        return pd.DataFrame()
    return pd.read_csv(ruta, low_memory=False)


def _extraer_generos_disponibles(df: pd.DataFrame) -> list[str]:
    """Extrae los géneros individuales normalizados al español excluyendo 'sin genero'."""
    if "genero" not in df.columns:
        return []
    generos: set[str] = set()
    for lista_gen in _normalizar_lista_generos_es(df["genero"]):
        generos.update(lista_gen)
    return sorted(generos)


def _es_sin_genero(serie_genero: pd.Series) -> pd.Series:
    """Devuelve máscara booleana de títulos que no tienen género válido tras unificar al español."""
    return _normalizar_lista_generos_es(serie_genero).apply(lambda lst: len(lst) == 0)


def _calcular_moda_precio(serie_precios: pd.Series) -> float:
    """Calcula la moda numérica redondeada a 2 decimales."""
    s = pd.to_numeric(serie_precios, errors="coerce").dropna()
    if s.empty:
        return 0.0
    modas = s.round(2).mode()
    if modas.empty:
        return 0.0
    return round(float(modas.iloc[0]), 2)


def _agrupar_top_n_otros(serie: pd.Series, top_n: int = 8, etiqueta_otros: str = "Otros") -> pd.DataFrame:
    """Agrupa las categorías menos frecuentes en 'Otros' manteniendo el 100 % de los registros."""
    s = serie.fillna("Sin especificar").astype(str).str.strip()
    s = s.replace({"": "Sin especificar", "nan": "Sin especificar", "None": "Sin especificar"})
    conteos = s.value_counts()
    if len(conteos) <= top_n:
        res = conteos.reset_index()
        res.columns = ["categoria", "conteo"]
        res["categorias_agrupadas"] = 1
        return res

    top = conteos.iloc[:top_n]
    resto = conteos.iloc[top_n:]
    df_top = top.reset_index()
    df_top.columns = ["categoria", "conteo"]
    df_top["categorias_agrupadas"] = 1

    fila_otros = pd.DataFrame([
        {
            "categoria": etiqueta_otros,
            "conteo": int(resto.sum()),
            "categorias_agrupadas": int(len(resto)),
        }
    ])
    return pd.concat([df_top, fila_otros], ignore_index=True)


def _calcular_pares_compartidos(df_total: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Devuelve:
    - df_compartidos: todas las filas de df_total cuyo titulo_norm existe tanto en Steam como en Epic.
    - df_pares: comparación 1 a 1 por titulo_norm con precio mínimo positivo, descuento máximo y estado de oferta.
    """
    df_valid = df_total[df_total["titulo_norm"].notna() & (df_total["titulo_norm"].astype(str).str.strip() != "")].copy()
    steam_norms = set(df_valid.loc[df_valid["plataforma"] == "Steam", "titulo_norm"])
    epic_norms = set(df_valid.loc[df_valid["plataforma"] == "Epic", "titulo_norm"])
    shared_norms = steam_norms.intersection(epic_norms)

    df_compartidos = df_valid[df_valid["titulo_norm"].isin(shared_norms)].copy()

    def _resumir_plat(sub: pd.DataFrame, sufijo: str) -> pd.DataFrame:
        sub = sub.copy()
        sub["precio_pos"] = np.where(sub["precio_actual"] > 0, sub["precio_actual"], np.nan)
        agg = sub.groupby("titulo_norm", as_index=False).agg(
            **{
                f"titulo_{sufijo}": ("titulo", "first"),
                f"precio_{sufijo}": ("precio_pos", "min"),
                f"dto_{sufijo}": ("descuento_pct", "max"),
                f"oferta_{sufijo}": ("en_oferta", "max"),
                f"ahorro_{sufijo}": ("ahorro_eur", "max"),
            }
        )
        return agg

    s_res = _resumir_plat(df_compartidos[df_compartidos["plataforma"] == "Steam"], "steam")
    e_res = _resumir_plat(df_compartidos[df_compartidos["plataforma"] == "Epic"], "epic")
    df_pares = pd.merge(s_res, e_res, on="titulo_norm", how="inner")
    df_pares["titulo_mostrar"] = df_pares["titulo_steam"].fillna(df_pares["titulo_epic"])
    return df_compartidos, df_pares


@st.cache_data(show_spinner="Calculando estadísticas globales del catálogo...")
def preparar_datos_estadisticas_globales(df_total: pd.DataFrame, anio_actual: int) -> dict:
    """Precalcula métricas y tablas sobre todo df_total (ignorando filtros activos)."""
    df = df_total.copy()
    df["precio_actual"] = pd.to_numeric(df["precio_actual"], errors="coerce").fillna(0.0)
    df["precio_lanzamiento"] = pd.to_numeric(df["precio_lanzamiento"], errors="coerce").fillna(0.0)
    df["descuento_pct"] = pd.to_numeric(df["descuento_pct"], errors="coerce").fillna(0).astype(int)
    df["ahorro_eur"] = pd.to_numeric(df["ahorro_eur"], errors="coerce").fillna(0.0)
    df["en_oferta"] = df["en_oferta"].fillna(False).astype(bool)
    df["anio_lanzamiento"] = pd.to_numeric(df["anio_lanzamiento"], errors="coerce")

    df_precio_pos = df[df["precio_actual"] > 0].copy()
    df_oferta = df[df["en_oferta"]].copy()

    # Casuística 1.A: barras verticales de precio medio, mediana y moda (> 0 €) por plataforma
    resumen_1a = []
    for plat, g in df_precio_pos.groupby("plataforma"):
        resumen_1a.append(
            {
                "Plataforma": plat,
                "Precio medio (€)": round(float(g["precio_actual"].mean()), 2) if len(g) else 0.0,
                "Precio mediana (€)": round(float(g["precio_actual"].median()), 2) if len(g) else 0.0,
                "Precio moda (€)": _calcular_moda_precio(g["precio_actual"]),
                "Títulos (> 0 €)": int(len(g)),
            }
        )
    df_1a_barras = pd.DataFrame(resumen_1a)
    if not df_1a_barras.empty:
        df_1a_long = df_1a_barras.melt(
            id_vars=["Plataforma", "Títulos (> 0 €)"],
            value_vars=["Precio medio (€)", "Precio mediana (€)", "Precio moda (€)"],
            var_name="Métrica",
            value_name="Precio (€)",
        )
    else:
        df_1a_long = pd.DataFrame(columns=["Plataforma", "Títulos (> 0 €)", "Métrica", "Precio (€)"])

    # Tabla resumen general: con precio y sin precio con (%) sobre el total + moda
    resumen_precios = []
    for plat, g in df.groupby("plataforma"):
        total_plat = int(len(g))
        gp = g[g["precio_actual"] > 0]
        gsin = g[g["precio_actual"] <= 0]
        gpl = g[g["precio_lanzamiento"] > 0]
        go_df = g[g["en_oferta"]]

        n_con = int(len(gp))
        pct_con = round(n_con / total_plat * 100, 2) if total_plat else 0.0
        n_sin = int(len(gsin))
        pct_sin = round(n_sin / total_plat * 100, 2) if total_plat else 0.0

        resumen_precios.append(
            {
                "Plataforma": plat,
                "Total catálogo": total_plat,
                "Con precio > 0 €": f"{n_con:,} ({pct_con:.2f}%)",
                "Sin precio / 0 € (excluidos)": f"{n_sin:,} ({pct_sin:.2f}%)",
                "Precio medio (€)": round(float(gp["precio_actual"].mean()), 2) if len(gp) else 0.0,
                "Precio mediana (€)": round(float(gp["precio_actual"].median()), 2) if len(gp) else 0.0,
                "Precio moda (€)": _calcular_moda_precio(gp["precio_actual"]),
                "Precio lanzamiento medio (€)": round(float(gpl["precio_lanzamiento"].mean()), 2) if len(gpl) else 0.0,
                "En oferta": int(len(go_df)),
                "% en oferta": round(float(len(go_df) / total_plat * 100), 2) if total_plat else 0.0,
                "Descuento medio en oferta (%)": round(float(go_df["descuento_pct"].mean()), 2) if len(go_df) else 0.0,
                "Ahorro medio en oferta (€)": round(float(go_df["ahorro_eur"].mean()), 2) if len(go_df) else 0.0,
            }
        )

    # Casuística 1.B: tramos de descuento excluyendo títulos sin descuento (0%)
    bins_dto = [0, 19, 39, 59, 79, 100]
    labels_dto = ["1% - 19%", "20% - 39%", "40% - 59%", "60% - 79%", "80% - 100%"]
    df_con_dto = df[df["descuento_pct"] > 0].copy()
    df_con_dto["tramo_descuento"] = pd.cut(
        df_con_dto["descuento_pct"], bins=bins_dto, labels=labels_dto, include_lowest=False
    ).astype(str)

    plat_totals_map = df.groupby("plataforma")["id_oferta"].count().to_dict()
    sin_dto_por_plat = {}
    for plat, g in df.groupby("plataforma"):
        total_plat = int(len(g))
        sin_dto = int((g["descuento_pct"] <= 0).sum())
        pct_sin_dto = round(sin_dto / total_plat * 100, 2) if total_plat else 0.0
        sin_dto_por_plat[plat] = {
            "conteo": sin_dto,
            "pct": pct_sin_dto,
            "total": total_plat,
        }

    df_tramos_dto = (
        df_con_dto.groupby(["plataforma", "tramo_descuento"], as_index=False)
        .size()
        .rename(columns={"size": "conteo"})
    )
    con_dto_por_plat = df_con_dto.groupby("plataforma")["id_oferta"].count().to_dict()
    df_tramos_dto["pct_con_dto"] = df_tramos_dto.apply(
        lambda r: round(r["conteo"] / con_dto_por_plat[r["plataforma"]] * 100, 2)
        if con_dto_por_plat.get(r["plataforma"], 0) else 0.0,
        axis=1,
    )
    df_tramos_dto["pct_total"] = df_tramos_dto.apply(
        lambda r: round(r["conteo"] / plat_totals_map[r["plataforma"]] * 100, 2)
        if plat_totals_map.get(r["plataforma"], 0) else 0.0,
        axis=1,
    )

    df_compartidos, df_pares = _calcular_pares_compartidos(df)
    df_pares_precio = df_pares.dropna(subset=["precio_steam", "precio_epic"]).copy()
    df_pares_precio["diff_steam_menos_epic"] = (
        df_pares_precio["precio_steam"] - df_pares_precio["precio_epic"]
    ).round(2)
    df_pares_precio["mas_barato_en"] = np.select(
        [
            df_pares_precio["diff_steam_menos_epic"] < -0.005,
            df_pares_precio["diff_steam_menos_epic"] > 0.005,
        ],
        ["Más barato en Steam", "Más barato en Epic"],
        default="Mismo precio",
    )

    conteo_2a = df_pares_precio["mas_barato_en"].value_counts().to_dict()
    etiquetas_2a_map = {
        k: f"{k} ({int(v):,})" for k, v in conteo_2a.items()
    }
    df_pares_precio["ventaja_con_conteo"] = df_pares_precio["mas_barato_en"].map(etiquetas_2a_map)

    condiciones_oferta = [
        df_pares["oferta_steam"] & df_pares["oferta_epic"],
        df_pares["oferta_steam"] & ~df_pares["oferta_epic"],
        ~df_pares["oferta_steam"] & df_pares["oferta_epic"],
    ]
    etiquetas_oferta = ["En oferta en ambas", "Solo en Steam", "Solo en Epic"]
    df_pares["estado_oferta_cruzada"] = np.select(
        condiciones_oferta, etiquetas_oferta, default="Sin oferta en ninguna"
    )
    df_pares["diff_dto_steam_menos_epic"] = df_pares["dto_steam"] - df_pares["dto_epic"]

    # Casuística 2.B: títulos compartidos con oferta en ambas plataformas
    df_oferta_ambas = df_pares[df_pares["oferta_steam"] & df_pares["oferta_epic"]].copy()
    df_oferta_ambas_precio = df_oferta_ambas.dropna(subset=["precio_steam", "precio_epic"]).copy()
    df_oferta_ambas_precio["diff_precio"] = (
        df_oferta_ambas_precio["precio_steam"] - df_oferta_ambas_precio["precio_epic"]
    ).round(2)
    df_oferta_ambas_precio["situacion_precio"] = np.select(
        [
            df_oferta_ambas_precio["diff_precio"] < -0.005,
            df_oferta_ambas_precio["diff_precio"] > 0.005,
        ],
        ["Más barato en Steam", "Más barato en Epic"],
        default="Mismo precio",
    )

    # Casuística 3.A y 3.B: horizonte futuro con agrupación 2029+ (anio_actual + 3)
    df_con_anio = df[df["anio_lanzamiento"].notna()].copy()
    df_con_anio["anio_int"] = df_con_anio["anio_lanzamiento"].astype(int)
    df_futuros = df_con_anio[df_con_anio["anio_int"] > anio_actual].copy()
    horizonte_plus = anio_actual + 3
    df_futuros["anio_agrupado"] = np.where(
        df_futuros["anio_int"] >= horizonte_plus,
        f"{horizonte_plus}+",
        df_futuros["anio_int"].astype(str),
    )
    df_futuros["estado_precio"] = np.where(
        df_futuros["precio_actual"] > 0,
        "Con precio fijado (> 0 €)",
        "Sin precio fijado (0 €)",
    )

    # Pestaña 4 (Casuística 4.A): géneros unificados al español excluyendo 'sin genero'
    generos_disp = _extraer_generos_disponibles(df)
    if "genero" in df.columns:
        df["_generos_es"] = _normalizar_lista_generos_es(df["genero"])
        mascara_sin_gen = df["_generos_es"].apply(lambda lst: len(lst) == 0)
    else:
        df["_generos_es"] = [[] for _ in range(len(df))]
        mascara_sin_gen = pd.Series(False, index=df.index)

    sin_genero_por_plat = df[mascara_sin_gen].groupby("plataforma").size().to_dict()
    df_con_gen = df[~mascara_sin_gen].copy()
    con_genero_por_plat = df_con_gen.groupby("plataforma").size().to_dict()

    filas_gen_tree = []
    if not df_con_gen.empty:
        df_expl = df_con_gen.explode("_generos_es")
        df_expl = df_expl[df_expl["_generos_es"].notna() & (df_expl["_generos_es"].astype(str).str.strip() != "")]
        for (gen_es, plat), gp in df_expl.groupby(["_generos_es", "plataforma"]):
            gp_pos = gp[gp["precio_actual"] > 0]
            precio_medio = round(float(gp_pos["precio_actual"].mean()), 2) if len(gp_pos) else 0.0
            n_con_gen_plat = int(con_genero_por_plat.get(plat, len(gp)))
            filas_gen_tree.append(
                {
                    "genero": str(gen_es).capitalize(),
                    "plataforma_base": plat,
                    "plataforma": f"{plat} ({n_con_gen_plat:,})",
                    "n_titulos": int(len(gp)),
                    "precio_medio": precio_medio,
                }
            )
    df_generos_tree = pd.DataFrame(filas_gen_tree)

    return {
        "anio_actual": anio_actual,
        "horizonte_plus": horizonte_plus,
        "df_precio_pos": df_precio_pos,
        "df_1a_long": df_1a_long,
        "df_oferta": df_oferta,
        "df_con_dto": df_con_dto,
        "sin_dto_por_plat": sin_dto_por_plat,
        "resumen_precios": pd.DataFrame(resumen_precios),
        "df_tramos_dto": df_tramos_dto,
        "df_compartidos": df_compartidos,
        "df_pares": df_pares,
        "df_pares_precio": df_pares_precio,
        "etiquetas_2a_map": etiquetas_2a_map,
        "df_oferta_ambas": df_oferta_ambas,
        "df_oferta_ambas_precio": df_oferta_ambas_precio,
        "df_con_anio": df_con_anio,
        "sin_anio_por_plat": df[df["anio_lanzamiento"].isna()].groupby("plataforma").size().to_dict(),
        "df_futuros": df_futuros,
        "generos_disponibles": generos_disp,
        "sin_genero_por_plat": sin_genero_por_plat,
        "con_genero_por_plat": con_genero_por_plat,
        "df_generos_tree": df_generos_tree,
    }


def _construir_paleta_generos(generos: list[str]) -> dict[str, str]:
    """Asigna un color distinto y vivo a cada género para el diagrama en árbol."""
    paleta_base = (
        px.colors.qualitative.Dark24
        + px.colors.qualitative.Light24
        + px.colors.qualitative.Alphabet
    )
    return {
        gen: paleta_base[idx % len(paleta_base)]
        for idx, gen in enumerate(sorted(set(generos)))
    }


def render_estadisticas_globales(df_total: pd.DataFrame | None = None, ruta: Path = RUTA_DF_TOTAL) -> None:
    """
    Renderiza en Streamlit el módulo de estadísticas globales
    leyendo directamente RUTA_DF_TOTAL si no se pasa un DataFrame explícito.
    """
    df_fuente = df_total if df_total is not None else cargar_df_total_stats(ruta)
    if df_fuente.empty:
        st.error(f"No se ha encontrado o está vacío el archivo `{ruta}`.")
        return

    anio_actual = datetime.now().year
    datos = preparar_datos_estadisticas_globales(df_fuente, anio_actual=anio_actual)

    st.markdown("## Estadísticas globales")
    st.caption(
        "Se excluyen los títulos con precio 0 € en estadísticas de precios y los títulos sin año en estadísticas temporales."
    )

    st.dataframe(datos["resumen_precios"], use_container_width=True, hide_index=True)

    tab_general, tab_compartidos, tab_futuros, tab_generos = st.tabs(
        [
            "1. Precios y Ofertas (General)",
            "2. Mismo Juego en Ambas Plataformas",
            f"3. Juegos Futuros (> {anio_actual})",
            "4. Géneros",
        ]
    )

    with tab_general:
        st.subheader("Casuística 1.A — Precios de pago (precio > 0 €) por plataforma")
        fig_1a = px.bar(
            datos["df_1a_long"],
            x="Plataforma",
            y="Precio (€)",
            color="Métrica",
            barmode="group",
            text="Precio (€)",
            hover_data={"Títulos (> 0 €)": ":,", "Precio (€)": ":.2f"},
            labels={
                "Plataforma": "Plataforma",
                "Precio (€)": "Precio (€)",
                "Métrica": "Indicador",
            },
            title="Precio medio, mediana y moda (> 0 €) por plataforma",
            color_discrete_map={
                "Precio medio (€)": "#1b2838",
                "Precio mediana (€)": "#0078f2",
                "Precio moda (€)": "#e67e22",
            },
        )
        fig_1a.update_traces(texttemplate="%{text:.2f} €", textposition="outside")
        fig_1a.update_layout(height=430)
        st.plotly_chart(fig_1a, use_container_width=True)

        st.subheader("Casuística 1.B — Títulos con descuento y peso de los sin descuento")
        sin_dto_info = datos["sin_dto_por_plat"]
        resumen_sin_dto_txt = " | ".join(
            f"**{plat} sin descuento:** {info['conteo']:,} ({info['pct']:.2f}% del total)"
            for plat, info in sin_dto_info.items()
        )
        if resumen_sin_dto_txt:
            st.info(f"Excluidos sin descuento (0 %): {resumen_sin_dto_txt}")

        col_1b_1, col_1b_2 = st.columns(2)
        with col_1b_1:
            fig_1b_tramos = px.bar(
                datos["df_tramos_dto"],
                x="plataforma",
                y="pct_con_dto",
                color="tramo_descuento",
                barmode="stack",
                text="pct_con_dto",
                hover_data={"conteo": ":,", "pct_con_dto": ":.2f", "pct_total": ":.2f"},
                labels={
                    "plataforma": "Plataforma",
                    "pct_con_dto": "% sobre títulos con descuento",
                    "pct_total": "% sobre catálogo total",
                    "tramo_descuento": "Tramo de descuento",
                },
                title="Distribución por tramo (solo títulos con descuento > 0%)",
            )
            fig_1b_tramos.update_traces(texttemplate="%{text:.1f}%", textposition="inside")
            fig_1b_tramos.update_layout(height=430)
            st.plotly_chart(fig_1b_tramos, use_container_width=True)

        with col_1b_2:
            df_pie_1b = (
                datos["df_con_dto"]
                .groupby("plataforma", as_index=False)
                .size()
                .rename(columns={"size": "conteo"})
            )
            fig_1b_pie = px.pie(
                df_pie_1b,
                names="plataforma",
                values="conteo",
                title="Reparto de títulos con descuento por plataforma",
                color="plataforma",
                color_discrete_map={"Steam": "#1b2838", "Epic": "#0078f2"},
                hole=0.0,
            )
            fig_1b_pie.update_traces(textinfo="label+value+percent", textposition="inside")
            fig_1b_pie.update_layout(height=430)
            st.plotly_chart(fig_1b_pie, use_container_width=True)

    with tab_compartidos:
        df_pares = datos["df_pares"]
        df_pares_precio = datos["df_pares_precio"]
        etiquetas_2a = datos["etiquetas_2a_map"]
        mismo_precio_count = int((df_pares_precio["mas_barato_en"] == "Mismo precio").sum())

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Títulos compartidos", f"{len(df_pares):,}")
        c2.metric("Comparables con precio > 0 €", f"{len(df_pares_precio):,}")
        c3.metric("Mismo precio", f"{mismo_precio_count:,}")
        c4.metric("Más barato en Epic", f"{(df_pares_precio['mas_barato_en'] == 'Más barato en Epic').sum():,}")
        c5.metric("Más barato en Steam", f"{(df_pares_precio['mas_barato_en'] == 'Más barato en Steam').sum():,}")

        st.subheader("Casuística 2.A — Comparativa directa de precios (mismo juego con precio > 0 € en ambas)")
        max_eje = float(max(df_pares_precio["precio_steam"].quantile(0.99), df_pares_precio["precio_epic"].quantile(0.99), 60.0))
        fig_2a = px.scatter(
            df_pares_precio,
            x="precio_epic",
            y="precio_steam",
            color="ventaja_con_conteo",
            hover_name="titulo_mostrar",
            hover_data={
                "precio_steam": ":.2f",
                "precio_epic": ":.2f",
                "diff_steam_menos_epic": ":+.2f",
                "dto_steam": True,
                "dto_epic": True,
                "ventaja_con_conteo": False,
            },
            labels={
                "precio_epic": "Precio en Epic (€)",
                "precio_steam": "Precio en Steam (€)",
                "ventaja_con_conteo": "Ventaja de precio",
            },
            title="Precio en Steam vs. Precio en Epic (línea punteada = paridad)",
            opacity=0.65,
            color_discrete_map={
                etiquetas_2a.get("Más barato en Steam", "Más barato en Steam"): "#1b2838",
                etiquetas_2a.get("Más barato en Epic", "Más barato en Epic"): "#0078f2",
                etiquetas_2a.get("Mismo precio", "Mismo precio"): "#7f8c8d",
            },
        )
        fig_2a.add_shape(
            type="line",
            x0=0,
            y0=0,
            x1=max_eje,
            y1=max_eje,
            line=dict(color="#e74c3c", width=1.5, dash="dash"),
        )
        fig_2a.update_xaxes(range=[0, max_eje])
        fig_2a.update_yaxes(range=[0, max_eje])
        fig_2a.update_layout(height=480)
        st.plotly_chart(fig_2a, use_container_width=True)

        st.subheader("Casuística 2.B — Asimetría de ofertas y precios en títulos en oferta en ambas")
        col_2b_1, col_2b_2 = st.columns(2)
        with col_2b_1:
            df_cruz = df_pares["estado_oferta_cruzada"].value_counts().reset_index()
            df_cruz.columns = ["estado", "conteo"]
            fig_2b_estado = px.bar(
                df_cruz,
                x="conteo",
                y="estado",
                orientation="h",
                text="conteo",
                color="estado",
                labels={"conteo": "Nº de títulos compartidos", "estado": "Estado de oferta"},
                title="Coincidencia de ofertas en títulos compartidos",
            )
            fig_2b_estado.update_traces(texttemplate="%{text:,}", textposition="outside")
            fig_2b_estado.update_layout(showlegend=False, height=430)
            st.plotly_chart(fig_2b_estado, use_container_width=True)

        with col_2b_2:
            df_ambas_p = datos["df_oferta_ambas_precio"]
            total_ambas_oferta = len(datos["df_oferta_ambas"])
            df_2b_comp = (
                df_ambas_p["situacion_precio"]
                .value_counts()
                .reindex(["Más barato en Steam", "Más barato en Epic", "Mismo precio"], fill_value=0)
                .reset_index()
            )
            df_2b_comp.columns = ["situacion", "conteo"]
            fig_2b_ambas = px.bar(
                df_2b_comp,
                x="situacion",
                y="conteo",
                text="conteo",
                color="situacion",
                labels={"situacion": "Comparativa de precio", "conteo": "Nº de títulos"},
                title=f"Títulos con oferta en ambas ({total_ambas_oferta:,} títulos): precio por plataforma",
                color_discrete_map={
                    "Más barato en Steam": "#1b2838",
                    "Más barato en Epic": "#0078f2",
                    "Mismo precio": "#7f8c8d",
                },
            )
            fig_2b_ambas.update_traces(texttemplate="%{text:,}", textposition="outside")
            fig_2b_ambas.update_layout(showlegend=False, height=430)
            st.plotly_chart(fig_2b_ambas, use_container_width=True)

    with tab_futuros:
        df_fut = datos["df_futuros"]
        sin_anio = datos["sin_anio_por_plat"]
        horizonte_plus = datos["horizonte_plus"]
        st.info(
            f"Año de referencia: {anio_actual}. Se analizan {len(df_fut):,} títulos futuros (anio_lanzamiento > {anio_actual}, incluyendo {horizonte_plus}+). "
            f"Excluidos por no tener año de lanzamiento: Steam = {sin_anio.get('Steam', 0):,}, Epic = {sin_anio.get('Epic', 0):,}."
        )

        col_3a, col_3b = st.columns(2)
        with col_3a:
            st.subheader("Casuística 3.A")
            orden_anios = sorted(df_fut["anio_agrupado"].unique(), key=lambda x: ("+" in x, int(x.replace("+", ""))))
            df_cal = (
                df_fut.groupby(["anio_agrupado", "plataforma"], as_index=False)
                .size()
                .rename(columns={"size": "conteo"})
            )
            fig_3a = px.bar(
                df_cal,
                x="anio_agrupado",
                y="conteo",
                color="plataforma",
                barmode="group",
                text="conteo",
                category_orders={"anio_agrupado": orden_anios},
                labels={"anio_agrupado": "Año de lanzamiento", "conteo": "Nº de títulos", "plataforma": "Plataforma"},
                title="Títulos futuros por año y plataforma",
                color_discrete_map={"Steam": "#1b2838", "Epic": "#0078f2"},
            )
            fig_3a.update_traces(texttemplate="%{text:,}", textposition="outside")
            fig_3a.update_xaxes(type="category", categoryorder="array", categoryarray=orden_anios)
            fig_3a.update_layout(height=440)
            st.plotly_chart(fig_3a, use_container_width=True)

        with col_3b:
            st.subheader("Casuística 3.B — Futuros con precio fijado (> 0 €) vs. sin precio (0 €)")
            df_fut_precio = (
                df_fut.groupby(["plataforma", "anio_agrupado", "estado_precio"], as_index=False)
                .size()
                .rename(columns={"size": "conteo"})
            )
            tot_grupo = df_fut_precio.groupby(["plataforma", "anio_agrupado"])["conteo"].transform("sum")
            df_fut_precio["pct"] = (df_fut_precio["conteo"] / tot_grupo * 100).round(2)
            df_fut_precio["plat_anio"] = df_fut_precio["plataforma"] + " (" + df_fut_precio["anio_agrupado"] + ")"

            fig_3b = px.bar(
                df_fut_precio,
                x="plat_anio",
                y="pct",
                color="estado_precio",
                barmode="stack",
                text="pct",
                hover_data={"conteo": ":,", "pct": ":.2f"},
                labels={
                    "plat_anio": "Plataforma y horizonte",
                    "pct": "% de títulos futuros",
                    "estado_precio": "Disponibilidad de precio",
                },
                title="Proporción de juegos futuros con precio fijado (> 0 €)",
                color_discrete_map={
                    "Con precio fijado (> 0 €)": "#27ae60",
                    "Sin precio fijado (0 €)": "#bdc3c7",
                },
            )
            fig_3b.update_traces(texttemplate="%{text:.1f}%", textposition="inside")
            fig_3b.update_layout(height=440)
            st.plotly_chart(fig_3b, use_container_width=True)

    with tab_generos:
        sin_gen_map = datos["sin_genero_por_plat"]
        df_gen_tree = datos["df_generos_tree"]
        st.subheader("Casuística 4.A")
        st.info(
            f"Casuística 4.A — Títulos 'sin género' excluidos: Steam = {sin_gen_map.get('Steam', 0):,} | Epic = {sin_gen_map.get('Epic', 0):,}."
        )

        if df_gen_tree.empty:
            st.warning("Casuística 4.A — No hay datos de géneros disponibles (excluyendo 'sin genero') para generar el gráfico.")
        else:
            generos_unicos = sorted(df_gen_tree["genero"].unique())
            mapa_colores_gen = _construir_paleta_generos(generos_unicos)

            fig_4a = px.treemap(
                df_gen_tree,
                path=["plataforma", "genero"],
                values="n_titulos",
                color="genero",
                color_discrete_map=mapa_colores_gen,
                hover_data={"plataforma_base": True, "genero": True, "n_titulos": ":,", "precio_medio": ":.2f"},
                labels={
                    "plataforma": "Plataforma",
                    "plataforma_base": "Plataforma",
                    "genero": "Género",
                    "n_titulos": "Nº de títulos",
                    "precio_medio": "Precio medio (> 0 €)",
                },
                title="Distribución por género y plataforma",
            )
            fig_4a.update_traces(
                texttemplate="%{label}<br>%{value:,}",
                textposition="middle center",
                marker=dict(line=dict(width=2, color="#ffffff")),
            )

            for gen_nombre, color_hex in mapa_colores_gen.items():
                fig_4a.add_scatter(
                    x=[None],
                    y=[None],
                    mode="markers",
                    name=gen_nombre,
                    marker=dict(size=12, color=color_hex, symbol="square"),
                    showlegend=True,
                    hoverinfo="skip",
                )

            fig_4a.update_layout(
                height=620,
                xaxis=dict(visible=False, showgrid=False, zeroline=False),
                yaxis=dict(visible=False, showgrid=False, zeroline=False),
                legend=dict(
                    title="Género",
                    orientation="v",
                    yanchor="top",
                    y=1.0,
                    xanchor="left",
                    x=1.02,
                ),
            )
            st.plotly_chart(fig_4a, use_container_width=True)