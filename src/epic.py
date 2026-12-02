import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import requests

BASE_DIR = Path(__file__).resolve().parent.parent
RUTA_DF_EPIC = BASE_DIR / "data" / "df_epic.csv"
RUTA_ESTADO_EPIC = BASE_DIR / "data" / "epic_estado.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://store.epicgames.com",
    "Referer": "https://store.epicgames.com/",
}

GRAPHQL_URL = "https://store.epicgames.com/graphql"

SEARCH_STORE_QUERY = """
query searchStoreQuery(
  $country: String!,
  $locale: String!,
  $count: Int!,
  $start: Int!,
  $category: String,
  $sortBy: String,
  $sortDir: String
) {
  Catalog {
    searchStore(
      country: $country
      locale: $locale
      category: $category
      count: $count
      start: $start
      sortBy: $sortBy
      sortDir: $sortDir
    ) {
      paging {
        total
        count
      }
      elements {
        id
        namespace
        title
        offerType
        releaseDate
        pcReleaseDate
        effectiveDate
        categories {
          path
        }
        tags {
          name
          groupName
        }
        seller {
          name
        }
        price(country: $country) {
          totalPrice {
            originalPrice
            discountPrice
            discountPercentage
            currencyCode
          }
        }
      }
    }
  }
}
"""


def _formatear_duracion(segundos: float) -> str:
    total_seg = max(0, int(round(segundos)))
    horas, resto = divmod(total_seg, 3600)
    minutos, segs = divmod(resto, 60)
    if horas > 0:
        return f"{horas}h {minutos}m {segs}s"
    if minutos > 0:
        return f"{minutos}m {segs}s"
    return f"{segs}s"


def _formatear_fecha_lanzamiento(valor: object) -> str | None:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    texto = str(valor).strip()
    if not texto:
        return None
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


def _limpiar_etiqueta_genero(texto: str) -> str:
    """Limpia rutas o nombres de categoría/género como 'games/rpg' o 'Simulation'."""
    limpio = str(texto or "").strip()
    if not limpio:
        return ""
    if "/" in limpio:
        limpio = limpio.split("/")[-1].strip()
    limpio = re.sub(r"[-_]+", " ", limpio).strip()
    return limpio


def _extraer_categorias_y_generos(elemento: dict) -> tuple[str, str]:
    """
    Devuelve:
    - categorias_epic: rutas completas de categories
    - generos_epic: categorías/géneros legibles de juego combinando categories y tags
    """
    rutas_cat: list[str] = []
    etiquetas_genero: list[str] = []
    vistas_genero: set[str] = set()

    for c in elemento.get("categories") or []:
        if not isinstance(c, dict):
            continue
        path_val = str(c.get("path") or "").strip()
        if path_val:
            rutas_cat.append(path_val)
        candidato = _limpiar_etiqueta_genero(path_val)
        if candidato and candidato.lower() not in {
            "games", "game", "edition", "dlc", "addons", "bundle",
            "applications", "spthidden", "notvisible", "consumable", "durable", "demo",
        }:
            clave = candidato.lower()
            if clave not in vistas_genero:
                vistas_genero.add(clave)
                etiquetas_genero.append(candidato)

    for t in elemento.get("tags") or []:
        if not isinstance(t, dict):
            continue
        tag_name = str(t.get("name") or "").strip()
        grupo = str(t.get("groupName") or "").strip().lower()
        candidato = _limpiar_etiqueta_genero(tag_name)
        if not candidato:
            continue
        if grupo in {"", "genre", "genres", "category", "categories", "features"}:
            clave = candidato.lower()
            if clave not in vistas_genero:
                vistas_genero.add(clave)
                etiquetas_genero.append(candidato)

    return ", ".join(rutas_cat), ", ".join(etiquetas_genero)


def _es_elemento_valido(elemento: dict) -> bool:
    titulo = str(elemento.get("title") or "").strip()
    return bool(titulo)


