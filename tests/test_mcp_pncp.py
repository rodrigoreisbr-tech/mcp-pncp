"""Offline tests with real PNCP responses recorded in tests/fixtures. No network."""

from __future__ import annotations

import asyncio
import io
import json
import urllib.error
from datetime import date
from pathlib import Path

import pytest

from mcp_pncp import service
from mcp_pncp.client import PNCPClient, PNCPError
from mcp_pncp.model import (
    contract_summary,
    fold,
    matches,
    parse_control_number,
    procurement_summary,
    resolve_modality,
)

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 17)


def fixture(name: str):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeTransport:
    """Routes URLs to recorded responses and records every call."""

    def __init__(self, routes=None, errors=None):
        self.routes = routes or {}
        self.errors = list(errors or [])
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float):
        self.urls.append(url)
        if self.errors:
            raise self.errors.pop(0)
        for key, value in self.routes.items():
            if key in url:
                return value(url) if callable(value) else value
        raise AssertionError(f"unexpected URL {url}")


def make_client(transport) -> PNCPClient:
    return PNCPClient(transport=transport, min_interval=0, sleep=lambda s: None)


def pages(data: dict, total_pages: int):
    def respond(url: str):
        out = dict(data)
        out["totalPaginas"] = total_pages
        return out
    return respond


# model ------------------------------------------------------------------------
def test_fold_removes_accents_and_html():
    assert fold("AQUISIÇÃO de <b>Telhas</b>&nbsp;Portuguesas") == "aquisicao de telhas portuguesas"


@pytest.mark.parametrize("keywords,expected", [
    ("telhas", True),
    ("telha portuguesa", True),
    ('"telhas portuguesa"', True),
    ("telha -cumeeira", False),
    ("telha concreto", False),
    ("", True),
])
def test_keyword_matching(keywords, expected):
    assert matches("Aquisição de TELHAS PORTUGUESA e cumeeira", keywords) is expected


def test_modality_aliases_and_codes():
    assert resolve_modality("Pregão eletrônico") == 6
    assert resolve_modality("dispensa") == 8
    assert resolve_modality(9) == 9
    with pytest.raises(ValueError):
        resolve_modality("tomada_de_precos")


def test_control_number_parsing():
    assert parse_control_number("87612818000143-1-000530/2026") == ("87612818000143", 2026, 530)
    with pytest.raises(ValueError):
        parse_control_number("80881915000192-2-000049/2026")  # a contract, not a procurement
    with pytest.raises(ValueError):
        parse_control_number("not a number")


def test_procurement_summary_has_portal_url():
    record = fixture("publicacao.json")["data"][0]
    s = procurement_summary(record)
    assert s["url"] == "https://pncp.gov.br/app/editais/87612818000143/2026/530"
    assert s["uf"] == "RS" and s["modality"] == "Dispensa"


def test_individual_supplier_cpf_is_masked():
    record = dict(fixture("contratos.json")["data"][0])
    record.update(tipoPessoa="PF", niFornecedor="12345678901", nomeRazaoSocialFornecedor="Maria da Silva")
    s = contract_summary(record)
    assert s["supplier"] == "Pessoa física"
    assert "12345678901" not in json.dumps(s) and "Maria" not in json.dumps(s)


# client -----------------------------------------------------------------------
def test_client_caches_identical_requests():
    t = FakeTransport({"contratacoes/publicacao": fixture("publicacao.json")})
    c = make_client(t)
    c.publications("20261211", "20261217", 8)
    c.publications("20261211", "20261217", 8)
    assert len(t.urls) == 1


def test_client_retries_429_then_succeeds():
    err = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(b""))
    t = FakeTransport({"contratacoes/publicacao": fixture("publicacao.json")}, errors=[err, err])
    c = make_client(t)
    assert c.publications("20261211", "20261217", 8)["data"]
    assert len(t.urls) == 3


def test_client_gives_up_and_does_not_retry_400():
    err = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b"Tamanho de pagina invalido"))
    t = FakeTransport({}, errors=[err])
    with pytest.raises(PNCPError, match="400"):
        make_client(t).publications("20261211", "20261217", 8)
    assert len(t.urls) == 1


# service ----------------------------------------------------------------------
def test_search_filters_and_reports_partial_scan():
    t = FakeTransport({"contratacoes/publicacao": pages(fixture("publicacao.json"), total_pages=40)})
    out = service.search_procurements(make_client(t), "telhas", "dispensa", uf="rs", days=7,
                                      max_results=10, max_pages=2, today=TODAY)
    assert out["matches"] == 2  # the same page twice: two hits
    assert out["complete_scan"] is False and "note" in out
    assert "uf=RS" in t.urls[0] and "dataInicial=20261211" in t.urls[0] and "codigoModalidadeContratacao=8" in t.urls[0]


def test_search_stops_when_enough_results():
    t = FakeTransport({"contratacoes/publicacao": pages(fixture("publicacao.json"), total_pages=40)})
    out = service.search_procurements(make_client(t), "", "dispensa", max_results=3, max_pages=10, today=TODAY)
    assert len(out["results"]) == 3 and out["pages_read"] == 1


def test_days_are_capped():
    t = FakeTransport({"contratacoes/publicacao": pages(fixture("publicacao.json"), total_pages=1)})
    out = service.search_procurements(make_client(t), "", "dispensa", days=365, today=TODAY)
    assert out["query"]["published_from"] == "2026-11-18"


def test_get_procurement_includes_items():
    t = FakeTransport({"/itens": fixture("itens.json"), "orgaos/87612818000143/compras/2026/530": fixture("compra.json")})
    out = service.get_procurement(make_client(t), "87612818000143-1-000530/2026")
    assert out["items_shown"] == 2
    assert out["items"][0]["unit_price_brl"] == 2.3


def test_contracts_state_filter_is_client_side():
    t = FakeTransport({"contratos": pages(fixture("contratos.json"), total_pages=1)})
    out = service.search_contracts(make_client(t), "", uf="PR", days=3, today=TODAY)
    assert out["results"] and all(r["uf"] == "PR" for r in out["results"])


def test_spending_summary_totals():
    t = FakeTransport({"contratacoes/publicacao": pages(fixture("publicacao.json"), total_pages=1)})
    out = service.spending_summary(make_client(t), "", "dispensa", days=7, today=TODAY)
    values = [r["valorTotalEstimado"] for r in fixture("publicacao.json")["data"]]
    assert out["procurements"] == 5
    assert out["total_estimated_brl"] == round(sum(values), 2)
    assert out["largest"][0]["estimated_value_brl"] == max(values)


def test_invalid_input_becomes_error_message_not_crash(monkeypatch):
    from mcp_pncp import server

    monkeypatch.setattr(server, "client", lambda: make_client(FakeTransport()))
    assert "Unknown state" in server.search_procurements(uf="XX")["error"]


# MCP --------------------------------------------------------------------------
def test_server_exposes_tools():
    from mcp_pncp.server import server

    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"open_opportunities", "search_procurements", "get_procurement", "search_contracts",
                     "spending_summary", "list_modalities"}
