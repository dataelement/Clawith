from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import fitz
import pytest

from app.services import agent_tools
from app.services.builtin_tool_definitions import builtin_model_definition


def test_pdf_controls_are_visible_to_the_agent():
    params = builtin_model_definition("read_document")["function"]["parameters"]
    assert params["required"] == ["path"]
    assert params["properties"]["start_page"]["minimum"] == 1
    assert params["properties"]["max_chars"]["maximum"] == 20000


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "report.pdf"
    with fitz.open() as doc:
        first = doc.new_page()
        first.insert_text((20, 20), ("A" * 100 + "\n") * 85, fontsize=6)
        for _ in range(49):
            doc.new_page()
        doc.new_page().insert_text((72, 72), "Final finding")
        doc.save(path)
    return path


@pytest.mark.parametrize("reader", [agent_tools._read_document_sync, agent_tools._read_pdf_fast_sync])
def test_pdf_page_window(reader, report: Path):
    first = reader(report.parent, report.name)
    assert first.ok and first.truncated
    assert first.processed_scope["characters_returned"] == 8000
    assert "start_page" in first.content
    assert "Final finding" not in first.content

    last = reader(report.parent, report.name, start_page=51)
    assert last.ok and not last.truncated
    assert "--- Page 51 ---" in last.content
    assert "Final finding" in last.content
    assert last.processed_scope["pages_processed"] == 1
    assert last.processed_scope["pages_total"] == 51

    invalid = reader(report.parent, report.name, start_page=52)
    assert not invalid.ok
    assert invalid.error_code == "invalid_tool_arguments"


@pytest.mark.asyncio
async def test_pdf_start_page_crosses_worker_boundary(report: Path):
    result = await agent_tools.read_document_bytes(report.read_bytes(), report.name, start_page=51)
    assert result.ok and "Final finding" in result.content


def test_timeout_fallback_keeps_page_selection(monkeypatch, report: Path):
    monkeypatch.setattr(agent_tools, "_READ_DOCUMENT_TIMEOUT_SECONDS", 0)
    result = agent_tools._read_document_with_timeout(report.parent, report.name, start_page=51)
    assert result.ok and "Final finding" in result.content


@pytest.mark.parametrize("page", [0, -1, 1.5, True, "2"])
def test_invalid_pdf_start_page(page, report: Path):
    result = agent_tools._read_document_sync(report.parent, report.name, start_page=page)
    assert result.error_code == "invalid_tool_arguments"


@pytest.mark.asyncio
async def test_agent_can_request_a_later_page(monkeypatch, report: Path):
    async def prepare(*args, **kwargs):
        return SimpleNamespace(root=report.parent, cleanup=lambda: None)

    monkeypatch.setattr(agent_tools, "_prepare_temp_workspace", prepare)
    outcome = await agent_tools._read_document_outcome(uuid4(), {"path": report.name, "start_page": 51}, tenant_id=None)
    assert outcome.status == "succeeded"
    assert "Final finding" in outcome.result_summary


def test_pdf_window_keeps_the_page_cap(report: Path):
    result = agent_tools._read_document_sync(report.parent, report.name, max_chars=20000)
    assert result.truncated
    assert result.processed_scope["pages_processed"] == 50
    assert "Final finding" not in result.content
