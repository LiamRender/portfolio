"""Model and thesis links, discovered from public GitHub repositories.

Each ticker links to `<TICKER>.xlsx` in the models repo and `<TICKER>thesis.pdf` in the theses repo,
but only when that file actually exists, so the site never shows a broken link. A URL typed into
tickers.csv (model_url / thesis_url) always wins over the discovered one.
"""
from __future__ import annotations

import json
import time
import urllib.request

from . import config

API = "https://api.github.com/repos/{repo}/contents"


def _list_files(repo: str) -> set[str] | None:
    cache = config.CACHE_DIR / f"gh_{repo.replace('/', '_')}.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < config.CACHE_MAX_AGE_HOURS * 3600:
        return set(json.loads(cache.read_text()))
    try:
        req = urllib.request.Request(API.format(repo=repo), headers={"User-Agent": "portfolio-tracker",
                                                                    "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            names = [f["name"] for f in json.loads(r.read().decode()) if f.get("type") == "file"]
    except Exception:  # offline, rate-limited: build continues without discovered links
        return None
    config.CACHE_DIR.mkdir(exist_ok=True)
    cache.write_text(json.dumps(names))
    return set(names)


def discover(tickers: list[str]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """{ticker: {"model_url": ..., "thesis_url": ...}} for files that exist; plus warnings."""
    out: dict[str, dict[str, str]] = {t: {} for t in tickers}
    warnings = []
    for key, (repo, pattern) in {"model_url": config.MODELS_REPO, "thesis_url": config.THESES_REPO}.items():
        if not repo:
            continue
        files = _list_files(repo)
        if files is None:
            warnings.append(f"Could not list github.com/{repo}; {key.split('_')[0]} links omitted this build.")
            continue
        for t in tickers:
            name = pattern.format(ticker=t)
            if name in files:
                out[t][key] = f"https://github.com/{repo}/blob/{config.LINKS_BRANCH}/{name}"
    return out, warnings
