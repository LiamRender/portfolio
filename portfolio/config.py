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

# Starting value of the hypothetical model portfolio, in dollars.
START_NAV = 1000.0

# Risk rules (shown on the site; breaches are flagged, nothing is traded automatically).
MAX_POSITION_WEIGHT = 30.0         # % of portfolio; a recorded weight above this fails validation
SHORT_STOP_LOSS = 1.20             # a short is force-covered once it has lost 120%
RISK_RULES_EFFECTIVE = "2026-12-01"  # rules adopted on this date; earlier history is shown for reference only

# Stock-loan (borrow) fees on shorts: real daily Interactive Brokers rates (annual %) from iBorrowDesk,
# archived in data/borrow_fees.csv (see portfolio/borrow.py). Days before a ticker's first real rate use
# tickers.csv borrow_fee, else this default (easy-to-borrow names cost roughly 0.25-0.5%/yr).
BORROW_FEE_URL = "https://www.iborrowdesk.com/api/ticker/{ticker}"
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