def _cargar_estado_epic() -> dict:
    if not RUTA_ESTADO_EPIC.exists():
        return {}
    try:
        datos = json.loads(RUTA_ESTADO_EPIC.read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except Exception:
        return {}


def _guardar_estado_epic(estado: dict) -> None:
    RUTA_ESTADO_EPIC.parent.mkdir(parents=True, exist_ok=True)
    estado["actualizado_iso"] = datetime.now(timezone.utc).isoformat()
    RUTA_ESTADO_EPIC.write_text(json.dumps(estado, indent=2, ensure_ascii=False), encoding="utf-8")


def _construir_indice_referencia(df_base: pd.DataFrame) -> dict[tuple[str, str], dict]:
    """Crea un diccionario rápido por (namespace_epic, id_epic) para detectar novedades y cambios de precio."""
    if df_base is None or df_base.empty:
        return {}
    if not {"namespace_epic", "id_epic"}.issubset(df_base.columns):
        return {}

    ref: dict[tuple[str, str], dict] = {}
    for _, row in df_base.iterrows():
        ns = str(row.get("namespace_epic") or "").strip()
        eid = str(row.get("id_epic") or "").strip()
        if not ns and not eid:
            continue
        p_orig = pd.to_numeric(row.get("precio_lanzamiento"), errors="coerce")
        p_act = pd.to_numeric(row.get("precio_actual"), errors="coerce")
        dto = pd.to_numeric(row.get("descuento_pct"), errors="coerce")
        ref[(ns, eid)] = {
            "titulo": str(row.get("titulo") or "").strip(),
            "precio_lanzamiento": round(float(p_orig), 2) if pd.notna(p_orig) else 0.0,
            "precio_actual": round(float(p_act), 2) if pd.notna(p_act) else 0.0,
            "descuento_pct": int(dto) if pd.notna(dto) else 0,
            "fecha_lanzamiento": None if pd.isna(row.get("fecha_lanzamiento")) else str(row.get("fecha_lanzamiento") or "").strip(),
            "generos_epic": None if pd.isna(row.get("generos_epic")) else str(row.get("generos_epic") or "").strip(),
        }
    return ref


def _ha_cambiado_registro(previo: dict | None, nuevo: dict) -> bool:
    """Devuelve True si el elemento es nuevo o cambió precio de lanzamiento, precio actual, descuento, título, fecha o géneros."""
    if previo is None:
        return True
    if previo.get("titulo") != str(nuevo.get("titulo") or "").strip():
        return True
    if previo.get("precio_lanzamiento") != round(float(nuevo.get("precio_lanzamiento") or 0.0), 2):
        return True
    if previo.get("precio_actual") != round(float(nuevo.get("precio_actual") or 0.0), 2):
        return True
    if previo.get("descuento_pct") != int(nuevo.get("descuento_pct") or 0):
        return True
    fecha_prev = previo.get("fecha_lanzamiento") or None
    fecha_nueva = nuevo.get("fecha_lanzamiento") or None
    if fecha_prev != fecha_nueva:
        return True
    gen_prev = previo.get("generos_epic") or None
    gen_nuevo = nuevo.get("generos_epic") or None
    if gen_prev != gen_nuevo:
        return True
    return False


def _combinar_epic(df_base: pd.DataFrame, df_actualizaciones: pd.DataFrame) -> pd.DataFrame:
    """
    Combina el histórico con las filas nuevas o modificadas.
    Actualiza precios válidos (incluyendo bajadas a 0.0 por promoción/freebie o subidas)
    y conserva metadatos previos si la nueva respuesta llega vacía.
    """
    if df_base is None or df_base.empty:
        return df_actualizaciones.copy() if df_actualizaciones is not None else pd.DataFrame()
    if df_actualizaciones is None or df_actualizaciones.empty:
        return df_base.copy()

    base = df_base.copy()
    act = df_actualizaciones.copy()

    for df_tmp in (base, act):
        df_tmp["namespace_epic"] = df_tmp["namespace_epic"].fillna("").astype(str).str.strip()
        df_tmp["id_epic"] = df_tmp["id_epic"].fillna("").astype(str).str.strip()

    for col in (
        "offer_type_epic", "vendedor_epic", "categorias_epic",
        "generos_epic", "fecha_lanzamiento", "anio_lanzamiento",
    ):
        if col not in base.columns:
            base[col] = pd.NA
        if col not in act.columns:
            act[col] = pd.NA

    base_idx = base.drop_duplicates(subset=["namespace_epic", "id_epic"], keep="last").set_index(["namespace_epic", "id_epic"])
    act_idx = act.drop_duplicates(subset=["namespace_epic", "id_epic"], keep="last").set_index(["namespace_epic", "id_epic"])

    comunes = base_idx.index.intersection(act_idx.index)
    for col in ("fecha_lanzamiento", "anio_lanzamiento", "vendedor_epic", "categorias_epic", "generos_epic", "offer_type_epic"):
        nulos_en_act = act_idx.loc[comunes, col].isna() | (act_idx.loc[comunes, col].astype(str).str.strip() == "")
        ids_preservar = comunes[nulos_en_act]
        if len(ids_preservar) > 0:
            act_idx.loc[ids_preservar, col] = base_idx.loc[ids_preservar, col]

    sin_modificar = base_idx.drop(index=comunes, errors="ignore")
    combinado = pd.concat([sin_modificar, act_idx], axis=0).reset_index()
    return combinado.drop_duplicates(subset=["namespace_epic", "id_epic"], keep="last").reset_index(drop=True)


def _post_graphql(
    session: requests.Session,
    query: str,
    variables: dict,
    pagina: int,
    start: int,
    max_reintentos: int = 4,
) -> dict | None:
    for intento in range(max_reintentos):
        try:
            resp = session.post(
                GRAPHQL_URL,
                json={"query": query, "variables": variables},
                timeout=25,
            )
            if resp.status_code == 429:
                espera = min(90, 8 * (2 ** intento))
                print(f"   [Epic] Rate limit (429) en pág. {pagina} (start={start}). Esperando {espera}s...")
                time.sleep(espera)
                continue
            if resp.status_code >= 500:
                espera = min(30, 3 * (intento + 1))
                print(f"   [Epic] HTTP {resp.status_code} en pág. {pagina} (start={start}). Reintentando en {espera}s...")
                time.sleep(espera)
                continue
            if not resp.ok:
                detalle = resp.text[:250].replace("\n", " ")
                print(f"   [Epic] HTTP {resp.status_code} en pág. {pagina} (start={start}): {detalle}")
                if resp.status_code in (400, 403, 404):
                    return None
                time.sleep(2)
                continue
            return resp.json() or {}
        except Exception as exc:
            espera = min(30, 2.5 * (intento + 1))
            print(f"   [Epic] Error de red en pág. {pagina} (start={start}, intento {intento + 1}/{max_reintentos}): {exc}")
            time.sleep(espera)
    return None


def _extraer_precio_seguro(elemento: dict) -> tuple[float, float, int, str]:
    """
    Extrae (precio_lanzamiento, precio_actual, descuento_pct, moneda) de forma defensiva.
    Si el resolver de price falló para un elemento concreto (ej. memoSandboxData),
    devuelve 0.0 / 0.0 / 0 / 'EUR' sin tumbar el resto del elemento ni de la página.
    """
    precio_obj = elemento.get("price")
    if not isinstance(precio_obj, dict):
        return 0.0, 0.0, 0, "EUR"
    tp = precio_obj.get("totalPrice")
    if not isinstance(tp, dict):
        return 0.0, 0.0, 0, "EUR"

    orig_raw = tp.get("originalPrice")
    disc_raw = tp.get("discountPrice")
    try:
        orig_eur = round(float(orig_raw or 0) / 100.0, 2)
    except (TypeError, ValueError):
        orig_eur = 0.0
    try:
        disc_eur = round(float(disc_raw or 0) / 100.0, 2)
    except (TypeError, ValueError):
        disc_eur = 0.0

    moneda = str(tp.get("currencyCode") or "EUR").strip() or "EUR"
    dto = int(round(((orig_eur - disc_eur) / orig_eur) * 100)) if orig_eur > 0 else 0
    return orig_eur, disc_eur, dto, moneda


def _descargar_pasada_epic(
    session: requests.Session,
    country: str,
    locale: str,
    category: str | None,
    sort_by: str,
    sort_dir: str,
    ids_ya_vistos: set[tuple[str, str]],
    indice_referencia: dict[tuple[str, str], dict],
    df_acumulado: pd.DataFrame,
    ruta_salida: Path,
    estado: dict,
    clave_pasada: str,
    start_inicial: int = 0,
    tamano_pagina: int = 50,
    pausa_segundos: float = 0.25,
    max_reintentos_graphql: int = 3,
    guardar_cada_paginas: int = 5,
    parada_temprana_sin_cambios: bool = False,
    max_paginas_sin_cambios: int = 12,
) -> tuple[pd.DataFrame, bool, int]:
    """
    Ejecuta una pasada paginando searchStoreQuery con guardado incremental por páginas.
    - Si GraphQL devuelve errores parciales pero incluye elements en data.Catalog.searchStore,
      procesa los elementos disponibles en vez de abortar la pasada.
    - Si una página falla repetidamente sin elements útiles, registra el start omitido y avanza
      en lugar de quedar atrapada en un bucle infinito de reintentos.
    """
    registros_buffer: list[dict] = []
    start = int(start_inicial)
    total_estimado: int | None = None
    pagina = start // max(1, tamano_pagina)
    reintentos_graphql_actual = 0
    completada = False
    paginas_sin_cambios = 0
    cambios_en_pasada = 0

    print(f"-> [Epic] Pasada ({clave_pasada}, category={category!r}, sort={sort_by} {sort_dir}) desde start={start}...")

    while True:
        pagina += 1
        variables = {
            "country": country,
            "locale": locale,
            "count": tamano_pagina,
            "start": start,
            "category": category,
            "sortBy": sort_by,
            "sortDir": sort_dir,
        }

        payload = _post_graphql(session, SEARCH_STORE_QUERY, variables, pagina, start)
        if payload is None:
            print(f"   [Epic] Fallo definitivo de red/HTTP en pág. {pagina} (start={start}). Saltando bloque y continuando...")
            estado.setdefault("starts_omitidos", []).append({"pasada": clave_pasada, "start": start, "motivo": "http_error"})
            start += tamano_pagina
            if total_estimado is not None and start >= total_estimado:
                completada = True
                break
            continue

        search_store = (
            (payload.get("data") or {})
            .get("Catalog", {})
            .get("searchStore")
        )
        elementos = search_store.get("elements") if isinstance(search_store, dict) else None

        if payload.get("errors"):
            if isinstance(elementos, list) and len(elementos) > 0:
                print(
                    f"   [Epic] Aviso GraphQL parcial en pág. {pagina} (start={start}); "
                    f"procesando {len(elementos)} elementos con extracción segura."
                )
                reintentos_graphql_actual = 0
            elif reintentos_graphql_actual < max_reintentos_graphql:
                reintentos_graphql_actual += 1
                espera_gql = min(20.0, 2.0 * reintentos_graphql_actual)
                print(
                    f"   [Epic] Error GraphQL en pág. {pagina} (start={start}). "
                    f"Reintento {reintentos_graphql_actual}/{max_reintentos_graphql} en {espera_gql:.1f}s..."
                )
                pagina -= 1
                time.sleep(espera_gql)
                continue
            else:
                primer_err = payload["errors"][0].get("message", "") if isinstance(payload["errors"], list) and payload["errors"] else str(payload["errors"])
                print(
                    f"   [Epic] Error GraphQL persistente en start={start} ({primer_err[:120]}). "
                    "Omitiendo página y avanzando..."
                )
                estado.setdefault("starts_omitidos", []).append({
                    "pasada": clave_pasada,
                    "start": start,
                    "motivo": primer_err[:200],
                })
                reintentos_graphql_actual = 0
                start += tamano_pagina
                if total_estimado is not None and start >= total_estimado:
                    completada = True
                    break
                continue

        reintentos_graphql_actual = 0

        if not isinstance(search_store, dict):
            print(f"   [Epic] Respuesta sin Catalog.searchStore en start={start}. Avanzando...")
            start += tamano_pagina
            if total_estimado is not None and start >= total_estimado:
                completada = True
                break
            continue

        if total_estimado is None:
            paging = search_store.get("paging") or {}
            if paging.get("total") is not None:
                total_estimado = int(paging["total"])
            print(f"   [Epic] ({clave_pasada}) Total estimado: {total_estimado}")

        elementos = elementos or []
        if len(elementos) == 0:
            completada = True
            break

        cambios_en_pagina = 0
        for el in elementos:
            if not isinstance(el, dict) or not _es_elemento_valido(el):
                continue

            item_id = str(el.get("id") or "").strip()
            namespace = str(el.get("namespace") or "").strip()
            clave_unica = (namespace, item_id)

            orig_eur, disc_eur, dto, moneda = _extraer_precio_seguro(el)
            titulo = str(el.get("title") or "").strip()
            offer_type = str(el.get("offerType") or "").strip()
            vendedor = str(((el.get("seller") or {}).get("name")) or "").strip()

            fecha_raw = (
                el.get("pcReleaseDate")
                or el.get("releaseDate")
                or el.get("effectiveDate")
            )
            fecha_lan = _formatear_fecha_lanzamiento(fecha_raw)
            anio_lan = _extraer_anio_lanzamiento(fecha_raw)

            categorias_str, generos_str = _extraer_categorias_y_generos(el)

            registro = {
                "id_epic": item_id,
                "namespace_epic": namespace,
                "titulo": titulo,
                "plataforma": "Epic",
                "offer_type_epic": offer_type,
                "vendedor_epic": vendedor,
                "categorias_epic": categorias_str,
                "generos_epic": generos_str,
                "precio_lanzamiento": orig_eur,
                "precio_actual": disc_eur,
                "descuento_pct": dto,
                "moneda": moneda,
                "fecha_lanzamiento": fecha_lan,
                "anio_lanzamiento": anio_lan,
            }

            ya_visto_en_sesion = clave_unica in ids_ya_vistos
            previo = indice_referencia.get(clave_unica)
            es_nuevo_o_modificado = _ha_cambiado_registro(previo, registro)

            if ya_visto_en_sesion and not es_nuevo_o_modificado:
                continue

            ids_ya_vistos.add(clave_unica)
            if es_nuevo_o_modificado:
                registros_buffer.append(registro)
                indice_referencia[clave_unica] = {
                    "titulo": titulo,
                    "precio_lanzamiento": orig_eur,
                    "precio_actual": disc_eur,
                    "descuento_pct": dto,
                    "fecha_lanzamiento": fecha_lan,
                    "generos_epic": generos_str,
                }
                cambios_en_pagina += 1
                cambios_en_pasada += 1

        start += len(elementos)

        if cambios_en_pagina == 0:
            paginas_sin_cambios += 1
        else:
            paginas_sin_cambios = 0

        if pagina % guardar_cada_paginas == 0:
            if registros_buffer:
                df_acumulado = _combinar_epic(df_acumulado, pd.DataFrame(registros_buffer))
                ruta_salida.parent.mkdir(parents=True, exist_ok=True)
                df_acumulado.to_csv(ruta_salida, index=False, encoding="utf-8")
                registros_buffer.clear()
            estado.setdefault("pasadas", {})[clave_pasada] = {
                "start": start,
                "completada": False,
            }
            _guardar_estado_epic(estado)

        if pagina == 1 or pagina % 10 == 0 or cambios_en_pagina > 0:
            total_txt = str(total_estimado) if total_estimado is not None else "?"
            print(
                f"   [Pág. {pagina}] Procesados hasta {min(start, total_estimado or start)}/{total_txt} | "
                f"Nuevos/modificados en pág.: {cambios_en_pagina} | Acumulados cambios: {cambios_en_pasada}"
            )

        if parada_temprana_sin_cambios and paginas_sin_cambios >= max_paginas_sin_cambios:
            print(
                f"   [Epic] Corte incremental en '{clave_pasada}': "
                f"{paginas_sin_cambios} páginas consecutivas sin novedades ni cambios."
            )
            completada = True
            break

        if total_estimado is not None and start >= total_estimado:
            completada = True
            break

        time.sleep(pausa_segundos)

    if registros_buffer:
        df_acumulado = _combinar_epic(df_acumulado, pd.DataFrame(registros_buffer))
        ruta_salida.parent.mkdir(parents=True, exist_ok=True)
        df_acumulado.to_csv(ruta_salida, index=False, encoding="utf-8")

    estado.setdefault("pasadas", {})[clave_pasada] = {
        "start": 0 if completada else start,
        "completada": completada,
    }
    _guardar_estado_epic(estado)

    return df_acumulado, completada, cambios_en_pasada


def descargar_df_epic(
    country: str = "ES",
    locale: str = "es-ES",
    incluir_resto_catalogo: bool = True,
    doble_orden_paginacion: bool = True,
    forzar_reinicio: bool = False,
    solo_recientes_incremental: bool = True,
    max_paginas_sin_cambios: int = 12,
    tamano_pagina: int = 50,
    pausa_segundos: float = 0.25,
    max_reintentos_graphql: int = 3,
    guardar_cada_paginas: int = 5,
    ruta_salida: Path = RUTA_DF_EPIC,
) -> pd.DataFrame:
    """
    Descarga y actualiza todo el catálogo de Epic Games (incluyendo OTHERS y resto del catálogo)
    detectando incorporaciones y cambios de precios/descuentos/metadatos sobre el CSV previo.
    """
    t_inicio_perf = time.perf_counter()
    ts_inicio = int(time.time())
    session = requests.Session()
    session.headers.update(HEADERS)

    estado = {} if forzar_reinicio else _cargar_estado_epic()
    pasadas_estado = estado.get("pasadas") or {}

    df_epic = pd.DataFrame()
    if ruta_salida.exists():
        try:
            df_epic = pd.read_csv(ruta_salida)
        except Exception:
            df_epic = pd.DataFrame()

    tiene_historico = not df_epic.empty and {"namespace_epic", "id_epic"}.issubset(df_epic.columns)
    modo_incremental_rapido = (not forzar_reinicio) and solo_recientes_incremental and tiene_historico

    if modo_incremental_rapido:
        ultima_iso = estado.get("ultima_descarga_iso") or "CSV previo existente"
        print(f"-> [Epic] Modo actualización incremental activo (base: {ultima_iso}).")
    else:
        print("-> [Epic] Modo descarga completa / reanudación de catálogo.")

    ids_vistos: set[tuple[str, str]] = set()
    if tiene_historico:
        for ns, eid in zip(
            df_epic["namespace_epic"].fillna("").astype(str).str.strip(),
            df_epic["id_epic"].fillna("").astype(str).str.strip(),
        ):
            if ns or eid:
                ids_vistos.add((ns, eid))
        print(f"-> [Epic] Cargados {len(ids_vistos)} elementos previos desde {ruta_salida}.")

    indice_referencia = _construir_indice_referencia(df_epic)

    if modo_incremental_rapido:
        plan_pasadas: list[tuple[str, str | None, str, str, bool]] = [
            ("juegos_fecha_desc", "games", "releaseDate", "DESC", True),
        ]
        if incluir_resto_catalogo:
            plan_pasadas.append(("resto_fecha_desc", None, "releaseDate", "DESC", True))
            if doble_orden_paginacion:
                plan_pasadas.append(("resto_titulo_asc", None, "title", "ASC", False))
    else:
        plan_pasadas = [
            ("juegos_fecha_desc", "games", "releaseDate", "DESC", False),
        ]
        if doble_orden_paginacion:
            plan_pasadas.append(("juegos_titulo_asc", "games", "title", "ASC", False))

        if incluir_resto_catalogo:
            plan_pasadas.append(("resto_fecha_desc", None, "releaseDate", "DESC", False))
            if doble_orden_paginacion:
                plan_pasadas.append(("resto_titulo_asc", None, "title", "ASC", False))

    total_cambios_sesion = 0
    todas_ok = True

    try:
        for clave_pasada, categoria, sort_by, sort_dir, parada_temprana in plan_pasadas:
            info_pasada = pasadas_estado.get(clave_pasada) or {}
            if not forzar_reinicio and not modo_incremental_rapido and info_pasada.get("completada"):
                print(f"-> [Epic] Pasada '{clave_pasada}' ya completada previamente. Saltando.")
                continue

            start_inicial = 0 if (forzar_reinicio or modo_incremental_rapido) else int(info_pasada.get("start") or 0)
            df_epic, ok_pasada, cambios_pasada = _descargar_pasada_epic(
                session=session,
                country=country,
                locale=locale,
                category=categoria,
                sort_by=sort_by,
                sort_dir=sort_dir,
                ids_ya_vistos=ids_vistos,
                indice_referencia=indice_referencia,
                df_acumulado=df_epic,
                ruta_salida=ruta_salida,
                estado=estado,
                clave_pasada=clave_pasada,
                start_inicial=start_inicial,
                tamano_pagina=tamano_pagina,
                pausa_segundos=pausa_segundos,
                max_reintentos_graphql=max_reintentos_graphql,
                guardar_cada_paginas=guardar_cada_paginas,
                parada_temprana_sin_cambios=parada_temprana,
                max_paginas_sin_cambios=max_paginas_sin_cambios,
            )
            total_cambios_sesion += cambios_pasada

            if not ok_pasada:
                todas_ok = False
                print(f"-> [Epic] La pasada '{clave_pasada}' terminó con incidencias parciales.")
    except KeyboardInterrupt:
        todas_ok = False
        print("\n-> [Epic] Ejecución interrumpida por el usuario. Progreso y checkpoint guardados.")

    if not df_epic.empty:
        df_epic = df_epic.drop_duplicates(subset=["namespace_epic", "id_epic"], keep="last").reset_index(drop=True)
        ruta_salida.parent.mkdir(parents=True, exist_ok=True)
        df_epic.to_csv(ruta_salida, index=False, encoding="utf-8")

    if todas_ok and not df_epic.empty:
        estado["ultima_descarga_ok"] = True
        estado["ultima_descarga_ts"] = ts_inicio
        estado["ultima_descarga_iso"] = datetime.fromtimestamp(ts_inicio, tz=timezone.utc).isoformat()
        pasadas_actuales = estado.setdefault("pasadas", {})
        for p in plan_pasadas:
            pasadas_actuales[p[0]] = {"start": 0, "completada": False}
        _guardar_estado_epic(estado)
        print("-> [Epic] Actualización completada correctamente.")
    else:
        estado["ultima_descarga_ok"] = False
        _guardar_estado_epic(estado)

    duracion_str = _formatear_duracion(time.perf_counter() - t_inicio_perf)
    print("\n--- RESUMEN df_epic ---")
    print(f"Tiempo invertido: {duracion_str}")
    print(f"Registros nuevos/modificados en esta sesión: {total_cambios_sesion}")
    print(f"Filas totales: {len(df_epic)}")
    if not df_epic.empty:
        print(f"Columnas: {list(df_epic.columns)}")
        print(df_epic.head(10).to_string(index=False))
    print(f"-> Guardado en: {ruta_salida}")
    return df_epic


if __name__ == "__main__":
    descargar_df_epic(
        incluir_resto_catalogo=True,
        doble_orden_paginacion=True,
        forzar_reinicio=False,
        solo_recientes_incremental=True,
    )