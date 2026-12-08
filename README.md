# 🎮 Compra Inteligente (v1.0)

Aplicación interactiva desarrollada en **Python** y **Streamlit** para comparar, filtrar y analizar precios, descuentos y valoraciones de videojuegos entre **Steam** y **Epic Games Store**, integrando estadísticas globales, exportación de informes y consulta de reseñas mediante la API de **RAWG.io**.

---

## ✨ Novedades de la versión 1.0

* **Interfaz renovada y flujo de navegación optimizado:**
  * Pantalla de inicio con carátula y barra lateral fija con controles rápidos de acceso a **Estadísticas**, **Buscar** y **Opiniones**.
  * Vista principal estable: los resultados y paneles no se alteran mientras ajustas filtros hasta pulsar explícitamente los botones de acción.
* **Búsqueda y filtrado avanzado:**
  * Búsqueda por palabras clave en el título, selección múltiple de plataformas (**Steam** y **Epic**), filtrado por géneros normalizados, rango de precio actual (€), rango de año de lanzamiento, filtro **En oferta** y filtro **Próximamente**.
  * Botones individuales y globales de restablecimiento (`↺`), ordenación por cualquier columna y paginación de resultados (50 títulos por página).
  * Acceso directo a la ficha oficial del juego en Steam o Epic Games Store y exportación de búsquedas a **CSV**.
* **Módulo de Estadísticas Globales (`stats.py`) e Informes PDF:**
  * Análisis comparativo de precios (> 0 €), tramos de descuento, juegos compartidos entre Steam y Epic, lanzamientos futuros y distribución por géneros.
  * Generación y descarga directa de **informes completos en PDF** con tablas y gráficos.
* **Modo Opiniones (integración con RAWG.io):**
  * Consulta en tiempo real de puntuación media, número de valoraciones, reseñas, nota de Metacritic y desglose porcentual por categoría (*Excepcional*, *Recomendado*, *Regular*, *Malo*).
* **Pipeline modular de extracción y actualización de datos:**
  * Scripts independientes para descarga y carga por plataforma (`steam.py`, `carga_steam.py`, `epic.py`, `carga_epic.py`), orquestación (`carga.py`) y consolidación del catálogo unificado (`crea_df_total.py`).

---

## 📁 Estructura del proyecto

```text
compra-inteligente/
├── data/
│   ├── df_epic.csv          # Catálogo extraído de Epic Games Store
│   ├── df_steam.csv         # Catálogo extraído de Steam
│   └── df_total.csv         # Dataset unificado y normalizado
├── src/
│   ├── app.py               # Aplicación principal web en Streamlit
│   ├── caratula.jpg         # Imagen de portada de la aplicación
│   ├── carga.py             # Orquestador general de actualización de datos
│   ├── carga_epic.py        # Proceso de carga y actualización de Epic
│   ├── carga_steam.py       # Proceso de carga y actualización de Steam
│   ├── crea_df_total.py     # Unión y normalización de df_steam.csv y df_epic.csv
│   ├── epic.py              # Scraper / cliente de datos de Epic Games Store
│   ├── stats.py             # Módulo de cálculo y visualización de estadísticas globales
│   └── steam.py             # Scraper / cliente de datos de Steam
├── README.md
└── requirements.txt
```

---

## 🛠️ Instalación y requisitos

1. **Clonar el repositorio:**
   ```bash
   git clone https://github.com/TU_USUARIO/compra-inteligente.git
   cd compra-inteligente
   ```

2. **Crear y activar un entorno virtual (recomendado):**
   ```bash
   python -m venv .venv
   # En Windows:
   .venv\Scripts\activate
   # En Linux / macOS:
   source .venv/bin/activate
   ```

3. **Instalar las dependencias:**
   ```bash
   pip install -r requirements.txt
   ```

---

## 🚀 Uso

### 1. Ejecutar la aplicación web
Desde la carpeta raíz del proyecto, lanza Streamlit apuntando a `src/app.py`:

```bash
streamlit run src/app.py
```

### 2. Actualizar los catálogos de datos (opcional)
El repositorio incluye los archivos CSV preprocesados en `data/`. Si deseas volver a descargar o reconstruir los catálogos desde las tiendas:

```bash
# Actualizar catálogos de Steam y Epic
python src/carga.py

# Regenerar el dataset unificado df_total.csv
python src/crea_df_total.py
```

---

## 📦 Dependencias principales

* **Streamlit** — Interfaz web interactiva.
* **Pandas** — Procesamiento, filtrado y análisis tabular de los catálogos.
* **Requests** — Peticiones HTTP a las APIs de Steam, Epic y RAWG.io.
* **Matplotlib / Plotly** — Visualización de gráficos y generación de informes PDF multipágina.