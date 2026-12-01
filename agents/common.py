"""Shared helpers for all desk agents: config, data files, and price downloads."""

import datetime as dt
import json
import os
import zlib
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CONFIG = ROOT / "config"

# DESK_FAKE_DATA=1 swaps real downloads for simulated prices (for testing only).
FAKE = os.environ.get("DESK_FAKE_DATA") == "1"


def load(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text())


def save(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=str) + "\n")


def markets():
    return load(CONFIG / "markets.json")


def limits():
    return load(CONFIG / "limits.json")


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def today():
    return utcnow().date()


# ---------------------------------------------------------------- prices

def history(tickers):
    """Return {ticker: Series of daily closes} for about the last year.

    Tickers with no data are simply missing from the result, so the
    calling agent can report them as problems instead of crashing.
    """
    tickers = [t for t in dict.fromkeys(tickers) if t]
    if not tickers:
        return {}
    if FAKE:
        return {t: _fake_series(t) for t in tickers}

    import yfinance as yf

    out = {}
    try:
        df = yf.download(tickers, period="1y", interval="1d", auto_adjust=True,
                         progress=False, group_by="ticker", threads=True)
        for t in tickers:
            s = _close_from(df, t)
            if s is not None and len(s):
                out[t] = s
    except Exception as exc:  # network hiccup: fall back to one-by-one below
        print(f"Batch download failed: {exc}")

    for t in tickers:  # retry anything missing, one at a time
        if t in out:
            continue
        try:
            df = yf.download(t, period="1y", interval="1d", auto_adjust=True, progress=False)
            s = _close_from(df, t)
            if s is not None and len(s):
                out[t] = s
        except Exception as exc:
            print(f"{t}: download failed ({exc})")
    return out


def _close_from(df, ticker):
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        lvl0 = df.columns.get_level_values(0)
        if ticker in lvl0:
            s = df[ticker]["Close"]
        elif "Close" in lvl0:
            s = df["Close"]
            if isinstance(s, pd.DataFrame):
                s = s[ticker] if ticker in s.columns else s.iloc[:, 0]
        else:
            return None
    else:
        if "Close" not in df.columns:
            return None
        s = df["Close"]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    return s.dropna().astype(float)


def _fake_series(ticker, days=260):
    """Deterministic simulated prices so tests give the same result every time."""
    import numpy as np

    rng = np.random.default_rng(zlib.crc32(ticker.encode()) + int(os.environ.get("DESK_FAKE_DAY", "0")))
    end = pd.Timestamp(today())
    idx = pd.bdate_range(end=end, periods=days)
    if ticker.endswith("USD=X"):
        base = {"JPYUSD=X": 0.0067, "HKDUSD=X": 0.128, "GBPUSD=X": 1.27,
                "EURUSD=X": 1.08, "CADUSD=X": 0.72}.get(ticker, 1.0)
        return pd.Series(base * np.exp(np.cumsum(rng.normal(0, 0.003, days))), index=idx)
    start = 20 + (zlib.crc32(ticker.encode()) % 300)
    if ticker.endswith(".L"):
        start *= 10  # London prices are quoted in pence
    drift = rng.normal(0.0004, 0.0008)
    return pd.Series(start * np.exp(np.cumsum(rng.normal(drift, 0.018, days))), index=idx)
