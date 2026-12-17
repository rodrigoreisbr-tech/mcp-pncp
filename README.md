# mcp-pncp

**An MCP server that lets Claude, or any AI assistant, search Brazil's public procurement portal: open tenders a company can still bid on, what the government bought, signed contracts and spending by topic.**

[PNCP](https://pncp.gov.br) (Portal Nacional de Contratações Públicas) is the official, mandatory register of federal, state and municipal purchases under Law 14.133/2021, with thousands of new procurements a day. Its open API is powerful but hard to use: required codes, page limits, date formats, rate limits and slow responses. This server hides all of that behind six tools an assistant can call in plain language.

[![ci](https://github.com/rodrigoreisbr-tech/mcp-pncp/actions/workflows/ci.yml/badge.svg)](https://github.com/rodrigoreisbr-tech/mcp-pncp/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11-blue)
![mcp](https://img.shields.io/badge/MCP-server-6e40c9)
![data](https://img.shields.io/badge/data-open%20government-2ea44f)
![key](https://img.shields.io/badge/API%20key-not%20needed-lightgrey)

## What you can ask

> *"Which electronic auctions for solar energy are still open, closing in the next 20 days?"*

The assistant calls `open_opportunities(keywords="energia solar", closing_within_days=20)` and then `get_procurement` on the hit. Real result from December 17, 2026:

```text
Electronic auction (pregão eletrônico) · Câmara Municipal de Boa Vista (RR)
Closes 2026-12-29 10:00 · estimated R$ 1,359,750.00
Object: design, supply, installation, commissioning, maintenance and remote monitoring of an
on-grid solar photovoltaic system of up to 220 kWp for the city council
Item 1: Instalação / Manutenção - Energia Solar Fotovotaica, 220 units at R$ 5,977.50
https://pncp.gov.br/app/editais/05959770000180/2026/1
```

> *"How much did municipalities in Ceará publish for school meals in the last 30 days, and who are the biggest buyers?"*

`spending_summary(keywords="merenda escolar", uf="CE", days=30)` returned 3 electronic auctions totalling **R$ 8.49 million**, led by Pentecoste (R$ 4.35 million) and Granja (R$ 4.08 million), with the note that 500 of 1,048 records were scanned.

Other prompts that work well:
- *"List direct purchases (dispensa) published this week in São Paulo that mention notebooks."*
- *"Show the items and unit prices of procurement 87612818000143-1-000530/2026."*
- *"Which companies signed street-lighting contracts in the last 3 days?"*

## Tools

| Tool | What it returns |
| --- | --- |
| `open_opportunities` | Tenders still receiving proposals, sorted by closing date, filtered by keywords, modality and state |
| `search_procurements` | Procurements published in the last 1 to 30 days |
| `get_procurement` | One procurement by control number, with line items, quantities and unit prices |
| `search_contracts` | Signed contracts: object, buyer, supplier and value |
| `spending_summary` | Count, total and median estimated value, top 5 buyers, states and the 5 largest procurements |
| `list_modalities` | The 15 modalities of Law 14.133/2021 with codes and accepted aliases (`pregao_eletronico`, `dispensa`, ...) |

Keyword search ignores accents and case. All terms must appear, `"quoted phrases"` match exactly and `-term` excludes. Every result carries a link to the official page, and the server instructions ask the assistant to cite it.

## Install

No API key and no account: PNCP is open data.

**Claude Code**

```bash
claude mcp add pncp -- uvx --from git+https://github.com/rodrigoreisbr-tech/mcp-pncp mcp-pncp
```

**Claude Desktop** (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "pncp": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/rodrigoreisbr-tech/mcp-pncp", "mcp-pncp"]
    }
  }
}
```

**From source**

```bash
git clone https://github.com/rodrigoreisbr-tech/mcp-pncp && cd mcp-pncp
uv venv && uv pip install -e ".[dev]"
pytest -q            # 22 offline tests
mcp-pncp             # runs the server on stdio
```

## How it works

```mermaid
flowchart LR
    U[User question] --> A[AI assistant]
    A -- tool call --> S[mcp-pncp server]
    S --> V[Validate input<br/>modality alias, state,<br/>day and page caps]
    V --> C[PNCP client<br/>one request at a time,<br/>backoff on 429, 10 min cache]
    C --> API[(PNCP open API)]
    API --> N[Normalize<br/>compact fields, official URL,<br/>CPF of individuals masked]
    N --> K[Keyword match<br/>accent-insensitive]
    K --> R[Result + scan metadata<br/>how much was read,<br/>what was left out]
    R --> A
```

| File | Responsibility |
| --- | --- |
| [`client.py`](src/mcp_pncp/client.py) | HTTP client: serial requests at least 1.5 s apart, retries with backoff (honoring `Retry-After`), in-memory cache |
| [`model.py`](src/mcp_pncp/model.py) | Modalities, states, control numbers, accent-insensitive matching, compact record shapes |
| [`service.py`](src/mcp_pncp/service.py) | The use cases: paging, keyword filtering, sorting, aggregation |
| [`server.py`](src/mcp_pncp/server.py) | MCP tools and the instructions the assistant receives |

## Design decisions

- **Be a good citizen of a public API.** PNCP answers parallel calls with HTTP 429. The client never runs requests in parallel, spaces them out, backs off and caches, so an assistant that repeats a question does not hit the government server twice.
- **Say what was not read.** The API cannot search text, so keywords are matched on the pages the server reads, within a page budget. Every answer reports `records_available`, `records_scanned` and `complete_scan`, plus a note telling the assistant how to narrow the search. An assistant should never present a partial scan as "there are no tenders".
- **Small, typed answers.** PNCP records have about 40 fields; the tools return the 10 to 15 an assistant needs, which keeps token cost down and answers focused.
- **Errors as data.** Invalid input (an unknown state, a contract number passed as a procurement) comes back as `{"error": ...}` the assistant can fix and retry, not as a crash.
- **Privacy by default.** When a contract supplier is an individual, the CPF is masked and the name is replaced, in line with Brazil's LGPD. Companies are shown as published.
- **Tested without the network.** Tests replay real PNCP responses recorded in `tests/fixtures`, including retries, caching, paging and the MCP tool listing.

## Limits

- The PNCP API is slow: a 10-page summary can take more than a minute. Filter by state and keep `days` short for fast answers.
- Keyword matching covers the pages scanned (default 5 pages of 50 records, up to 20). Broad national searches are partial by design, and the answer says so.
- Data is what agencies publish to PNCP. Some municipalities still publish late or only on their own sites.

## What I would add next

- Full-text search through PNCP's search service when it becomes reliable for automated clients.
- Supplier history: everything a CNPJ has won, from the contracts endpoint over a longer window.
- An evaluation set of real questions, with the expected records, to measure answer quality across models.

---

Built by [Rodrigo Reis](https://www.linkedin.com/in/rodrigoreisbr/). Data: Portal Nacional de Contratações Públicas, Government of Brazil. Not affiliated with the Brazilian government. Licensed under MIT. · More projects and case studies at [godatablue.com](https://www.godatablue.com/en/projects/)
