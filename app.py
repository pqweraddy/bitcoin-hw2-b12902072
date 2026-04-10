"""
DAT.co Monitor — mNAV & Premium to NAV Tracker
Tracks MicroStrategy (MSTR) Bitcoin treasury indicators:
  - mNAV (Modified Net Asset Value multiple)
  - Premium / Discount to NAV
  - BTC NAV per share vs. stock price
"""

import os
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests
import yfinance as yf
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

load_dotenv()

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Historical BTC holdings for MicroStrategy / Strategy (MSTR)
# Source: Company press releases and SEC 8-K filings
# Format: (ISO date of announcement, cumulative BTC held after purchase)
# ---------------------------------------------------------------------------
MSTR_BTC_HOLDINGS = [
    ("2020-08-11",  21_454),
    ("2020-09-14",  38_250),
    ("2020-12-21",  70_470),
    ("2021-01-22",  71_079),
    ("2021-02-24",  90_531),
    ("2021-03-05",  91_326),
    ("2021-04-05",  91_064),   # small sale
    ("2021-05-18",  92_079),
    ("2021-06-21", 105_085),
    ("2021-08-24", 108_992),
    ("2021-09-13", 114_042),
    ("2021-11-01", 121_044),
    ("2021-12-09", 122_478),
    ("2022-01-31", 125_051),
    ("2022-04-05", 129_218),
    ("2022-06-28", 129_699),
    ("2022-09-20", 130_000),
    ("2022-12-28", 132_500),
    ("2023-03-23", 138_955),
    ("2023-06-28", 152_800),
    ("2023-09-24", 158_245),
    ("2023-12-26", 189_150),
    ("2024-02-26", 193_000),
    ("2024-03-18", 214_246),
    ("2024-06-20", 226_331),
    ("2024-09-13", 252_220),
    ("2024-11-18", 331_200),
    ("2024-11-25", 386_700),
    ("2024-12-02", 402_100),
    ("2024-12-09", 423_650),
    ("2024-12-16", 439_000),
    ("2024-12-23", 444_262),
    ("2024-12-30", 446_400),
    ("2025-01-13", 450_000),
    ("2025-01-27", 471_107),
    ("2025-02-24", 499_226),
    ("2025-03-03", 506_137),
    ("2025-03-24", 528_185),
]

# ---------------------------------------------------------------------------
# Historical shares outstanding — post-split equivalent (actual share count)
# MSTR executed a 10-for-1 forward split on 2024-08-01.
# Pre-split values are already converted to post-split equivalents here.
# ---------------------------------------------------------------------------
MSTR_SHARES_HISTORY = [
    ("2020-08-01",  99_000_000),
    ("2021-01-01", 103_000_000),
    ("2021-06-01", 107_000_000),
    ("2021-12-01", 109_000_000),
    ("2022-06-01", 111_000_000),
    ("2023-01-01", 113_000_000),
    ("2023-07-01", 118_000_000),
    ("2024-01-01", 131_000_000),
    ("2024-04-01", 155_000_000),
    ("2024-07-01", 170_000_000),
    ("2024-09-01", 200_000_000),
    ("2024-11-01", 212_000_000),
    ("2024-12-01", 218_000_000),
    ("2025-01-01", 222_000_000),
    ("2025-02-01", 226_000_000),
    ("2025-03-01", 230_000_000),
]

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _parse_date(d: str) -> datetime:
    return datetime.strptime(d, "%Y-%m-%d")


def get_btc_holdings(date_str: str) -> int | None:
    """Step-function lookup: returns latest disclosed holdings on or before date."""
    target = _parse_date(date_str)
    result = None
    for d, btc in MSTR_BTC_HOLDINGS:
        if _parse_date(d) <= target:
            result = btc
        else:
            break
    return result


def get_shares_outstanding(date_str: str) -> int:
    """Approximate shares outstanding using step-function lookup."""
    target = _parse_date(date_str)
    result = 230_000_000  # default to latest
    for d, shares in MSTR_SHARES_HISTORY:
        if _parse_date(d) <= target:
            result = shares
        else:
            break
    return result


