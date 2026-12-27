# GUI Automation Engine (Fases 1-3)

Motor de automatización gráfica verificable para **FL Studio AI** sobre Windows, diseñado como complemento al control nativo MIDI SysEx cuando la API oficial de FL Studio no expone una operación.

## Principio operativo

1. **Priorizar el MCP nativo:** cualquier operación soportada por MIDI SysEx (`mixer`, `channels`, `patterns`, `plugin_set_param`, `transport`, `mix_doctor`) debe seguir usando las herramientas nativas.
2. **Priorizar UIA > OCR > Visión > Coordenadas relativas:** nunca depender de coordenadas absolutas de pantalla si existe control accesible UIA o etiqueta OCR.
3. **Verificación obligatoria:** ninguna acción GUI se considera exitosa solo por enviar el evento; el sistema comprueba foco, ausencia de diálogos modales inesperados y cambio visual / estado resultante.

## Arquitectura de módulos

```text
src/fl_studio_mcp/
├── engines/gui/
│   ├── config.py            # GUIConfig (env FLSTUDIO_GUI_* + defaults)
│   ├── exceptions.py        # Jerarquía GUIError con códigos estructurados
│   ├── models.py            # WindowInfo, UIElementInfo, CaptureResult, DiffResult, OCRItem, GUIActionResult
│   ├── protocols.py         # Interfaces Protocol para inyección de dependencias y mocks
│   ├── window_manager.py    # Win32 + DWM rect + DPI + AttachThreadInput focus + diálogos + pywinauto UIA
│   ├── input_controller.py  # Ratón/teclado con Virtual-Key / SendInput Unicode y guardas de seguridad
│   ├── vision.py            # Captura de ventana/ROI, comparación por diff de píxeles y matchTemplate OpenCV
│   ├── ocr.py               # Preprocesado dark-UI + backend intercambiable (RapidOCR por defecto)
│   └── workflows/
│       ├── runner.py        # WorkflowEngine: precondición -> captura -> acción -> espera -> verificación
│       ├── health_check.py  # Flujo E2E Fase 1
│       ├── plugin_loader.py # Abrir Plugin Picker y cargar un plugin instalado
│       └── preset_loader.py # Abrir un preset browser y seleccionar un preset catalogado
└── tools/
    └── gui.py               # Adaptadores MCP fl_gui_* registrados en server.py
```

## Herramientas MCP registradas

- `fl_gui_get_window_info`: estado de ejecución, HWND, PID, geometría DWM, DPI, foco, ventanas secundarias/modales y controles UIA opcionales.
- `fl_gui_focus_window`: restaura si está minimizada y lleva FL Studio al primer plano verificando `GetForegroundWindow`.
- `fl_gui_screenshot`: captura la ventana de FL o una ROI relativa `[x, y, w, h]` en `~/.flstudio-mcp/shots/`.
- `fl_gui_find_text`: extrae textos visibles con OCR o busca un texto devolviendo coordenadas relativas centradas y confianza.
- `fl_gui_find_image`: localiza una plantilla PNG dentro de la ventana de FL mediante OpenCV `TM_CCOEFF_NORMED`.
- `fl_gui_click` / `fl_gui_double_click`: clic/doble clic resolviendo objetivo por `uia_title` > `text` (OCR) > `(x, y)` con verificación visual opcional.
- `fl_gui_move_mouse`, `fl_gui_scroll`, `fl_gui_press_key`, `fl_gui_hotkey`, `fl_gui_type_text`: acciones protegidas contra pérdida de foco, diálogos modales, coordenadas fuera de ventana y atajos destructivos sin confirmación (`confirmed=True`).
- `fl_gui_load_plugin`: valida el plugin contra la base instalada, abre el Plugin Picker (`F8`), busca por nombre exacto y verifica visual/nativamente cuando es posible. Requiere `confirmed=True`.
- `fl_gui_load_preset`: valida el preset en carpetas FL/Serum, localiza el plugin y el menú visible de presets, selecciona el resultado exacto y reporta verificación visual/nativa por separado. Requiere `confirmed=True`.
- `fl_gui_inspect_plugin_controls`: enumera controles UIA visibles de una ventana secundaria cuyo título identifica de forma exacta al plugin. Para parámetros nativos, usa primero `fl_plugin_get_params` o `fl_plugin_find_params`.
- `fl_gui_set_plugin_control`: alternativa de último recurso para un control UIA único que exponga `RangeValue`, su valor actual y sus límites. Comprueba el plugin/slot nativo, requiere `confirmed=True` y verifica el valor con una lectura UIA independiente después de escribirlo. `dry_run=True` no envía entrada ni modifica el proyecto.
- `fl_gui_verify_workflow`: ejecuta el flujo de verificación end-to-end de la Fase 1.

## Instalación en Windows

```bat
.venv\Scripts\python.exe -m pip install -e ".[dev,gui]"
```

Variables de entorno opcionales:

- `FLSTUDIO_GUI_TIMEOUT_S` (default `5.0`)
- `FLSTUDIO_GUI_VERIFY_DIFF_THRESHOLD` (default `0.002`)
- `FLSTUDIO_GUI_OCR_MIN_CONFIDENCE` (default `0.45`)
- `FLSTUDIO_GUI_OCR_UPSCALE` (default `2.0`)
- `FLSTUDIO_GUI_REQUIRE_FOCUS` (`true` por defecto)
- `FLSTUDIO_GUI_FAIL_ON_DIALOG` (`true` por defecto)

## Pruebas

