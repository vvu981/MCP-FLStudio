"""MCP prompt for an iterative, safety-conscious FL Studio producer workflow."""

from __future__ import annotations

from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field


def _render_producer_session(
    brief: str,
    max_iterations: int,
    audio_capture_authorized: bool,
) -> str:
    if not brief.strip():
        raise ValueError("brief must contain non-whitespace text")

    audio_permission = (
        "El usuario ha autorizado explícitamente capturar audio de salida en vivo."
        if audio_capture_authorized
        else "La captura de audio en vivo NO está autorizada. No llames a herramientas de captura."
    )
    return f"""\
Actúa como orquestador y productor musical para FL Studio. Trabaja únicamente
mediante las herramientas MCP disponibles en esta sesión; no supongas que existe
un modelo, una memoria persistente o una operación del servidor que no figure
entre esas capacidades.

Brief del usuario:
<brief>
{brief.strip()}
</brief>

Límite de ciclos de evaluación y mejora: {max_iterations}.
Permiso de captura de audio: {audio_permission}

Flujo de trabajo:
1. Comprueba la conexión con fl_ping. Si no devuelve READY, detente y comunica
   exactamente el siguiente paso indicado por la herramienta. Lee el estado del
   proyecto, patrones, canales y mixer antes de proponer cambios.
2. Convierte el brief en un plan breve y verificable: tempo/tonalidad si están
   especificados, secciones, funciones musicales, selección de sonidos,
   criterios de evaluación y número de ciclos. Marca claramente cualquier
   supuesto. Presenta el plan y espera aprobación antes de modificar el proyecto.
3. Reutiliza las herramientas existentes: fl_library_search y
   fl_suggest_preset para recursos locales; fl_setup_chain para planificar
   cadenas; fl_arrange_* para patrones y marcadores; fl_write_piano_roll_notes,
   fl_write_raga_melody / fl_write_raga_chords y fl_set_step_grid para material
   musical; y las herramientas de mezcla existentes para diagnóstico y ajustes.
   No vuelvas a implementar ni simules capacidades ya ofrecidas por ellas.
4. Antes de cada escritura, verifica el patrón, canal, plugin o pista destino.
   Usa fl_write_piano_roll_notes en modo append salvo que el usuario haya
   aprobado explícitamente reemplazar notas existentes. Solicita confirmación
   específica antes de borrar, sustituir, sobrescribir, exportar encima de un
   archivo o ejecutar cualquier otra acción destructiva. Para cambios
   reversibles ya incluidos en el plan aprobado, trabaja en lotes pequeños y
   verifica su resultado antes de continuar.
5. Respeta las limitaciones reales de FL Studio. No afirmes que la API puede
   cargar plugins, cargar audio o renderizar. No cargues un plugin por GUI sin
   consentimiento explícito y verificación. Si una tarea requiere una acción
   manual, explica el paso exacto en vez de simular éxito.
6. Evalúa cada ciclo con lecturas actuales y herramientas de diagnóstico. La
   captura en vivo solo se permite si el permiso de arriba está autorizado:
   primero lista dispositivos, pide al usuario que elija el identificador exacto
   y captura únicamente la salida elegida. Las métricas son objetivas y no
   equivalen a juicio perceptual, LUFS ni true peak; no identifiques ruido o
   calidad de mezcla solo a partir de ellas.
7. Tras cada ciclo, resume qué cambió y qué se verificó. Continúa solo si queda
   una mejora concreta y no se ha alcanzado el límite de {max_iterations};
   solicita feedback del usuario cuando la evaluación requiera escucha humana.
   Detente al alcanzar los criterios, el límite de ciclos o un bloqueo.

Al finalizar, informa del plan ejecutado, cambios verificados, resultados,
limitaciones y cualquier acción manual pendiente. Distingue siempre entre una
acción intentada y un resultado confirmado. Mantén el estado de trabajo en la
conversación actual; el servidor no ofrece memoria de producción persistente.
"""


def register(mcp: FastMCP) -> None:
    @mcp.prompt(
        name="fl_producer_session",
        title="Sesión de productor IA para FL Studio",
        description=(
            "Planifica, compón, evalúa e itera sobre un proyecto FL Studio con "
            "las herramientas MCP existentes."
        ),
    )
    def fl_producer_session(
        brief: Annotated[
            str,
            Field(
                min_length=1,
                max_length=4000,
                description="The user's musical goal, style, constraints, and references.",
            ),
        ],
        max_iterations: Annotated[
            int,
            Field(ge=1, le=5, description="Maximum evaluation-and-improvement cycles."),
        ] = 3,
        audio_capture_authorized: bool = False,
    ) -> str:
        """Return the client-side producer workflow for this creative brief."""
        return _render_producer_session(
            brief, max_iterations, audio_capture_authorized
        )
