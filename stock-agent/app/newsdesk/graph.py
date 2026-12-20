"""The impact graph: what moves what.

Nodes are economic drivers (crude oil, the rupee, interest rates...) and
groups of stocks. An edge says "when A rises, B moves this way", with a
strength (0..1) and a typical lag in days. News that moves one node is
propagated along edges, multiplying strengths, so a second-hand effect
(crude up -> freight up -> FMCG margins down) arrives weaker and later
than a direct one, and anything below a floor is dropped.

Groups list NSE symbols explicitly where an industry label is too coarse
(paints and tyres both sit under broad industries); otherwise a group is
every followed stock in an NSE industry."""

from collections import deque
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Edge:
    to: str
    sign: int
    strength: float
    lag_days: int
    why: str


@dataclass(frozen=True)
class Group:
    label: str
    symbols: tuple[str, ...] = ()
    industries: tuple[str, ...] = ()


DRIVERS: dict[str, str] = {
    "crude_oil": "crude oil price",
    "natural_gas": "natural gas price",
    "usd_inr": "dollar vs rupee",
    "interest_rates": "interest rates",
    "monsoon": "monsoon and rural demand",
    "steel_price": "steel prices",
    "coal_price": "coal prices",
    "gold_price": "gold price",
    "copper_aluminium": "copper and aluminium prices",
    "govt_capex": "government infrastructure spending",
    "defence_orders": "defence orders",
    "freight_costs": "freight and transport costs",
    "us_tech_demand": "US technology spending",
    "pharma_regulation": "US drug regulator actions",
}

GROUPS: dict[str, Group] = {
    "upstream_oil": Group("oil and gas producers", ("ONGC", "OIL")),
    "oil_marketing": Group("fuel retailers", ("BPCL", "HINDPETRO", "IOC")),
    "paints": Group("paint makers", ("ASIANPAINT", "BERGEPAINT", "KANSAINER", "INDIGOPNTS", "AKZOINDIA")),
    "tyres": Group("tyre makers", ("MRF", "APOLLOTYRE", "CEATLTD", "BALKRISIND", "JKTYRE")),
    "aviation": Group("airlines", ("INDIGO",)),
    "logistics": Group("logistics", ("CONCOR", "BLUEDART", "TCIEXP", "DELHIVERY", "TCI")),
    "city_gas": Group("city gas distributors", ("IGL", "MGL", "GUJGASLTD")),
    "gas_transmission": Group("gas transmission", ("GAIL", "PETRONET", "GSPL")),
    "fertilisers": Group("fertiliser makers", ("CHAMBLFERT", "COROMANDEL", "RCF", "FACT", "GSFC")),
    "chemicals": Group("chemical makers", industries=("Chemicals",)),
    "fmcg": Group("consumer goods", industries=("Fast Moving Consumer Goods",)),
    "rural_fmcg": Group("rural consumer goods", ("HINDUNILVR", "DABUR", "MARICO", "BRITANNIA", "COLPAL", "EMAMILTD")),
    "tractors_2w": Group("tractors and two-wheelers", ("M&M", "ESCORTS", "HEROMOTOCO", "BAJAJ-AUTO", "TVSMOTOR")),
    "agrochem": Group("agrochemicals", ("PIIND", "UPL", "DHANUKA", "SUMICHEM", "BAYERCROP")),
    "it_services": Group("IT services exporters", industries=("Information Technology",)),
    "pharma_exporters": Group("pharma exporters", ("SUNPHARMA", "DRREDDY", "CIPLA", "LUPIN", "AUROPHARMA", "ZYDUSLIFE", "GLENMARK", "ALKEM", "TORNTPHARM")),
    "banks": Group("banks", ("HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK", "INDUSINDBK", "BANKBARODA", "PNB", "FEDERALBNK", "IDFCFIRSTB", "AUBANK")),
    "nbfc": Group("lenders (NBFC)", ("BAJFINANCE", "CHOLAFIN", "SHRIRAMFIN", "MUTHOOTFIN", "LICHSGFIN", "PNBHOUSING", "M&MFIN", "POONAWALLA")),
    "realty": Group("real estate", industries=("Realty",)),
    "autos": Group("car and truck makers", ("MARUTI", "TATAMOTORS", "M&M", "ASHOKLEY", "EICHERMOT")),
    "steel_makers": Group("steel makers", ("TATASTEEL", "JSWSTEEL", "SAIL", "JINDALSTEL")),
    "cement": Group("cement makers", ("ULTRACEMCO", "AMBUJACEM", "SHREECEM", "ACC", "DALBHARAT", "JKCEMENT", "RAMCOCEM")),
    "coal_miner": Group("coal miner", ("COALINDIA",)),
    "jewellers": Group("jewellers", ("TITAN", "KALYANKJIL", "SENCO")),
    "gold_lenders": Group("gold-loan lenders", ("MUTHOOTFIN", "MANAPPURAM")),
    "metal_producers": Group("copper and aluminium producers", ("HINDALCO", "HINDCOPPER", "NATIONALUM", "VEDL")),
    "cables": Group("cable and wire makers", ("POLYCAB", "KEI", "FINCABLES", "RRKABEL")),
    "capital_goods": Group("capital goods and infra builders", ("LT", "SIEMENS", "ABB", "BHEL", "CGPOWER", "KEC", "NCC")),
    "railways": Group("railway companies", ("RVNL", "IRCON", "IRFC", "RAILTEL", "TITAGARH", "TEXRAIL")),
    "defence": Group("defence makers", ("HAL", "BEL", "BDL", "MAZDOCK", "COCHINSHIP", "GRSE", "DATAPATTNS", "ZENTEC")),
}

