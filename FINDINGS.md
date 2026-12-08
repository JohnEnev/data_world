# DataWorld findings

What the ClickHouse `github.events` playground data says about the AI and database ecosystems. Numbers were computed on the `launch-polish` branch in December 2026.

## Caveat first: the dataset is shrinking

The public playground's copy of `github.events` gets thinner over time. Platform-wide stars:

| Month | Stars across all of GitHub |
|---|---|
| Jun 2024 | 6.36M |
| Mar 2026 | 2.03M |
| May 2026 | 0.99M (about 43% of trend) |

Jun–Aug 2026 are close to empty. Raw growth numbers therefore show almost every repo declining. DataWorld now measures growth as the change in each repo's **share** of platform activity, per event type, using Jun 2024 – Apr 2026 and comparing Feb–Apr 2026 against Nov 2025 – Jan 2026. Over that window the dataset itself fell about 14%.

The playground also silently truncates scans over 1B rows, so PushEvent can't be baselined platform-wide and is left out of the share metric.

## Share of activity, Feb–Apr 2026 vs Nov 2025 – Jan 2026

| Gained share | | Lost share | |
|---|---|---|---|
| llama.cpp | +25% | supabase | −32% |
| langchain | +16% | sglang | −28% |
| ollama | +13% | pytorch | −26% |
| postgres | +10% | clickhouse | −22% |

16 of 20 repos lost share.

## Shared contributors (distinct people active in both repos, bots filtered)

| Pair | Shared contributors |
|---|---|
| sglang ↔ vllm | 327 |
| pytorch ↔ vllm | 170 |
| transformers ↔ vllm | 148 |
| ClickHouse ↔ DuckDB (strongest database pair) | 7 |

The AI serving stack is one community; the database projects are islands.
