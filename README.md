# Compra Inteligente — Comparador Multiplataforma y Análisis del Mercado de Videojuegos en PC

**Compra Inteligente** es una aplicación web interactiva desarrollada con **Python** y **Streamlit** que consolida, limpia y analiza los catálogos digitales de **Steam** y **Epic Games Store**, permitiendo comparar precios en tiempo real, filtrar ofertas, consultar valoraciones externas mediante la **API de RAWG** y explorar estadísticas globales del sector con gráficos interactivos en **Plotly**.

---

## Funcionalidades Principales

* **Buscador Multiplataforma con Filtros Avanzados:**
  * Filtrado por palabras clave en el título, plataforma (`Steam`, `Epic`), géneros unificados en español, rango de precio actual (`0 € – 1999 €`), año de lanzamiento (`1990 – 2100`), títulos en oferta y próximos lanzamientos.
  * Botones rápidos de reinicio individual (`↺`) y global para todos los controles.
  * Tabla interactiva ordenable por cualquier columna (*Título, Plataforma, Género, Precio lanzamiento, Precio actual, Descuento, Fecha y Año*) con acceso directo a la ficha oficial de cada tienda.
* **Estadísticas Globales del Mercado (4 Pestañas Analíticas):**
  * **1. Precios y Ofertas (General):** Comparativa de precio medio, mediana y moda (`> 0 €`), distribución porcentual por tramos de descuento y cuota de títulos rebajados.
  * **2. Mismo Juego en Ambas Plataformas:** Diagrama de dispersión Steam vs. Epic con línea de paridad y análisis de asimetría de ofertas cruzadas.
  * **3. Juegos Futuros (`> 2026`):** Volumen de lanzamientos previstos por año y porcentaje de títulos que ya cuentan con precio fijado.
  * **4. Géneros:** Diagrama de árbol jerárquico (*Treemap*) con el reparto por género y plataforma.
* **Opiniones y Valoraciones en Tiempo Real (RAWG API):**
  * Consulta dinámica de puntuación media, número total de valoraciones, reseñas, nota de Metacritic y desglose porcentual por categoría al seleccionar cualquier título desde los resultados.
* **Exportación de Datos e Informes:**
  * **Exportación CSV:** Descarga de los resultados filtrados y ordenados en formato compatible con Excel (`data/busqueda_DD-MM-AAAA_HH-MM.csv`).
  * **Informe Ejecutivo PDF:** Generación multipágina en A4 apaisado con métricas resumen, tablas y gráficas estadísticas (`data/informe_estadisticas_globales.pdf`).

---

## Estructura del Repositorio

```text
compra-inteligente/
├── requirements.txt                # Dependencias mínimas del proyecto
├── README.md                       # Documentación principal del repositorio
├── data/                           # Almacén de datos, estados y exportaciones
│   ├── df_total.csv                # Dataset maestro unificado (Steam + Epic)
│   ├── df_steam.csv                # Catálogo extraído de Steam
│   ├── df_epic.csv                 # Catálogo extraído de Epic Games Store
│   ├── steam_estado.json           # Control incremental de ejecución de Steam
│   ├── steam_cola_pendientes.json  # Cola de reanudación ante rate-limits
│   ├── epic_estado.json            # Control incremental de ejecución de Epic
│   └── ...                         # CSV de búsquedas guardadas e informes PDF
└── src/                            # Código fuente modular
    ├── app.py                      # Aplicación principal Streamlit (UI y lógica)
    ├── stats.py                    # Motor de cálculo estadístico y gráficos Plotly
    ├── carga.py                    # Orquestador ETL completo
    ├── crea_df_total.py            # Limpieza, normalización y unión de catálogos
    ├── steam.py                    # Conector incremental con Steam Web/Store API
    └── epic.py                     # Conector paginado con Epic Games GraphQL API
```

---

## Instalación y Ejecución Local

1. **Clonar el repositorio:**
   ```bash
   git clone https://github.com/TU_USUARIO/compra-inteligente.git
   cd compra-inteligente
   ```

2. **Instalar las dependencias:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Ejecutar la aplicación web:**
   ```bash
   streamlit run src/app.py
   ```

4. *(Opcional)* **Actualizar los catálogos de datos desde las APIs:**
   ```bash
   python src/carga.py
   ```

---

## ☁️ Despliegue en Streamlit Community Cloud

Para desplegar esta aplicación en [Streamlit Community Cloud](https://share.streamlit.io/):
* **Repository:** `TU_USUARIO/compra-inteligente`
* **Branch:** `main`
* **Main file path:** `src/app.py`

---

## Fuentes de Datos Utilizadas

* **Steam Web API & Storefront API:** Listado incremental de aplicaciones (`IStoreService/GetAppList/v1`) y detalles de precios, descuentos, géneros y fechas (`store.steampowered.com/api/appdetails`).
* **Epic Games Store GraphQL API:** Catálogo comercial español (`store.epicgames.com/graphql`, consulta `searchStoreQuery`).
* **RAWG Video Games Database API:** Estadísticas de valoración comunitaria y Metacritic (`api.rawg.io/api`).