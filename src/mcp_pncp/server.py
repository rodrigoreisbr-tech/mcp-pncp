"""MCP server for Brazil's public procurement portal (PNCP).

Run with `mcp-pncp` (stdio). No API key: the PNCP consultation API is open data.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import service
from .client import PNCPClient, PNCPError

INSTRUCTIONS = """Tools for Brazil's National Public Procurement Portal (PNCP), the official source for
federal, state and municipal purchases under Law 14.133/2021.
- Use open_opportunities to find tenders a supplier can still bid on.
- Use search_procurements for what was published recently, spending_summary for totals and top buyers.
- Use get_procurement with a control number (like 87612818000143-1-000530/2026) for details and items.
- Use search_contracts for signed contracts and who won them.
Keywords are matched without accents; all terms must appear; "quoted phrase" and -exclusion work.
Values are in Brazilian reais (BRL). Always give the user the url of each record you cite."""

server = MCPServer(name="mcp-pncp", instructions=INSTRUCTIONS)


@lru_cache(maxsize=1)
def client() -> PNCPClient:
    return PNCPClient()


def _safe(fn, **kwargs) -> Any:
    try:
        return fn(client(), **kwargs)
    except (ValueError, PNCPError) as exc:
        return {"error": str(exc)}


@server.tool()
def open_opportunities(keywords: str = "", modality: str = "pregao_eletronico", uf: str | None = None,
                       closing_within_days: int = 15, max_results: int = 20, max_pages: int = 5) -> dict:
    """Tenders still receiving proposals, sorted by closing date.

    keywords: words that must appear in the object, e.g. "energia solar" or "notebook -locacao".
    modality: pregao_eletronico (default), dispensa, concorrencia_eletronica, credenciamento, ...
    uf: two-letter state, e.g. SP. closing_within_days: 1 to 60.
    """
    return _safe(service.open_opportunities, keywords=keywords, modality=modality, uf=uf,
                 closing_within_days=closing_within_days, max_results=max_results, max_pages=max_pages)


@server.tool()
def search_procurements(keywords: str = "", modality: str = "pregao_eletronico", uf: str | None = None,
                        days: int = 7, max_results: int = 20, max_pages: int = 5) -> dict:
    """Procurements published in the last `days` days (1 to 30), filtered by keywords and state."""
    return _safe(service.search_procurements, keywords=keywords, modality=modality, uf=uf, days=days,
                 max_results=max_results, max_pages=max_pages)


@server.tool()
def get_procurement(control_number: str, include_items: bool = True) -> dict:
    """Full details and line items of one procurement, by PNCP control number."""
    return _safe(service.get_procurement, control_number=control_number, include_items=include_items)


@server.tool()
def search_contracts(keywords: str = "", uf: str | None = None, days: int = 7, org_cnpj: str | None = None,
                     max_results: int = 20, max_pages: int = 5) -> dict:
    """Signed contracts published in the last `days` days: object, buyer, supplier and value.

    Suppliers that are individuals have their CPF masked."""
    return _safe(service.search_contracts, keywords=keywords, uf=uf, days=days, org_cnpj=org_cnpj,
                 max_results=max_results, max_pages=max_pages)


@server.tool()
def spending_summary(keywords: str = "", modality: str = "pregao_eletronico", uf: str | None = None,
                     days: int = 30, max_pages: int = 10) -> dict:
    """Totals for a topic: number of procurements, estimated value, median, top buyers, states, largest ones."""
    return _safe(service.spending_summary, keywords=keywords, modality=modality, uf=uf, days=days,
                 max_pages=max_pages)


@server.tool()
def list_modalities() -> list[dict]:
    """Procurement modalities (Law 14.133/2021) with their PNCP codes and the aliases this server accepts."""
    return service.list_modalities()


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
