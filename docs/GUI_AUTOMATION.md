# GUI Automation Engine (Fases 1-2)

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