def fetch_btc_prices(days: int) -> dict[str, float]:
    """Fetch historical BTC/USD closing prices via yfinance."""
    start = (datetime.now(timezone.utc) - timedelta(days=days + 5)).strftime("%Y-%m-%d")
    hist = yf.Ticker("BTC-USD").history(start=start)
    prices = {}
    for date_ts, row in hist.iterrows():
        prices[date_ts.strftime("%Y-%m-%d")] = float(row["Close"])
    return prices


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/data")
def get_data():
    period = request.args.get("period", "1y")

    period_days = {
        "1m": 30, "3m": 90, "6m": 180,
        "1y": 365, "2y": 730, "max": 1800,
    }
    days = period_days.get(period, 365)
    yf_period_map = {"1m": "1mo", "3m": "3mo", "6m": "6mo", "max": "5y"}
    yf_period = yf_period_map.get(period, period)

    try:
        # -- MSTR stock price history -----------------------------------------
        mstr = yf.Ticker("MSTR")
        hist = mstr.history(period=yf_period)
        if hist.empty:
            return jsonify({"error": "No stock data returned from Yahoo Finance"}), 500

        # -- Bitcoin price history --------------------------------------------
        btc_prices = fetch_btc_prices(days)

        # -- Build per-day records --------------------------------------------
        records = []
        for date_ts, row in hist.iterrows():
            date_str = date_ts.strftime("%Y-%m-%d")
            btc_price = btc_prices.get(date_str)
            btc_held = get_btc_holdings(date_str)
            shares = get_shares_outstanding(date_str)

            if btc_price is None or btc_held is None:
                continue

            stock_price = float(row["Close"])
            market_cap = stock_price * shares
            btc_nav = btc_held * btc_price
            nav_per_share = btc_nav / shares

            if btc_nav > 0:
                mnav = market_cap / btc_nav
                premium_pct = (mnav - 1) * 100
            else:
                mnav = None
                premium_pct = None

            records.append({
                "date": date_str,
                "stock_price": round(stock_price, 2),
                "btc_price": round(btc_price, 0),
                "btc_holdings": btc_held,
                "shares": shares,
                "nav_per_share": round(nav_per_share, 2),
                "mnav": round(mnav, 3) if mnav is not None else None,
                "premium_pct": round(premium_pct, 1) if premium_pct is not None else None,
                "market_cap_b": round(market_cap / 1e9, 2),
                "btc_nav_b": round(btc_nav / 1e9, 2),
            })

        # -- Summary stats ----------------------------------------------------
        valid_premiums = [r["premium_pct"] for r in records if r["premium_pct"] is not None]
        valid_mnavs = [r["mnav"] for r in records if r["mnav"] is not None]
        latest = records[-1] if records else {}

        summary = {
            "latest_date": latest.get("date"),
            "current_mnav": latest.get("mnav"),
            "current_premium_pct": latest.get("premium_pct"),
            "current_btc_holdings": latest.get("btc_holdings"),
            "current_btc_price": latest.get("btc_price"),
            "current_stock_price": latest.get("stock_price"),
            "current_nav_per_share": latest.get("nav_per_share"),
            "current_market_cap_b": latest.get("market_cap_b"),
            "current_btc_nav_b": latest.get("btc_nav_b"),
            "avg_premium_pct": round(float(np.mean(valid_premiums)), 1) if valid_premiums else None,
            "max_premium_pct": round(float(np.max(valid_premiums)), 1) if valid_premiums else None,
            "min_premium_pct": round(float(np.min(valid_premiums)), 1) if valid_premiums else None,
            "avg_mnav": round(float(np.mean(valid_mnavs)), 3) if valid_mnavs else None,
        }

        return jsonify({"data": records, "summary": summary, "ticker": "MSTR"})

    except requests.RequestException as e:
        return jsonify({"error": f"Failed to fetch BTC prices: {e}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/ai_summary")
def get_ai_summary():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return jsonify({"available": False, "error": "GEMINI_API_KEY not configured"})

    try:
        from google import genai

        period = request.args.get("period", "1y")
        summary_json = request.args.get("summary", "{}")
        summary = json.loads(summary_json)

        prompt = f"""You are a financial analyst specializing in Digital Asset Treasury (DAT) companies.

MicroStrategy (MSTR, now "Strategy") holds Bitcoin as its primary treasury asset and is the largest corporate Bitcoin holder.

Current metrics (as of {summary.get("latest_date", "latest available")}):
- mNAV multiple: {summary.get("current_mnav")}x
  (mNAV = Market Cap ÷ BTC NAV; >1 means investors pay a premium over raw Bitcoin value)
- Premium to NAV: {summary.get("current_premium_pct")}%
- Bitcoin holdings: {f"{summary.get('current_btc_holdings', 0):,}"} BTC
- Bitcoin price: ${f"{summary.get('current_btc_price', 0):,.0f}"}
- Stock price: ${summary.get("current_stock_price")}
- NAV per share: ${summary.get("current_nav_per_share")}
- Market cap: ${summary.get("current_market_cap_b")}B
- BTC NAV: ${summary.get("current_btc_nav_b")}B

Period statistics ({period}):
- Average premium to NAV: {summary.get("avg_premium_pct")}%
- Maximum premium: {summary.get("max_premium_pct")}%
- Minimum premium: {summary.get("min_premium_pct")}%
- Average mNAV multiple: {summary.get("avg_mnav")}x

Please provide a concise analysis covering:
1. **Current valuation** — Is the premium high or low historically? What does the mNAV multiple signal?
2. **Trend interpretation** — What does the range between min/max premiums tell us about investor sentiment?
3. **Key risks** — What should investors watch for with this type of leveraged Bitcoin exposure?

Keep it to 3 focused paragraphs. Use plain language, not jargon-heavy finance-speak."""

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            # model="gemini-2.5-flash",
            model="gemma-3-1b-it",
            contents=prompt,
        )

        return jsonify({"available": True, "summary": response.text})

    except ImportError:
        return jsonify({"available": False, "error": "google-genai package not installed"})
    except Exception as e:
        return jsonify({"available": False, "error": str(e)})


@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "ai_available": bool(os.getenv("GEMINI_API_KEY"))})


if __name__ == "__main__":
    app.run(debug=True, port=5001)
