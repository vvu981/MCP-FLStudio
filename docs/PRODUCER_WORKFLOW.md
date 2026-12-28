# Productor IA mediante MCP

El servidor ofrece el prompt MCP `fl_producer_session` para que el modelo del
cliente orqueste una sesión de producción con las herramientas existentes. El
servidor no aloja otro modelo, no ejecuta tool calls por su cuenta y no guarda
estado persistente de la sesión.

## Entradas del prompt

- `brief`: objetivo musical y restricciones indicadas por el usuario.
- `max_iterations`: ciclos máximos de evaluación y mejora, de 1 a 5 (por defecto 3).
- `audio_capture_authorized`: debe ser `true` solo si el usuario ha autorizado
  explícitamente analizar la salida de audio en vivo. Por defecto es `false`.

## Flujo y guardrails

El prompt indica al cliente que:

1. Compruebe `fl_ping` y consulte el estado actual del proyecto.
2. Presente un plan y espere aprobación antes de modificar el proyecto.
3. Reutilice las herramientas de composición, biblioteca, arreglos, mezcla y
   análisis ya disponibles, verificando el destino y el resultado de cada acción.
4. Pida confirmación específica para reemplazos, borrados, sobrescrituras y otras
   acciones destructivas; no afirme que una operación tuvo éxito sin comprobarla.
5. Limite el bucle de evaluación al presupuesto solicitado y pida feedback humano
   cuando las métricas no puedan sustituir la escucha.
6. No capture audio en vivo salvo autorización expresa. Si está autorizado, el
   usuario elige el dispositivo exacto; la herramienta captura solo la salida
   seleccionada y descarta el audio tras analizarlo.

La crítica de audio solo puede apoyarse en las señales y métricas que realmente
devuelven las herramientas. No representa evaluación artística, LUFS ni true
peak, y no permite identificar de forma fiable la fuente de ruido.

## Límites de FL Studio

El flujo no añade capacidades que la API no expone: cargar instancias de plugins,
cargar archivos de audio o renderizar. Para esas tareas el modelo debe explicar
la limitación y solicitar la acción manual necesaria. Las escrituras de notas
siguen requiriendo el Piano Roll abierto y `MCP_Apply` armado en esa sesión.
