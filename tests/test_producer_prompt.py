import pytest
from fastmcp import Client

from fl_studio_mcp.prompts.producer import _render_producer_session
from fl_studio_mcp.server import build_server


@pytest.mark.asyncio
async def test_producer_prompt_includes_brief_budget_and_denies_live_capture_by_default():
    async with Client(build_server()) as client:
        prompt = await client.get_prompt(
            "fl_producer_session",
            {"brief": "Ambient intro", "max_iterations": 2},
        )

    text = prompt.messages[0].content.text
    assert "Ambient intro" in text
    assert "ciclos de evaluación y mejora: 2" in text
    assert "La captura de audio en vivo NO está autorizada" in text


@pytest.mark.asyncio
async def test_producer_prompt_reflects_explicit_live_capture_authorization():
    async with Client(build_server()) as client:
        prompt = await client.get_prompt(
            "fl_producer_session",
            {"brief": "Ambient intro", "audio_capture_authorized": True},
        )

    text = prompt.messages[0].content.text
    assert "El usuario ha autorizado explícitamente capturar audio de salida en vivo" in text
    assert "Límite de ciclos de evaluación y mejora: 3" in text


def test_producer_prompt_rejects_whitespace_only_brief():
    with pytest.raises(ValueError, match="non-whitespace"):
        _render_producer_session(" \n ", 3, False)
