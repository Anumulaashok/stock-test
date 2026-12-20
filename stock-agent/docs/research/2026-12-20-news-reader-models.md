# Which free model reads Indian market news best? (2026-12-20)

Test set: 31 labelled headlines (`tests/fixtures/news_eval.json`) covering company news, commodity
and policy moves, market wraps, previews, share-price stories and opinion pieces (tips, buy/sell/hold,
comparisons). A signal is (company or driver, direction); wraps and opinion should give none.
Script: `scripts/eval_news_reader.py <ollama model>`. All models run locally through Ollama, free.

| reader | exactly right | precision | recall | wrong signals | seconds/item |
|---|---|---|---|---|---|
| rules only | 23/31 | 0.82 | 0.70 | 3 | <0.01 |
| qwen3:4b-instruct alone | 20/31 | 0.62 | 0.75 | 9 | 1.4 |
| gemma3:4b alone | 15/31 | 0.48 | 0.75 | 16 | 3.4 |
| qwen2.5:7b-instruct alone | 18/31 | 0.58 | 0.90 | 13 | 9.5 |
| rules + qwen3:4b-instruct | **26/31** | 0.78 | 0.90 | 5 | 1.4 |
| rules + gemma3:4b | 25/31 | 0.78 | 0.90 | 5 | 3.4 |
| rules + qwen2.5:7b-instruct | 26/31 | 0.79 | 0.95 | 5 | 9.5 |

Two runs of qwen3:4b-instruct gave identical scores (temperature 0).
Choice: rules + qwen3:4b-instruct: best alone, tied best combined, 7x faster than the 7B model.
Every model alone turns one company's news into a sector-wide move and over-reads previews, which is
why the combination requires rule agreement for driver moves whenever a company is named.
