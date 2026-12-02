from pathlib import Path
import re
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
RUTA_STEAM = BASE_DIR / "data" / "df_steam.csv"
RUTA_EPIC = BASE_DIR / "data" / "df_epic.csv"
RUTA_TOTAL = BASE_DIR / "data" / "df_total.csv"

# Etiquetas técnicas o promocionales de Epic que no representan géneros de juego
_NO_GENERO_EPIC = {
    "base",
    "seasonpass",
    "early access",
    "nft blockchain",
    "promotional content",
    "digitalextras",
    "ea play discount",
    "ea play included",
    "ea play trial",
    "soundtrack",
    "osx",
    "bundles",
    "editors",
    "software",
    "application",
    "app",
    "book",
    "demo",
    "engines",
    "webshop",
    "freegames",
    "gift a game",
    "in app purchases",
    "requires 2fa",
    "subscription",
    "supported",
    "unsupported",
    "takeover",
    "testforsmoke",
    "testing",
    "error tag",
    "attention",
    "audience",
    "developer",
    "experience",
    "launchable",
    "level",
    "main",
    "packs",
    "points",
}


def _normalizar_titulo(serie: pd.Series) -> pd.Series:
    return (
        serie.astype(str)
        .str.strip()
        .str.lower()
        .str.replace(r"\s+", " ", regex=True)
    )


def _limpiar_fecha_lanzamiento(valor: object) -> str | None:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    texto = str(valor).strip()
    if not texto or texto.lower() in {"coming soon", "pronto", "to be announced"}:
        return texto or None
    dt = pd.to_datetime(texto, errors="coerce", utc=True)
    if pd.notna(dt):
        return dt.strftime("%Y-%m-%d")
    return texto


def _extraer_anio_lanzamiento(df: pd.DataFrame) -> pd.Series:
    """
    Obtiene el año de lanzamiento (1970-2035) priorizando 'anio_lanzamiento'
    y, si no existe o es nulo, extrayéndolo desde 'fecha_lanzamiento'.
    """
    if "anio_lanzamiento" in df.columns:
        anios = pd.to_numeric(df["anio_lanzamiento"], errors="coerce")
    else:
        anios = pd.Series(np.nan, index=df.index, dtype="float64")

    if "fecha_lanzamiento" in df.columns:
        fechas_str = df["fecha_lanzamiento"].astype("string")

        mascara_faltan = anios.isna()
        if mascara_faltan.any():
            fechas_dt = pd.to_datetime(fechas_str[mascara_faltan], format="mixed", errors="coerce", utc=True)
            anios.loc[mascara_faltan] = fechas_dt.dt.year.to_numpy(dtype="float64")

        mascara_faltan = anios.isna()
        if mascara_faltan.any():
            extraidos = fechas_str[mascara_faltan].str.extract(r"\b(19\d{2}|20\d{2})\b", expand=False)
            anios_regex = pd.to_numeric(extraidos, errors="coerce")
            anios.loc[mascara_faltan] = anios_regex.to_numpy(dtype="float64", na_value=np.nan)

    anios = pd.to_numeric(anios, errors="coerce")
    anios = anios.where((anios >= 1970) & (anios <= 2035))
    return anios.astype("Int64")


def _limpiar_genero_unificado(valor: object, es_epic: bool = False) -> str | None:
    """
    Construye una cadena limpia de géneros para la columna unificada 'genero'
    sin alterar las columnas originales 'genero_steam' ni 'generos_epic'.
    """
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    texto = str(valor).strip()
    if not texto or texto.lower() in {"nan", "none", "<na>"}:
        return None

    limpios: list[str] = []
    vistos: set[str] = set()
    for parte in texto.split(","):
        etiqueta = parte.strip()
        if not etiqueta:
            continue
        clave = etiqueta.lower()
        if es_epic:
            if clave in _NO_GENERO_EPIC or re.search(r"\b(sale|showcase|anniversary|black friday)\b", clave):
                continue
        if clave not in vistos:
            vistos.add(clave)
            limpios.append(etiqueta)

    return ", ".join(limpios) if limpios else None


