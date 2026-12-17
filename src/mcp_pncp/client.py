"""Small, polite client for the PNCP public consultation API (no key required).

The API is free but fragile under load: parallel calls get HTTP 429 and large date ranges
time out. This client therefore:
- sends one request at a time, at least `min_interval` seconds apart;
- retries 429 and 5xx with exponential backoff;
- caches GET responses in memory for `cache_ttl` seconds, so an assistant that asks the
  same question twice does not hit the government server twice.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

BASE = "https://pncp.gov.br/api/consulta/v1"
USER_AGENT = "mcp-pncp/0.1 (+https://github.com/rodrigoreisbr-tech/mcp-pncp)"

Transport = Callable[[str, float], Any]


class PNCPError(RuntimeError):
    pass


def _http_get(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status == 204:
            return None
        body = resp.read()
    return json.loads(body) if body else None


class PNCPClient:
    def __init__(
        self,
        transport: Transport | None = None,
        min_interval: float = 1.5,
        retries: int = 3,
        backoff: float = 5.0,
        timeout: float = 60.0,
        cache_ttl: float = 600.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.transport = transport or _http_get
        self.min_interval = min_interval
        self.retries = retries
        self.backoff = backoff
        self.timeout = timeout
        self.cache_ttl = cache_ttl
        self.sleep = sleep
        self.requests_made = 0
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self._last_call = 0.0

    # low level ---------------------------------------------------------------
    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")})
        url = f"{BASE}/{path.lstrip('/')}" + (f"?{query}" if query else "")
        cached = self._cache.get(url)
        if cached and time.monotonic() - cached[0] < self.cache_ttl:
            return cached[1]
        with self._lock:
            data = self._fetch(url)
        self._cache[url] = (time.monotonic(), data)
        return data

    def _fetch(self, url: str) -> Any:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                self.sleep(wait)
            self._last_call = time.monotonic()
            self.requests_made += 1
            try:
                return self.transport(url, self.timeout)
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504):
                    detail = exc.read().decode("utf-8", "replace")[:300] if hasattr(exc, "read") else ""
                    raise PNCPError(f"PNCP returned HTTP {exc.code}: {detail}") from exc
                last_error = exc
                retry_after = (exc.headers or {}).get("Retry-After") if exc.code == 429 else None
                if retry_after and str(retry_after).isdigit():
                    self.sleep(min(int(retry_after), 60))
                    continue
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
            if attempt < self.retries:
                self.sleep(self.backoff * 3 ** attempt)
        raise PNCPError(f"PNCP did not answer after {self.retries + 1} attempts: {last_error}")

    # endpoints -----------------------------------------------------------------
    def publications(self, date_from: str, date_to: str, modality: int, page: int = 1, size: int = 50,
                     uf: str | None = None, ibge: str | None = None, org_cnpj: str | None = None) -> dict:
        """Procurements published in a date range (dates as YYYYMMDD). Page size max 50."""
        return self.get("contratacoes/publicacao", {
            "dataInicial": date_from, "dataFinal": date_to, "codigoModalidadeContratacao": modality,
            "uf": uf, "codigoMunicipioIbge": ibge, "cnpj": org_cnpj, "pagina": page, "tamanhoPagina": size,
        }) or {"data": [], "totalRegistros": 0, "totalPaginas": 0}

    def open_proposals(self, date_to: str, modality: int, page: int = 1, size: int = 50,
                       uf: str | None = None, ibge: str | None = None, org_cnpj: str | None = None) -> dict:
        """Procurements still receiving proposals, closing on or before `date_to`."""
        return self.get("contratacoes/proposta", {
            "dataFinal": date_to, "codigoModalidadeContratacao": modality, "uf": uf,
            "codigoMunicipioIbge": ibge, "cnpj": org_cnpj, "pagina": page, "tamanhoPagina": size,
        }) or {"data": [], "totalRegistros": 0, "totalPaginas": 0}

    def procurement(self, cnpj: str, year: int, sequence: int) -> dict | None:
        return self.get(f"orgaos/{cnpj}/compras/{year}/{sequence}")

    def items(self, cnpj: str, year: int, sequence: int, size: int = 50) -> list[dict]:
        url = (f"https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{year}/{sequence}/itens?"
               f"pagina=1&tamanhoPagina={size}")
        cached = self._cache.get(url)
        if cached and time.monotonic() - cached[0] < self.cache_ttl:
            return cached[1]
        with self._lock:
            data = self._fetch(url) or []
        self._cache[url] = (time.monotonic(), data)
        return data

    def contracts(self, date_from: str, date_to: str, page: int = 1, size: int = 100,
                  org_cnpj: str | None = None) -> dict:
        """Contracts published in a date range. Page size up to 500."""
        return self.get("contratos", {
            "dataInicial": date_from, "dataFinal": date_to, "cnpjOrgao": org_cnpj,
            "pagina": page, "tamanhoPagina": size,
        }) or {"data": [], "totalRegistros": 0, "totalPaginas": 0}
