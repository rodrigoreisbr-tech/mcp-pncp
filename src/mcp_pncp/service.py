"""Use cases behind the MCP tools. Kept apart from the server so they are easy to test."""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any

from .client import PNCPClient
from .model import (
    ALIASES,
    MODALITIES,
    check_uf,
    contract_summary,
    item_summary,
    matches,
    parse_control_number,
    procurement_summary,
    resolve_modality,
)

MAX_DAYS = 30
MAX_PAGES = 20


def _ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


def _bounded(value: int, low: int, high: int) -> int:
    return max(low, min(int(value), high))


def _scan(fetch, keywords: str, text_of, max_results: int, max_pages: int) -> tuple[list[dict], dict]:
    """Walk pages until enough matches or the page budget runs out."""
    found: list[dict] = []
    scanned, total, pages_read, total_pages = 0, 0, 0, 0
    for page in range(1, max_pages + 1):
        data = fetch(page)
        pages_read += 1
        total = data.get("totalRegistros") or 0
        total_pages = data.get("totalPaginas") or 0
        rows = data.get("data") or []
        scanned += len(rows)
        found.extend(r for r in rows if matches(text_of(r), keywords))
        if len(found) >= max_results or page >= total_pages or not rows:
            break
    meta = {
        "records_available": total,
        "records_scanned": scanned,
        "pages_read": pages_read,
        "complete_scan": pages_read >= total_pages,
    }
    if not meta["complete_scan"]:
        meta["note"] = ("Only part of the period was scanned. Narrow the search (state, fewer days, a more "
                        "specific modality) or raise max_pages to see more.")
    return found, meta


def _procurement_text(r: dict) -> str:
    return f"{r.get('objetoCompra', '')} {r.get('informacaoComplementar', '')}"


def search_procurements(client: PNCPClient, keywords: str = "", modality: str | int = "pregao_eletronico",
                        uf: str | None = None, days: int = 7, max_results: int = 20, max_pages: int = 5,
                        today: date | None = None) -> dict[str, Any]:
    code = resolve_modality(modality)
    uf = check_uf(uf)
    days = _bounded(days, 1, MAX_DAYS)
    max_results = _bounded(max_results, 1, 100)
    max_pages = _bounded(max_pages, 1, MAX_PAGES)
    end = today or date.today()
    start = end - timedelta(days=days - 1)
    rows, meta = _scan(
        lambda p: client.publications(_ymd(start), _ymd(end), code, page=p, size=50, uf=uf),
        keywords, _procurement_text, max_results, max_pages,
    )
    return {
        "query": {"keywords": keywords, "modality": MODALITIES[code], "uf": uf,
                  "published_from": start.isoformat(), "published_to": end.isoformat()},
        **meta,
        "matches": len(rows),
        "results": [procurement_summary(r) for r in rows[:max_results]],
    }


def open_opportunities(client: PNCPClient, keywords: str = "", modality: str | int = "pregao_eletronico",
                       uf: str | None = None, closing_within_days: int = 15, max_results: int = 20,
                       max_pages: int = 5, today: date | None = None) -> dict[str, Any]:
    code = resolve_modality(modality)
    uf = check_uf(uf)
    horizon = _bounded(closing_within_days, 1, 60)
    max_results = _bounded(max_results, 1, 100)
    max_pages = _bounded(max_pages, 1, MAX_PAGES)
    now = today or date.today()
    until = now + timedelta(days=horizon)
    rows, meta = _scan(
        lambda p: client.open_proposals(_ymd(until), code, page=p, size=50, uf=uf),
        keywords, _procurement_text, max_results, max_pages,
    )
    results = sorted((procurement_summary(r) for r in rows),
                     key=lambda r: r.get("proposals_close_at") or "9999")[:max_results]
    return {
        "query": {"keywords": keywords, "modality": MODALITIES[code], "uf": uf,
                  "closing_until": until.isoformat()},
        **meta,
        "matches": len(rows),
        "results": results,
    }