- **Suite automatizada sin FL Studio:**
  ```bat
  .venv\Scripts\python.exe -m pytest tests/test_gui_engine.py tests/test_gui_tools.py
  ```
- **Prueba de integración manual con FL Studio abierto:**
  1. Abre FL Studio en Windows y carga un proyecto (sin diálogos modales abiertos).
  2. Ejecuta:
     ```bat
     .venv\Scripts\python.exe scripts\manual_gui_smoke.py
     ```
  3. Verifica que `ok` sea `true`, `verification.verified` sea `true`, aparezcan textos en `result.ocr_sample` y el Channel Rack haya alternado (`F6`) y vuelto a su estado inicial.

## GitHub Actions

- `ci.yml` ejecuta lint y pruebas automatizadas en pushes, pull requests y bajo demanda. No requiere una instancia real de FL Studio.
- `release.yml` construye wheel y sdist al publicar una release de GitHub y los adjunta a esa release; no publica en PyPI ni en el MCP Registry oficial.
- `gui-smoke.yml` permite lanzar la prueba visual real desde **Actions > FL Studio GUI smoke > Run workflow** en `main`. Requiere un runner Windows propio con la etiqueta adicional `flstudio`, FL Studio abierto y el runner ejecutándose en la misma sesión de escritorio iniciada. No lo registres como servicio de Windows: el servicio no puede interactuar con la ventana gráfica. La prueba pulsa F6 y restaura la vista; no carga plugins ni altera el proyecto.

## Fase 2: Plugin Picker y presets

La carga GUI es opt-in y requiere confirmación explícita:

```bat
.venv\Scripts\python.exe scripts\manual_phase2_gui.py --plugin "Vital"
.venv\Scripts\python.exe scripts\manual_phase2_gui.py --plugin "Vital" --confirmed
.venv\Scripts\python.exe scripts\manual_phase2_gui.py --plugin "Serum" --preset "Bright Pluck" --confirmed
```

El primer comando es solo `DRY_RUN`. `--confirmed` permite cambiar el proyecto.
El flujo valida el nombre contra la base instalada o el catálogo local de presets,
abre el buscador, exige coincidencias OCR exactas y reporta si la verificación
nativa no pudo confirmar el resultado. No ejecuta carga destructiva ni pisa
proyectos sin confirmación. Al cargar plugins, solo permite temporalmente la
ventana `TPlugListForm` que abre F8; cualquier otro diálogo inesperado sigue
bloqueando la interacción.

## Fase 3: controles de parámetros UIA

El control nativo sigue siendo la ruta preferida: consulta con
`fl_plugin_get_params` / `fl_plugin_find_params` y escribe con
`fl_plugin_set_param`, que verifica mediante lectura nativa. La inspección y
escritura GUI solo cubren controles accesibles que la API nativa no expone o
cuyo intento nativo falló.

`fl_gui_inspect_plugin_controls` requiere el nombre exacto de la ventana del
plugin y opcionalmente su `window_hwnd` de `fl_gui_get_window_info`. Devuelve
nombre, tipo, identificador UIA, geometría visible y el estado/rango que UIA
pueda leer. Si hay varias ventanas candidatas, indica la ambigüedad; no
selecciona la primera. No interpreta knobs dibujados a medida ni convierte OCR
en una escala de parámetro.

`fl_gui_set_plugin_control` requiere `plugin_name`, `control_name`, `track` y
`slot` para comprobar que la ventana y el plugin nativo coinciden. El nombre
del control debe ser una coincidencia visible exacta y única; solo admite un
control UIA `RangeValue` con lectura, límites finitos y escritura habilitada.
El valor debe estar dentro de esos límites publicados. Si el mismo nombre está
expuesto por el control nativo, la herramienta recomienda
`fl_plugin_set_param`; solo se permite probar UIA para ese control con
`native_attempt_failed=True` después de que ese intento nativo haya fallado.
Cada escritura exige `confirmed=True`. Sin confirmación devuelve
`CONFIRMATION_REQUIRED` y el plan; `dry_run=True` devuelve `DRY_RUN` y nunca
envía entrada a FL Studio. No se informa éxito sin lectura UIA posterior
coincidente; controles ausentes, ambiguos, no editables, sin rango comprobable,
ventanas no coincidentes o diálogos inesperados detienen la operación.

### Validación manual de Fase 3 (Windows + FL Studio)

Las pruebas automatizadas usan dobles y no requieren FL Studio. Para validar
el proveedor UIA de un plugin real:

1. Abre un proyecto de prueba y una ventana de plugin conocida; cierra los
   diálogos modales.
2. Ejecuta `fl_gui_get_window_info` y confirma el título/HWND del plugin.
3. Ejecuta primero `fl_plugin_get_params`; si el control es nativo, usa
   `fl_plugin_set_param` y comprueba su lectura verificada.
4. Para un control no expuesto (o tras un fallo nativo), ejecuta
   `fl_gui_inspect_plugin_controls`. Si no aparece como control UIA o no
   presenta un rango legible, no intentes automatizarlo.
5. Llama a `fl_gui_set_plugin_control` con `dry_run=true`; comprueba que no
   cambia el estado. Después de confirmar explícitamente el cambio, repite con
   `confirmed=true` y, si corresponde, `native_attempt_failed=true`.
6. Comprueba que `before`, `after` y `verification.verified` coinciden con el
   valor real del plugin. Repite con un valor fuera del rango y un diálogo
   abierto: ambos deben fallar sin cambiar el control.

La integración con FL Studio/plugin real no se considera validada hasta
completar esos pasos en una sesión interactiva de Windows.
