# Biblioteca musical local

El servidor puede catalogar plugins instalados, presets de FL Studio/Serum y
samples locales. El escáner solo lee nombres de archivos, rutas y metadatos
filesystem; no abre proyectos, presets ni audio, y no modifica FL Studio.

## Herramientas MCP

- `fl_library_index`: escanea los directorios conocidos y actualiza el índice
  SQLite local. El índice almacena nombres, rutas, metadatos y, si se solicita,
  vectores de texto; nunca copia los archivos multimedia.
- `fl_library_status`: consulta el número de elementos indexados sin recorrer
  de nuevo las carpetas.
- `fl_library_search`: busca plugins, presets y samples. Si hay embeddings
  locales disponibles, combina similitud semántica y coincidencia léxica. Si
  no, informa que usa solo búsqueda léxica. Las puntuaciones sirven para
  ordenar resultados; no son probabilidades calibradas.

Las descripciones semánticas se generan a partir del nombre del elemento, del
plugin y de los nombres de sus carpetas. No describen el sonido real del sample
ni el contenido binario del preset.

## Búsqueda semántica opcional

La búsqueda léxica funciona sin dependencias adicionales. Para habilitar
embeddings locales, instala el extra:

```powershell
python -m pip install -e ".[library-semantic]"
```

Después, llama a `fl_library_index(build_semantic=true)`. No se descargará
ningún modelo automáticamente. En la primera ejecución, autoriza la descarga
explícitamente con `allow_model_download=true`; el modelo multilingüe se guarda
localmente y las búsquedas posteriores no acceden a servicios externos. Los
nombres, rutas y descripciones de tu biblioteca nunca se envían a un servicio
remoto.

Si ejecutas el servidor desde el checkout del plugin Claude, instala el extra
en su proyecto con `uv sync --project claude-plugin --extra library-semantic`.

Para consultar candidatos:

```text
fl_library_search(query="warm evolving pad", kinds=["preset", "sample"])
```

Para limitar la búsqueda a presets de un plugin:

```text
fl_library_search(query="bright pluck", kinds=["preset"], plugin_filter="Serum")
```

## Directorios y persistencia

El descubrimiento incluye la base de plugins instalada de FL Studio, las
carpetas de presets de FL Studio y Serum y las carpetas estándar de samples
bajo los directorios de datos de Image-Line. Para añadir carpetas de samples
propias, define `FLSTUDIO_MCP_SAMPLE_DIRS` como una lista separada por el
separador de rutas del sistema (`;` en Windows, `:` en macOS).

El índice se guarda en `~/.flstudio-mcp/library.sqlite3`. Puedes cambiarlo con
`FLSTUDIO_MCP_LIBRARY_DB`; `FLSTUDIO_MCP_CACHE_DIR` cambia la raíz de caché,
incluida la caché local del modelo. Ejecuta de nuevo `fl_library_index` para
reflejar cambios en los directorios.

La indexación puede tomar tiempo en bibliotecas grandes. No analiza audio,
genera previews ni intenta cargar presets en FL Studio. Para recomendar y
cargar un preset, combina la búsqueda con los flujos GUI existentes y confirma
el resultado en FL Studio.
