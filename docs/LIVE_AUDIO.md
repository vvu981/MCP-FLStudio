# Análisis de audio en vivo (Windows)

El servidor puede capturar una muestra corta de la salida de audio del
dispositivo seleccionado mediante WASAPI loopback. La captura solo empieza al
invocar `fl_audio_analyze_live`; se procesa en memoria y se descarta al terminar.
No se guarda, transmite ni envía a FL Studio.

## Instalación

La función es opcional y actualmente requiere Windows:

```powershell
python -m pip install -e ".[audio-live]"
```

Para el plugin de Claude Code:

```powershell
uv sync --project claude-plugin --extra audio-live
```

## Uso

1. Llama a `fl_audio_list_loopback_devices` para consultar los dispositivos
   compatibles. Esta operación solo lista sus nombres e identificadores; no
   captura audio.
2. Selecciona la salida que utiliza FL Studio y llama a
   `fl_audio_analyze_live(device_id="...", duration_sec=5)`.
3. Repite la captura después de un ajuste si quieres comparar las métricas antes
   y después. El servidor no conserva audio ni mantiene una sesión de captura.

La duración se limita a 1–30 segundos. Se capturan todos los canales del
dispositivo, a 48 kHz, para evitar el problema documentado de WASAPI al grabar
un único canal.

## Métricas y límites

La respuesta incluye RMS y pico en dBFS, factor de cresta, muestras que alcanzan
casi escala completa, centroide espectral y proporción de energía en bandas
bajas/medias/altas. También informa del porcentaje de ventanas de 100 ms bajo
-60 dBFS y del nivel del percentil 10 de esas ventanas para ayudar a localizar
tramos silenciosos. Las observaciones marcan silencio, riesgo de clipping o
poco margen de pico.

Estos valores son métricas objetivas de una muestra, no LUFS, una medición de
true peak ni un veredicto de calidad de mezcla. Llegar a escala completa indica
riesgo de clipping, no confirma distorsión audible. La herramienta tampoco
identifica de forma fiable la fuente de ruido: las ventanas silenciosas también
pueden ser partes musicales intencionadas. La captura incluye cualquier audio
que esté reproduciendo el dispositivo seleccionado, no solo FL Studio;
elige el dispositivo adecuado y úsala únicamente cuando quieras analizar esa
salida.
