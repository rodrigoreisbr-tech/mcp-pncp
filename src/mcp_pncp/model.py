"""Normalization: turn verbose PNCP records into compact, assistant-friendly dicts."""

from __future__ import annotations

import html
import re
import unicodedata
from typing import Any

MODALITIES: dict[int, str] = {
    1: "Leilão eletrônico",
    2: "Diálogo competitivo",
    3: "Concurso",
    4: "Concorrência eletrônica",
    5: "Concorrência presencial",
    6: "Pregão eletrônico",
    7: "Pregão presencial",
    8: "Dispensa",
    9: "Inexigibilidade",
    10: "Manifestação de interesse",
    11: "Pré-qualificação",
    12: "Credenciamento",
    13: "Leilão presencial",
    14: "Inaplicabilidade da licitação",
    15: "Chamada pública",
}

ALIASES: dict[str, int] = {
    "leilao": 1, "leilao_eletronico": 1, "dialogo": 2, "concurso": 3,
    "concorrencia": 4, "concorrencia_eletronica": 4, "concorrencia_presencial": 5,
    "pregao": 6, "pregao_eletronico": 6, "pregao_presencial": 7,
    "dispensa": 8, "inexigibilidade": 9, "manifestacao_interesse": 10,
    "pre_qualificacao": 11, "credenciamento": 12, "leilao_presencial": 13,
    "inaplicabilidade": 14, "chamada_publica": 15,
}

UFS = {"AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE",
       "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"}

_CONTROL = re.compile(r"^\s*(\d{14})-(\d)-(\d{1,6})/(\d{4})\s*$")
_TAGS = re.compile(r"<[^>]+>")


def fold(text: str | None) -> str:
    """Lowercase, strip accents and HTML, collapse spaces: for matching only."""
    text = _TAGS.sub(" ", html.unescape(text or ""))
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip().lower()


def clean(text: str | None, limit: int = 400) -> str:
    text = re.sub(r"\s+", " ", _TAGS.sub(" ", html.unescape(text or ""))).strip()
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def resolve_modality(value: str | int) -> int:
    if isinstance(value, int) or str(value).strip().isdigit():
        code = int(value)
        if code not in MODALITIES:
            raise ValueError(f"Unknown modality code {code}. Use list_modalities.")
        return code
    key = fold(str(value)).replace(" ", "_").replace("-", "_")
    if key not in ALIASES:
        raise ValueError(f"Unknown modality '{value}'. Options: {', '.join(sorted(ALIASES))}")
    return ALIASES[key]


def check_uf(uf: str | None) -> str | None:
    if not uf:
        return None
    uf = uf.strip().upper()
    if uf not in UFS:
        raise ValueError(f"Unknown state '{uf}'. Use a two-letter code such as SP or CE.")
    return uf


def parse_control_number(control: str) -> tuple[str, int, int]:
    """'87612818000143-1-000530/2026' -> ('87612818000143', 2026, 530). Only procurement (type 1) ids."""
    m = _CONTROL.match(control or "")
    if not m:
        raise ValueError("Expected a PNCP control number like 87612818000143-1-000530/2026")
    cnpj, kind, seq, year = m.groups()
    if kind != "1":
        raise ValueError("This control number is not a procurement (the middle digit must be 1).")
    return cnpj, int(year), int(seq)


def matches(text: str, keywords: str) -> bool:
    """All terms must appear. Quote a phrase to match it exactly; prefix a term with - to exclude it."""
    hay = fold(text)
    phrases = re.findall(r'"([^"]+)"', keywords or "")
    rest = re.sub(r'"[^"]+"', " ", keywords or "")
    for phrase in phrases:
        if fold(phrase) not in hay:
            return False
    for term in rest.split():
        t = fold(term)
        if not t:
            continue
        if t.startswith("-"):
            if t[1:] and t[1:] in hay:
                return False
        elif t not in hay:
            return False
    return True


def portal_url(cnpj: str, year: int, seq: int) -> str:
    return f"https://pncp.gov.br/app/editais/{cnpj}/{year}/{seq}"


def procurement_summary(r: dict[str, Any]) -> dict[str, Any]:
    org = r.get("orgaoEntidade") or {}
    unit = r.get("unidadeOrgao") or {}
    cnpj, year, seq = org.get("cnpj", ""), r.get("anoCompra"), r.get("sequencialCompra")
    return {
        "control_number": r.get("numeroControlePNCP"),
        "object": clean(r.get("objetoCompra")),
        "modality": r.get("modalidadeNome"),
        "status": r.get("situacaoCompraNome"),
        "buyer": org.get("razaoSocial"),
        "buyer_cnpj": cnpj,
        "unit": unit.get("nomeUnidade"),
        "city": unit.get("municipioNome"),
        "uf": unit.get("ufSigla"),
        "estimated_value_brl": r.get("valorTotalEstimado"),
        "awarded_value_brl": r.get("valorTotalHomologado"),
        "published_at": (r.get("dataPublicacaoPncp") or "")[:10] or None,
        "proposals_open_at": r.get("dataAberturaProposta"),
        "proposals_close_at": r.get("dataEncerramentoProposta"),
        "legal_basis": (r.get("amparoLegal") or {}).get("nome"),
        "url": portal_url(cnpj, year, seq) if cnpj and year and seq else None,
    }


def item_summary(i: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": i.get("numeroItem"),
        "description": clean(i.get("descricao"), 250),
        "type": i.get("materialOuServicoNome"),
        "quantity": i.get("quantidade"),
        "unit": i.get("unidadeMedida"),
        "unit_price_brl": i.get("valorUnitarioEstimado"),
        "total_brl": i.get("valorTotal"),
        "status": i.get("situacaoCompraItemNome"),
    }


def contract_summary(c: dict[str, Any]) -> dict[str, Any]:
    unit = c.get("unidadeOrgao") or {}
    is_person = c.get("tipoPessoa") == "PF"
    supplier_id = c.get("niFornecedor") or ""
    return {
        "control_number": c.get("numeroControlePNCP"),
        "procurement_control_number": c.get("numeroControlePncpCompra"),
        "object": clean(c.get("objetoContrato")),
        "type": (c.get("tipoContrato") or {}).get("nome"),
        "buyer": (c.get("orgaoEntidade") or {}).get("razaoSocial"),
        "city": unit.get("municipioNome"),
        "uf": unit.get("ufSigla"),
        # Individuals (PF) are identified by CPF: mask it, keep companies (CNPJ) as published.
        "supplier": c.get("nomeRazaoSocialFornecedor") if not is_person else "Pessoa física",
        "supplier_id": supplier_id if not is_person else (f"***{supplier_id[3:9]}**" if supplier_id else None),
        "value_brl": c.get("valorGlobal"),
        "signed_at": c.get("dataAssinatura"),
        "valid_until": c.get("dataVigenciaFim"),
    }