EDGES: dict[str, tuple[Edge, ...]] = {
    "crude_oil": (
        Edge("upstream_oil", +1, 0.8, 0, "they sell crude, so a higher price lifts revenue"),
        Edge("oil_marketing", -1, 0.7, 0, "they buy crude and pump prices are sticky, so margins shrink"),
        Edge("paints", -1, 0.6, 30, "crude-based solvents and resins are a big input cost"),
        Edge("tyres", -1, 0.6, 30, "synthetic rubber and carbon black come from crude"),
        Edge("aviation", -1, 0.7, 0, "jet fuel is the largest cost"),
        Edge("chemicals", -1, 0.25, 30, "petrochemical feedstock costs rise, for some chemical makers more than others"),
        Edge("freight_costs", +1, 0.7, 7, "diesel is most of a truck's running cost"),
        Edge("usd_inr", +1, 0.4, 7, "India imports most of its oil, so a costlier bill weakens the rupee"),
    ),
    "natural_gas": (
        Edge("city_gas", -1, 0.6, 15, "gas is their main input"),
        Edge("fertilisers", -1, 0.5, 30, "urea is made from gas"),
        Edge("gas_transmission", +1, 0.3, 0, "higher value moving through their pipes"),
    ),
    "freight_costs": (
        Edge("logistics", -1, 0.4, 15, "fuel surcharges lag cost increases"),
        Edge("fmcg", -1, 0.3, 60, "moving goods to shops costs more and squeezes margins"),
        Edge("cement", -1, 0.4, 30, "cement is heavy and freight is a large share of its cost"),
    ),
    "usd_inr": (
        Edge("it_services", +1, 0.6, 0, "they earn in dollars and spend in rupees"),
        Edge("pharma_exporters", +1, 0.4, 0, "US sales are worth more in rupees"),
        Edge("oil_marketing", -1, 0.3, 0, "crude is paid for in dollars"),
    ),
    "interest_rates": (
        Edge("nbfc", -1, 0.6, 15, "their borrowing costs rise faster than lending rates"),
        Edge("realty", -1, 0.6, 30, "home loans get costlier, so demand slows"),
        Edge("autos", -1, 0.4, 30, "car loans get costlier"),
        Edge("banks", -1, 0.3, 15, "loan growth slows and bond holdings lose value"),
    ),
    "monsoon": (
        Edge("rural_fmcg", +1, 0.5, 60, "a good harvest raises rural spending"),
        Edge("tractors_2w", +1, 0.6, 60, "farm incomes drive tractor and bike sales"),
        Edge("fertilisers", +1, 0.5, 30, "more sowing needs more fertiliser"),
        Edge("agrochem", +1, 0.5, 30, "more sowing needs more crop protection"),
    ),
    "steel_price": (
        Edge("steel_makers", +1, 0.8, 0, "they sell steel"),
        Edge("autos", -1, 0.3, 60, "steel is a large input for vehicles"),
        Edge("capital_goods", -1, 0.3, 60, "fixed-price contracts absorb steel costs"),
    ),
    "coal_price": (
        Edge("coal_miner", +1, 0.6, 0, "it sells coal"),
        Edge("cement", -1, 0.5, 30, "kilns burn coal"),
        Edge("steel_makers", -1, 0.4, 30, "coking coal is a main input"),
    ),
    "gold_price": (
        Edge("jewellers", +1, 0.4, 0, "inventory gains, though high prices can slow buying"),
        Edge("gold_lenders", +1, 0.5, 0, "each gram secures a larger loan"),
    ),
    "copper_aluminium": (
        Edge("metal_producers", +1, 0.8, 0, "they sell the metal"),
        Edge("cables", -1, 0.5, 30, "copper is most of a cable's cost"),
    ),
    "govt_capex": (
        Edge("capital_goods", +1, 0.6, 30, "more projects to bid for"),
        Edge("cement", +1, 0.5, 30, "roads and bridges use cement"),
        Edge("railways", +1, 0.6, 30, "rail spending flows to them"),
        Edge("steel_price", +1, 0.3, 30, "construction demand lifts steel"),
    ),
    "defence_orders": (Edge("defence", +1, 0.7, 0, "orders become revenue"),),
    "us_tech_demand": (Edge("it_services", +1, 0.7, 30, "US clients are most of their business"),),
    "pharma_regulation": (Edge("pharma_exporters", +1, 0.5, 0, "approvals open US sales; warnings close them"),),
}

