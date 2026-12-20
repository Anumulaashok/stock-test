"""Scores the rules and the language-model reader on the labelled
headlines in tests/fixtures/news_eval.json. A signal is (company or
driver, direction); a stale item should give no signal at all.
Run: python scripts/eval_news_reader.py [ollama model]"""

import asyncio
import json
import sys
import time
from pathlib import Path

from app.llm.local_provider import LocalLLMProvider
from app.newsdesk.reader import NewsReader, Reading, combine
from app.newsdesk.rules import company_polarity, driver_moves, is_opinion
from app.newsdesk.universe import Mentions, Stock

NAMES = {"ZENTEC": "Zen Technologies Ltd.", "SUNPHARMA": "Sun Pharmaceutical Industries Ltd.", "VEDL": "Vedanta Ltd.", "INFY": "Infosys Ltd.",
         "HINDALCO": "Hindalco Industries Ltd.", "ASIANPAINT": "Asian Paints Ltd.", "TATASTEEL": "Tata Steel Ltd.", "COALINDIA": "Coal India Ltd.",
         "HAL": "Hindustan Aeronautics Ltd.", "WIPRO": "Wipro Ltd.", "TECHM": "Tech Mahindra Ltd.", "SAIL": "Steel Authority of India Ltd.", "MRF": "MRF Ltd.", "CESC": "CESC Ltd.", "GMRAIRPORT": "GMR Airports Ltd.", "INDIGO": "InterGlobe Aviation Ltd.", "ONGC": "Oil & Natural Gas Corporation Ltd."}
STOCKS = [Stock(s, n, "x", None, "eval") for s, n in NAMES.items()]


def expected(case):
    return set() if case["stale"] else {(k, v) for k, v in {**case["named"], **case["drivers"]}.items()}


def rules(case, m):
    if is_opinion(case["text"]):
        return set()
    p = company_polarity(case["text"])
    named = {(s, p) for s in m.find(case["text"])} if p else set()
    return named | {(d.driver, d.direction) for d in driver_moves(case["text"])}


async def main(model):
    cases = json.loads(Path("tests/fixtures/news_eval.json").read_text())
    m = Mentions(STOCKS)
    reader = NewsReader(LocalLLMProvider("http://127.0.0.1:11434/v1", model, timeout_seconds=120, json_mode=True))
    tally = {"rules": [0, 0, 0, 0], "model": [0, 0, 0, 0], "combined": [0, 0, 0, 0]}
    seconds = []
    for c in cases:
        want = expected(c)
        t = time.monotonic()
        r = await reader.read(c["text"], m)
        seconds.append(time.monotonic() - t)
        got_model = set() if r is None or r.stale else {*r.named.items(), *((d.driver, d.direction) for d in r.drivers)}
        p = company_polarity(c["text"])
        rr = Reading(False, {}, [], 0.5, opinion=True) if is_opinion(c["text"]) else Reading(False, {s: p for s in m.find(c["text"])} if p else {}, driver_moves(c["text"]), 0.5)
        cr = combine(r, rr, c["text"])
        got_combined = {*cr.named.items(), *((d.driver, d.direction) for d in cr.drivers)}
        for name, got in (("rules", rules(c, m)), ("model", got_model), ("combined", got_combined)):
            t4 = tally[name]
            t4[0] += len(got & want); t4[1] += len(got - want); t4[2] += len(want - got); t4[3] += got == want
            if name == "combined" and got != want:
                print(f"  miss: {c['text'][:70]}\n        want {sorted(want)} got {sorted(got)}")
    for name, (tp, fp, fn, exact) in tally.items():
        prec = tp / (tp + fp) if tp + fp else 0
        rec = tp / (tp + fn) if tp + fn else 0
        print(f"{name:6} exactly right {exact}/{len(cases)}  precision {prec:.2f}  recall {rec:.2f}  wrong signals {fp}")
    print(f"model seconds per item: median {sorted(seconds)[len(seconds) // 2]:.1f}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "qwen3:4b-instruct"))
