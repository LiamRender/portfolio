"""Project-wide settings. Edit these, not the code, to change methodology knobs."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
THESES_DIR = ROOT / "theses"
SITE_DIR = ROOT / "site"
CACHE_DIR = ROOT / ".cache"

TRADES_CSV = DATA_DIR / "trades.csv"
TICKERS_CSV = DATA_DIR / "tickers.csv"
CATALYSTS_CSV = DATA_DIR / "catalysts.csv"
PROFILE_JSON = DATA_DIR / "profile.json"
BORROW_FEES_CSV = DATA_DIR / "borrow_fees.csv"

BENCHMARK = "SPY"

# Sector benchmark for the biotech-heavy book: XBI (SPDR S&P Biotech, equal-weighted, so it tracks the
# small/mid-cap names the book holds far better than cap-weighted IBB or XLV). Shown alongside SPY;
# all CAPM alpha and beta math stays on SPY.
SECTOR_BENCHMARK = "XBI"
SECTOR_BENCHMARK_NAME = "SPDR S&P Biotech ETF"

# tickers.csv sectors counted as biotech / pharma / life sciences in the "biotech vs. other" breakdown.
LIFE_SCIENCE_SECTORS = {"Biopharma", "Biotech", "Pharma", "Life Science Tools", "Diagnostics", "Medical Devices",
                        "Healthcare"}
LIFE_SCIENCE_LABEL = "Biotech & life sciences"
OTHER_LABEL = "Other sectors"

# Starting value of the hypothetical model portfolio, in dollars.
START_NAV = 1000.0

# Risk rules (shown on the site; breaches are flagged, nothing is traded automatically).
MAX_POSITION_WEIGHT = 30.0         # % of portfolio; a recorded weight above this fails validation
SHORT_STOP_LOSS = 1.20             # a short is force-covered once it has lost 120%
RISK_RULES_EFFECTIVE = "2026-12-01"  # rules adopted on this date; earlier history is shown for reference only
# Long cap (applied automatically): when a day's long buys take total longs above LONG_CAP_TRIGGER of NAV,
# every long is trimmed by the same fraction to LONG_CAP_TARGET. Applies to the whole history.
LONG_CAP_TRIGGER = 1.00
LONG_CAP_TARGET = 0.98
# Pair trades: legs opened together as one idea. The site groups the legs in its trade tables, and the
# long cap leaves them alone (they count toward long exposure but are never cap-trimmed, and buying
# them does not trigger the cap). `opened` is the legs' OPEN date in trades.csv.
PAIR_TRADES = [
    dict(name="MSTR / IBIT", legs=("MSTR", "IBIT"), opened="2025-08-28",
         label="2:1 pair: short MSTR against long bitcoin (IBIT)"),
]
LONG_CAP_EXEMPT = {t for p in PAIR_TRADES for t in p["legs"]}

# Stock-loan (borrow) fees on shorts: real daily Interactive Brokers rates (annual %) from iBorrowDesk,
# archived in data/borrow_fees.csv (see portfolio/borrow.py). Days before a ticker's first real rate use
# tickers.csv borrow_fee, else this default (easy-to-borrow names cost roughly 0.25-0.5%/yr).
BORROW_FEE_URL = "https://www.iborrowdesk.com/api/ticker/{ticker}"
# History older than iBorrowDesk's one-year window: IBKR rates condensed from ChartExchange exports by
# `python -m portfolio.borrow_import` (date,ticker,fee,source). The live archive wins on any overlapping date.
BORROW_BACKFILL_CSV = DATA_DIR / "borrow_fees_backfill.csv"
BORROW_BACKFILL_START = "2025-01-01"
# IBKR updates its rate file every ~15 minutes; the daily rate is the last update before this ET clock time
# (this rule reproduces iBorrowDesk's daily series exactly on every overlapping day).
BORROW_DAILY_CUTOFF = "16:30"
DEFAULT_BORROW_FEE = 0.5

# Model / thesis files are linked automatically when they exist in these public repos.
# (repo, filename pattern); set the repo to "" to turn discovery off.
MODELS_REPO = ("LiamRender/models", "{ticker}.xlsx")
THESES_REPO = ("LiamRender/theses", "{ticker}thesis.pdf")
LINKS_BRANCH = "main"

# Beta estimation: weekly returns over this many weeks, ending at the date the beta is "as of".
BETA_WEEKS = 104
BETA_MIN_WEEKS = 52
# Fallback when there is too little weekly history: daily returns, at least this many days.
BETA_MIN_DAYS = 60

# Price history must start early enough to estimate the first position's beta.
HISTORY_LOOKBACK_DAYS = 800

# Trades held fewer days than this show no annualized return (it would be meaningless).
MIN_DAYS_TO_ANNUALIZE = 90

# A recorded price this far from that day's market close is flagged as a probable typo.
PRICE_SANITY_TOLERANCE = 0.25

# Rolling window (trading days) for the rolling-beta chart.
ROLLING_BETA_DAYS = 63

# Risk-free rate fallback (annual, decimal) if neither FRED nor ^IRX can be fetched.
RF_FALLBACK = 0.04

# Price cache freshness for local runs (hours). GitHub Actions always starts cold.
CACHE_MAX_AGE_HOURS = 12