FLOOR = 0.12
MAX_HOPS = 3


@dataclass(frozen=True)
class Effect:
    node: str
    sign: int
    strength: float
    hops: int
    lag_days: int
    path: tuple[str, ...] = field(default_factory=tuple)


def propagate(driver: str, direction: int, magnitude: float = 1.0) -> list[Effect]:
    """Every group reached from `driver` moving in `direction` (+1/-1),
    strongest path kept per node. Breadth-first with a hop limit, so
    cycles (crude -> rupee -> fuel retailers) cannot loop."""
    if driver not in EDGES and driver not in DRIVERS:
        raise KeyError(driver)
    best: dict[str, Effect] = {}
    queue = deque([Effect(driver, direction, magnitude, 0, 0, (f"{DRIVERS.get(driver, driver)} {'up' if direction > 0 else 'down'}",))])
    while queue:
        cur = queue.popleft()
        if cur.hops >= MAX_HOPS:
            continue
        for e in EDGES.get(cur.node, ()):
            strength = cur.strength * e.strength
            if strength < FLOOR:
                continue
            sign = cur.sign * e.sign
            label = GROUPS[e.to].label if e.to in GROUPS else DRIVERS[e.to]
            nxt = Effect(e.to, sign, strength, cur.hops + 1, cur.lag_days + e.lag_days, cur.path + (f"{label} {'up' if sign > 0 else 'down'}: {e.why}",))
            if e.to not in best or best[e.to].strength < strength:
                best[e.to] = nxt
                queue.append(nxt)
    return [eff for node, eff in best.items() if node in GROUPS]


def members(group: str, industries: dict[str, str]) -> list[str]:
    """Followed symbols in a group. `industries` maps symbol -> NSE
    industry for every followed stock; a listed symbol not followed is
    skipped, so the graph never invents a holding."""
    g = GROUPS[group]
    listed = [s for s in g.symbols if s in industries]
    by_industry = [s for s, ind in industries.items() if ind in g.industries]
    return sorted(set(listed + by_industry))
