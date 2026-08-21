"""Tools for the stock anomaly triage deep agent.

Both tools hit free, keyless data sources so the example runs with nothing
but a Gemini API key. Swap them for your production data/news providers
(e.g. a paid market-data API, Tavily, NewsAPI) without touching main.py.
"""

from langchain_core.tools import tool


@tool
def get_stock_snapshot(ticker: str) -> dict:
    """Fetch the last 5 trading days of close price and volume for a ticker.

    Args:
        ticker: Stock ticker symbol, e.g. "NVDA" or "TSLA".
    """
    import yfinance as yf

    hist = yf.Ticker(ticker).history(period="5d")
    if hist.empty:
        return {"error": f"No data found for ticker '{ticker}'"}

    records = [
        {
            "date": str(idx.date()),
            "close": round(float(row["Close"]), 2),
            "volume": int(row["Volume"]),
        }
        for idx, row in hist.iterrows()
    ]

    pct_change_3d = None
    avg_volume = sum(r["volume"] for r in records) / len(records)
    if len(records) >= 3:
        pct_change_3d = round(
            (records[-1]["close"] - records[-3]["close"]) / records[-3]["close"] * 100,
            2,
        )

    return {
        "ticker": ticker.upper(),
        "history": records,
        "pct_change_3d": pct_change_3d,
        "avg_5d_volume": int(avg_volume),
        "latest_volume": records[-1]["volume"],
    }


@tool
def escalate_to_compliance(ticker: str, severity: str, reason: str) -> str:
    """Escalate a ticker to the compliance/risk team for human review.

    This is a consequential, notification-sending action — it is gated with
    interrupt_on in main.py so a human must approve it before it "sends".
    Swap the body for a real Slack/PagerDuty/email call in production.

    Args:
        ticker: Stock ticker symbol.
        severity: The severity tier from the anomaly-triage skill (e.g. "Severe").
        reason: 1-3 sentence justification, citing the price move and driver found.
    """
    # In production: post to Slack/PagerDuty/ticketing system here.
    return f"Escalation filed for {ticker} (severity={severity}): {reason}"


@tool
def search_recent_news(query: str, max_results: int = 5) -> list[dict]:
    """Search the web for recent news relevant to a query.

    Args:
        query: Search query, e.g. "NVDA stock surge cause".
        max_results: Max number of results to return (default 5).
    """
    from ddgs import DDGS

    results = []
    with DDGS() as ddgs:
        for r in ddgs.news(query, max_results=max_results):
            results.append(
                {
                    "title": r.get("title"),
                    "source": r.get("source"),
                    "date": r.get("date"),
                    "url": r.get("url"),
                    "snippet": r.get("body"),
                }
            )
    return results
