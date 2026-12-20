"""Every free source the agents may read, by kind. Order within a kind is
preference: the scout tries them in this order and falls back down the
list when one stops answering. No source here needs a key or payment."""

from dataclasses import dataclass
from enum import StrEnum


class SourceKind(StrEnum):
    FILINGS = "filings"
    NEWS = "news"
    UNIVERSE = "universe"


@dataclass(frozen=True)
class FreeSource:
    id: str
    kind: SourceKind
    url: str
    note: str


NSE_ARCHIVE = "https://nsearchives.nseindia.com"

CATALOG: tuple[FreeSource, ...] = (
    FreeSource("nse-announcements", SourceKind.FILINGS, f"{NSE_ARCHIVE}/content/RSS/Online_announcements.xml", "NSE corporate announcements, published as filed"),
    FreeSource("nse-results", SourceKind.FILINGS, f"{NSE_ARCHIVE}/content/RSS/Financial_Results.xml", "NSE financial results filings"),
    FreeSource("nse-board-meetings", SourceKind.FILINGS, f"{NSE_ARCHIVE}/content/RSS/Board_Meetings.xml", "NSE board meeting intimations"),
    FreeSource("et-markets", SourceKind.NEWS, "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms", "Economic Times markets"),
    FreeSource("livemint-markets", SourceKind.NEWS, "https://www.livemint.com/rss/markets", "Mint markets"),
    FreeSource("bs-markets", SourceKind.NEWS, "https://www.business-standard.com/rss/markets-106.rss", "Business Standard markets"),
    FreeSource("moneycontrol-business", SourceKind.NEWS, "https://www.moneycontrol.com/rss/business.xml", "Moneycontrol business"),
    FreeSource("ndtvprofit", SourceKind.NEWS, "https://feeds.feedburner.com/ndtvprofit-latest", "NDTV Profit latest"),
    FreeSource("google-news-markets", SourceKind.NEWS, "https://news.google.com/rss/search?q=NSE+OR+Sensex+OR+Nifty+stock&hl=en-IN&gl=IN&ceid=IN:en", "Google News search, many publishers"),
    FreeSource("nse-nifty100", SourceKind.UNIVERSE, f"{NSE_ARCHIVE}/content/indices/ind_nifty100list.csv", "NIFTY 100 members with industry"),
    FreeSource("nse-midcap150", SourceKind.UNIVERSE, f"{NSE_ARCHIVE}/content/indices/ind_niftymidcap150list.csv", "NIFTY Midcap 150 members with industry"),
    FreeSource("nse-smallcap250", SourceKind.UNIVERSE, f"{NSE_ARCHIVE}/content/indices/ind_niftysmallcap250list.csv", "NIFTY Smallcap 250 members with industry"),
)

BY_ID = {s.id: s for s in CATALOG}