def get_procurement(client: PNCPClient, control_number: str, include_items: bool = True) -> dict[str, Any]:
    cnpj, year, seq = parse_control_number(control_number)
    record = client.procurement(cnpj, year, seq)
    if not record:
        return {"error": f"Procurement {control_number} not found."}
    out = procurement_summary(record)
    out["object_full"] = record.get("objetoCompra")
    out["additional_info"] = record.get("informacaoComplementar") or None
    out["process"] = record.get("processo")
    out["electronic_process_link"] = record.get("linkProcessoEletronico")
    if include_items:
        items = client.items(cnpj, year, seq)
        out["items"] = [item_summary(i) for i in items]
        out["items_shown"] = len(out["items"])
    return out


def search_contracts(client: PNCPClient, keywords: str = "", uf: str | None = None, days: int = 7,
                     org_cnpj: str | None = None, max_results: int = 20, max_pages: int = 5,
                     today: date | None = None) -> dict[str, Any]:
    uf = check_uf(uf)
    days = _bounded(days, 1, MAX_DAYS)
    max_results = _bounded(max_results, 1, 100)
    max_pages = _bounded(max_pages, 1, MAX_PAGES)
    end = today or date.today()
    start = end - timedelta(days=days - 1)

    def text_of(c: dict) -> str:
        state = (c.get("unidadeOrgao") or {}).get("ufSigla") or ""
        if uf and state != uf:
            return ""  # filtered out: the contracts endpoint has no state filter
        return f"{c.get('objetoContrato', '')} {c.get('nomeRazaoSocialFornecedor', '')}"

    keyword_filter = keywords if keywords.strip() else ""
    rows, meta = _scan(
        lambda p: client.contracts(_ymd(start), _ymd(end), page=p, size=100, org_cnpj=org_cnpj),
        keyword_filter, text_of, max_results, max_pages,
    )
    if uf:
        rows = [c for c in rows if (c.get("unidadeOrgao") or {}).get("ufSigla") == uf]
    return {
        "query": {"keywords": keywords, "uf": uf, "org_cnpj": org_cnpj,
                  "published_from": start.isoformat(), "published_to": end.isoformat()},
        **meta,
        "matches": len(rows),
        "results": [contract_summary(c) for c in rows[:max_results]],
    }


def spending_summary(client: PNCPClient, keywords: str = "", modality: str | int = "pregao_eletronico",
                     uf: str | None = None, days: int = 30, max_pages: int = 10,
                     today: date | None = None) -> dict[str, Any]:
    """Aggregate what public buyers published for a topic: volume, value, who buys, where."""
    code = resolve_modality(modality)
    uf = check_uf(uf)
    days = _bounded(days, 1, MAX_DAYS)
    end = today or date.today()
    start = end - timedelta(days=days - 1)
    rows, meta = _scan(
        lambda p: client.publications(_ymd(start), _ymd(end), code, page=p, size=50, uf=uf),
        keywords, _procurement_text, 10**9, _bounded(max_pages, 1, MAX_PAGES),
    )
    items = [procurement_summary(r) for r in rows]
    values = [i["estimated_value_brl"] for i in items if isinstance(i["estimated_value_brl"], (int, float))]
    by_buyer: dict[str, float] = defaultdict(float)
    for i in items:
        by_buyer[f"{i['buyer']} ({i['uf']})"] += i["estimated_value_brl"] or 0
    return {
        "query": {"keywords": keywords, "modality": MODALITIES[code], "uf": uf,
                  "published_from": start.isoformat(), "published_to": end.isoformat()},
        **meta,
        "procurements": len(items),
        "total_estimated_brl": round(sum(values), 2),
        "median_estimated_brl": round(statistics.median(values), 2) if values else None,
        "top_buyers_by_value": [{"buyer": b, "estimated_brl": round(v, 2)}
                                for b, v in sorted(by_buyer.items(), key=lambda x: -x[1])[:5]],
        "by_state": dict(Counter(i["uf"] for i in items).most_common()),
        "largest": sorted(items, key=lambda i: -(i["estimated_value_brl"] or 0))[:5],
    }


def list_modalities() -> list[dict[str, Any]]:
    by_code: dict[int, list[str]] = defaultdict(list)
    for alias, code in sorted(ALIASES.items()):
        by_code[code].append(alias)
    return [{"code": c, "name": n, "aliases": by_code.get(c, [])} for c, n in MODALITIES.items()]