def _preparar_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "fecha_lanzamiento" not in out.columns:
        out["fecha_lanzamiento"] = pd.NA
    out["fecha_lanzamiento"] = out["fecha_lanzamiento"].apply(_limpiar_fecha_lanzamiento)
    out["anio_lanzamiento"] = _extraer_anio_lanzamiento(out)
    return out


def construir_df_total(
    ruta_steam: Path = RUTA_STEAM,
    ruta_epic: Path = RUTA_EPIC,
    ruta_salida: Path = RUTA_TOTAL,
) -> pd.DataFrame:
    """
    Lee df_steam.csv y df_epic.csv, conserva TODAS las columnas originales de ambas
    plataformas sin borrar valores originales, rellena coherente y explícitamente los
    huecos estructurales, añade las columnas unificadas y guarda df_total.csv con
    una fila por oferta en cada tienda.
    """
    df_s = pd.read_csv(ruta_steam) if ruta_steam.exists() else pd.DataFrame()
    df_e = pd.read_csv(ruta_epic) if ruta_epic.exists() else pd.DataFrame()

    partes: list[pd.DataFrame] = []

    if not df_s.empty and "titulo" in df_s.columns:
        s = df_s.dropna(subset=["titulo"]).copy()
        s["titulo"] = s["titulo"].astype(str).str.strip()
        s = s[s["titulo"] != ""]

        s["id_steam"] = pd.to_numeric(s["id_steam"], errors="coerce").astype("Int64")
        s["id_externo"] = s["id_steam"].astype(str).str.strip()
        s["id_oferta"] = "steam_" + s["id_externo"]
        s["plataforma"] = s["plataforma"].fillna("Steam").astype(str).str.strip()
        s.loc[s["plataforma"] == "", "plataforma"] = "Steam"

        if "genero_steam" not in s.columns:
            s["genero_steam"] = pd.NA
        s["genero"] = s["genero_steam"].apply(lambda v: _limpiar_genero_unificado(v, es_epic=False))

        # Columnas exclusivas de Epic rellenadas de forma coherente
        s["namespace_epic"] = pd.NA
        s["id_epic"] = pd.NA
        s["offer_type_epic"] = pd.NA
        s["vendedor_epic"] = pd.NA
        s["categorias_epic"] = pd.NA
        s["generos_epic"] = pd.NA

        partes.append(_preparar_dataframe(s))

    if not df_e.empty and "titulo" in df_e.columns:
        e = df_e.dropna(subset=["titulo"]).copy()
        e["titulo"] = e["titulo"].astype(str).str.strip()
        e = e[e["titulo"] != ""]

        e["id_epic"] = e["id_epic"].astype(str).str.strip()
        e["namespace_epic"] = e["namespace_epic"].astype(str).str.strip()
        e["id_externo"] = e["id_epic"]
        e["id_oferta"] = "epic_" + e["namespace_epic"] + "_" + e["id_externo"]
        e["plataforma"] = e["plataforma"].fillna("Epic").astype(str).str.strip()
        e.loc[e["plataforma"] == "", "plataforma"] = "Epic"

        for col_epic in ("offer_type_epic", "vendedor_epic", "categorias_epic", "generos_epic"):
            if col_epic not in e.columns:
                e[col_epic] = pd.NA

        e["genero"] = e["generos_epic"].apply(lambda v: _limpiar_genero_unificado(v, es_epic=True))

        # Columnas exclusivas de Steam rellenadas de forma coherente
        e["id_steam"] = pd.Series(pd.NA, index=e.index, dtype="Int64")
        e["genero_steam"] = pd.NA

        partes.append(_preparar_dataframe(e))

    if not partes:
        print("No hay datos de Steam ni Epic para generar df_total.")
        return pd.DataFrame()

    # Orden de columnas:
    # 1) Unificadas principales
    # 2) Originales de Steam
    # 3) Originales de Epic
    # 4) Comunes de precio, fecha y derivadas unificadas
    cols_finales = [
        "id_oferta",
        "titulo",
        "titulo_norm",
        "plataforma",
        "id_externo",
        "genero",
        "id_steam",
        "genero_steam",
        "namespace_epic",
        "id_epic",
        "offer_type_epic",
        "vendedor_epic",
        "categorias_epic",
        "generos_epic",
        "precio_lanzamiento",
        "precio_actual",
        "descuento_pct",
        "ahorro_eur",
        "en_oferta",
        "moneda",
        "fecha_lanzamiento",
        "anio_lanzamiento",
    ]

    df_total = pd.concat(
        [p.reindex(columns=cols_finales) for p in partes],
        ignore_index=True,
    )

    df_total["id_steam"] = pd.to_numeric(df_total["id_steam"], errors="coerce").astype("Int64")
    df_total["precio_lanzamiento"] = pd.to_numeric(df_total["precio_lanzamiento"], errors="coerce").fillna(0.0).round(2)
    df_total["precio_actual"] = pd.to_numeric(df_total["precio_actual"], errors="coerce").fillna(0.0).round(2)
    df_total["descuento_pct"] = pd.to_numeric(df_total["descuento_pct"], errors="coerce").fillna(0).astype(int)
    df_total["moneda"] = df_total["moneda"].fillna("EUR").astype(str).str.strip()
    df_total.loc[df_total["moneda"] == "", "moneda"] = "EUR"
    df_total["fecha_lanzamiento"] = df_total["fecha_lanzamiento"].apply(_limpiar_fecha_lanzamiento)
    df_total["anio_lanzamiento"] = _extraer_anio_lanzamiento(df_total)
    df_total["titulo_norm"] = _normalizar_titulo(df_total["titulo"])
    df_total["ahorro_eur"] = (df_total["precio_lanzamiento"] - df_total["precio_actual"]).clip(lower=0.0).round(2)
    df_total["en_oferta"] = df_total["descuento_pct"] > 0

    # Relleno coherente entre filas del mismo título (mismo juego) solo cuando el campo esté vacío
    # sin sobrescribir jamás valores originales existentes
    for col_relleno in ("genero", "fecha_lanzamiento", "anio_lanzamiento"):
        mapa_valido = (
            df_total.loc[
                df_total[col_relleno].notna() & (df_total[col_relleno].astype(str).str.strip() != ""),
                ["titulo_norm", col_relleno],
            ]
            .drop_duplicates(subset=["titulo_norm"], keep="first")
            .set_index("titulo_norm")[col_relleno]
        )
        faltan = df_total[col_relleno].isna() | (df_total[col_relleno].astype(str).str.strip() == "")
        if faltan.any() and not mapa_valido.empty:
            df_total.loc[faltan, col_relleno] = df_total.loc[faltan, "titulo_norm"].map(mapa_valido)

    df_total["anio_lanzamiento"] = _extraer_anio_lanzamiento(df_total)

    # Una fila por oferta en cada tienda (sin agrupar juegos distintos ni entre tiendas)
    df_total = df_total.drop_duplicates(subset=["id_oferta"], keep="last").reset_index(drop=True)

    ruta_salida.parent.mkdir(parents=True, exist_ok=True)
    df_total.to_csv(ruta_salida, index=False, encoding="utf-8")

    print(f"df_total generado: {len(df_total)} filas | {len(df_total.columns)} columnas")
    print(df_total["plataforma"].value_counts().to_string())
    print(f"Con género unificado válido: {df_total['genero'].notna().sum()} / {len(df_total)}")
    print(f"Con año de lanzamiento válido: {df_total['anio_lanzamiento'].notna().sum()} / {len(df_total)}")
    print(f"Guardado en: {ruta_salida}")
    return df_total


if __name__ == "__main__":
    construir_df_total()