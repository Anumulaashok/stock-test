from datetime import datetime, timezone

import pytest

from app.datascout.catalog import SourceKind
from app.newsdesk.feeds import FeedItem, filing_symbol, parse_feed
from app.newsdesk.graph import EDGES, GROUPS, members, propagate
from app.newsdesk.rules import company_polarity, driver_moves
from app.newsdesk.service import impacts_for
from app.newsdesk.universe import Mentions, Stock, parse_index_csv

STOCKS = [
    Stock("TCS", "Tata Consultancy Services Ltd.", "Information Technology", None, "nifty100"),
    Stock("INFY", "Infosys Ltd.", "Information Technology", None, "nifty100"),
    Stock("ASIANPAINT", "Asian Paints Ltd.", "Consumer Durables", None, "nifty100"),
    Stock("ONGC", "Oil & Natural Gas Corporation Ltd.", "Oil Gas & Consumable Fuels", None, "nifty100"),
    Stock("BPCL", "Bharat Petroleum Corporation Ltd.", "Oil Gas & Consumable Fuels", None, "nifty100"),
    Stock("INDIGO", "InterGlobe Aviation Ltd.", "Services", None, "nifty100"),
    Stock("HINDUNILVR", "Hindustan Unilever Ltd.", "Fast Moving Consumer Goods", None, "nifty100"),
    Stock("ZENTEC", "Zen Technologies Ltd.", "Capital Goods", None, "smallcap250"),
    Stock("SBIN", "State Bank of India", "Financial Services", None, "nifty100"),
]


def item(title, summary="", link="https://x.in/a"):
    return FeedItem("id", title, summary, link, datetime.now(timezone.utc))


def test_rss_items_are_parsed_with_their_publish_time_and_markup_removed():
    body = b"""<rss><channel><item><title>Zen Technologies Limited</title><link>https://nsearchives.nseindia.in/corporate/ZENTEC_20122026080800_SEPR.pdf</link>
    <description>&lt;b&gt;Press&lt;/b&gt; release</description><pubDate>Sun, 20 Dec 2026 09:38:57 +0530</pubDate></item>
    <item><title></title><link>x</link></item></channel></rss>"""
    [it] = parse_feed(body)
    assert it.summary == "Press release"
    assert it.published_at == datetime(2026, 12, 20, 4, 8, 57, tzinfo=timezone.utc)
    assert filing_symbol(it.link) == "ZENTEC"
    assert parse_feed(b"not xml") == []


def test_index_csv_and_mentions_find_companies_by_name_or_capital_symbol_only():
    rows = parse_index_csv(b"\xef\xbb\xbfCompany Name,Industry,Symbol,Series,ISIN Code\nInfosys Ltd.,Information Technology,INFY,EQ,INE009A01021\n", "nifty100")
    assert rows == [Stock("INFY", "Infosys Ltd.", "Information Technology", "INE009A01021", "nifty100")]
    m = Mentions(STOCKS)
    assert m.find("Tata Consultancy Services bags a deal; INFY slips") == {"TCS", "INFY"}
    assert m.find("tcs is lowercase so it is just a word") == set()
    assert "SBIN" not in m.find("the state bank of a country")  # 'state bank of india' needs all of it


def test_rules_read_driver_moves_and_company_news_and_stay_silent_when_unclear():
    assert {(m.driver, m.direction) for m in driver_moves("Brent crude surges 4% after OPEC cut")} >= {("crude_oil", 1)}
    assert ("interest_rates", -1) in {(m.driver, m.direction) for m in driver_moves("RBI announces 25 bps rate cut")}
    assert ("usd_inr", 1) in {(m.driver, m.direction) for m in driver_moves("Rupee falls to record low against dollar")}
    assert driver_moves("Crude oil in focus ahead of OPEC meet") == []
    assert company_polarity("Zen Technologies bags order worth Rs 300 crore") == 1
    assert company_polarity("Pharma firm gets USFDA warning letter") == -1
    assert company_polarity("Company wins order but net loss widens") == 0


def test_crude_up_reaches_paints_and_fmcg_second_hand_weaker_and_later():
    eff = {e.node: e for e in propagate("crude_oil", +1)}
    assert eff["upstream_oil"].sign == 1 and eff["oil_marketing"].sign == -1
    assert eff["paints"].sign == -1 and eff["paints"].hops == 1
    fmcg = eff["fmcg"]
    assert fmcg.sign == -1 and fmcg.hops == 2 and fmcg.strength < eff["paints"].strength and fmcg.lag_days > eff["paints"].lag_days
    assert "freight" in " ".join(fmcg.path)
    down = {e.node: e.sign for e in propagate("crude_oil", -1)}
    assert down["paints"] == 1 and down["upstream_oil"] == -1
    with pytest.raises(KeyError):
        propagate("unknown_driver", 1)


def test_graph_is_well_formed_and_members_never_invent_a_stock():
    for src, edges in EDGES.items():
        for e in edges:
            assert e.to in GROUPS or e.to in EDGES, (src, e.to)
            assert 0 < e.strength <= 1 and e.sign in (1, -1)
    industries = {s.symbol: s.industry for s in STOCKS}
    assert members("paints", industries) == ["ASIANPAINT"]
    assert members("it_services", industries) == ["INFY", "TCS"]


def test_a_headline_becomes_named_and_knock_on_impacts_with_reasons():
    m = Mentions(STOCKS)
    got = {i.symbol: i for i in impacts_for(item("Brent crude surges 5% as supply tightens"), "news", STOCKS, m)}
    assert got["ONGC"].direction == 1 and got["BPCL"].direction == -1 and got["ASIANPAINT"].direction == -1
    assert got["INDIGO"].direction == -1
    assert got["HINDUNILVR"].hops == 2 and "freight" in got["HINDUNILVR"].path
    filing = impacts_for(item("Zen Technologies Limited", "Zen Technologies bags order worth Rs 300 crore", "https://nsearchives.nseindia.in/corporate/ZENTEC_2012_x.pdf"), SourceKind.FILINGS.value, STOCKS, m)
    assert [(i.symbol, i.direction, i.hops, i.strength) for i in filing] == [("ZENTEC", 1, 0, 0.8)]
    assert impacts_for(item("Markets close flat in quiet trade"), "news", STOCKS, m) == []
