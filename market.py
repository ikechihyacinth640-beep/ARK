"""ARK read-only market monitoring. Standard-library client; no order routes.

Data services (their data is not automatically open source):
- Kraken Spot public Trades: recent exchange-specific crypto trades, keyless.
  https://docs.kraken.com/exchange/guides/general/historical-data
- Twelve Data /quote: optional free personal key, US shares/ETFs, major FX and
  crypto; limited credits and venue coverage, no public redistribution.
  https://twelvedata.com/docs/market-data/quote
  https://twelvedata.com/pricing
  https://support.twelvedata.com/en/articles/9935903-us-stock-market-data
- Frankfurter v2 (MIT-licensed server): central-bank/official *reference* FX
  data, usually daily; blended values not executable quotes.
  https://frankfurter.dev/
  https://frankfurter.dev/license/

No deposits, wallet access, private exchange endpoints, order placement,
automated investment decisions, or claims of consolidated real-time data.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import decimal
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterable, Iterator

UTC = dt.timezone.utc
MAX_BODY = 1_000_000
ASSETS = {"stock", "forex", "crypto", "etf"}
PROVIDERS = ("auto", "kraken", "frankfurter", "frankfurter-cbn", "twelvedata", "twelvedata-demo")
TWELVE_KEY = "ARK_TWELVEDATA_API_KEY"
PAIR_RE = re.compile(r"^[A-Z0-9]{2,12}/[A-Z0-9]{2,12}$")
STOCK_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")
FX_RE = re.compile(r"^[A-Z]{3}/[A-Z]{3}$")


class MarketError(Exception):
    """Expected, sanitized transport, validation, or provider failure."""

    def __init__(self, message: str, *, limited: bool = False):
        super().__init__(message)
        self.limited = limited


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # Do not forward an Authorization header or silently change destination.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request_json(url: str, *, headers: dict | None = None, timeout: float = 12.0) -> object:
    request = urllib.request.Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "ARK-market-monitor/1", **(headers or {})},
    )
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            data = response.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                raise MarketError("Provider response exceeded the size limit.")
            return json.loads(data)
    except urllib.error.HTTPError as exc:
        raise MarketError(
            f"Provider returned HTTP {exc.code}. "
            + ("Rate limit reached; stop polling and wait for the documented reset." if exc.code == 429
               else "Check provider availability, credentials, and data entitlement."),
            limited=(exc.code == 429),
        ) from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise MarketError("Provider could not be reached within the timeout.") from None
    except (ValueError, UnicodeError):
        raise MarketError("Provider supplied invalid JSON.") from None


# Local process limiter only; other apps or simultaneous processes using the
# same key can consume provider quotas. The provider's own limits prevail.
_limit_lock = threading.Lock()
_td_requests: collections.deque[tuple[float, str]] = collections.deque()
_kraken_last: float | None = None


def _limit_twelve() -> None:
    with _limit_lock:
        now = time.monotonic()
        day = dt.datetime.now(UTC).date().isoformat()
        while _td_requests and _td_requests[0][1] != day:
            _td_requests.popleft()
        if len(_td_requests) >= 800:
            raise MarketError("Local Twelve Data daily free credit limit reached; wait until midnight UTC.", limited=True)
        if sum(now - t < 60 for t, _ in _td_requests) >= 8:
            raise MarketError("Local Twelve Data limit is eight requests per rolling minute.", limited=True)
        _td_requests.append((now, day))


def _pace_kraken() -> None:
    # Kraken recommends one or two seconds between public Trades requests.
    global _kraken_last
    with _limit_lock:
        now = time.monotonic()
        if _kraken_last is not None and now - _kraken_last < 2:
            time.sleep(2 - (now - _kraken_last))
        _kraken_last = time.monotonic()


def _iso(value: dt.datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_timestamp(value: object) -> dt.datetime | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (float, int)) or (
            isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value.strip())
        ):
            epoch = float(value)
            if not math.isfinite(epoch):
                return None
            if epoch > 10**12:  # milliseconds (not assumed for ordinary seconds)
                epoch /= 1000.0
            result = dt.datetime.fromtimestamp(epoch, UTC)
        elif isinstance(value, str):
            result = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            if result.tzinfo is None:
                # The update-at field explicitly represents UTC in the API docs.
                result = result.replace(tzinfo=UTC)
        else:
            return None
        if not 1990 <= result.year <= 2100:
            return None
        return result
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _price(value: object) -> str:
    if isinstance(value, bool) or value is None or len(str(value)) > 64:
        raise MarketError("Provider did not return a valid positive price.")
    try:
        val = decimal.Decimal(str(value))
        if not val.is_finite() or val <= 0 or val.adjusted() > 100 or val.adjusted() < -100:
            raise decimal.InvalidOperation
        return format(val, "f")
    except (decimal.InvalidOperation, ValueError, OverflowError):
        raise MarketError("Provider did not return a valid positive price.") from None


def _safe_metadata(value: object) -> str | None:
    # Treat provider strings as untrusted metadata, not instructions.
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value and len(value) <= 80 and re.fullmatch(r"[A-Za-z0-9 /._()\-]+", value):
        return value
    return None


def _normalize(asset_class: str, symbol: str) -> tuple[str, str]:
    if not isinstance(asset_class, str) or not isinstance(symbol, str):
        raise MarketError("Asset class and symbol must be strings.")
    asset, sym = asset_class.lower().strip(), symbol.upper().strip()
    if asset not in ASSETS:
        raise MarketError("Choose stock, etf, forex, or crypto.")
    regex = FX_RE if asset == "forex" else PAIR_RE if asset == "crypto" else STOCK_RE
    if not regex.fullmatch(sym):
        raise MarketError("Use an explicit ticker or currency pair, e.g. AAPL, EUR/USD, BTC/USD.")
    if "/" in sym and sym.split("/")[0] == sym.split("/")[1]:
        raise MarketError("Base and quote assets must be different.")
    return asset, sym


def _resolve_provider(asset: str, provider: str, has_key: bool) -> str:
    if not isinstance(provider, str):
        raise MarketError("Provider must be a string.")
    provider = provider.strip().lower()
    if provider not in PROVIDERS:
        raise MarketError("Unknown market-data provider.")
    if provider == "auto":
        if asset == "crypto":
            provider = "kraken"
        elif has_key:
            provider = "twelvedata"
        elif asset == "forex":
            provider = "frankfurter"
        else:
            raise MarketError(f"Stocks/ETFs require a private free Twelve Data key in {TWELVE_KEY}; no fake fallback.")
    if provider == "kraken" and asset != "crypto":
        raise MarketError("Kraken support is restricted here to crypto spot pairs.")
    if provider.startswith("frankfurter") and asset != "forex":
        raise MarketError("Frankfurter is a forex reference-rate provider only.")
    if provider == "twelvedata" and not has_key:
        raise MarketError(f"Set {TWELVE_KEY} privately in the environment first.")
    return provider


def _base_output(asset: str, sym: str, provider: str, *, now: dt.datetime | None = None) -> dict:
    return {
        "asset_class": asset,
        "symbol": sym,
        "provider": provider,
        "retrieved_at": _iso(now or dt.datetime.now(UTC)),
        "price": None,
        "currency": sym.split("/")[-1] if "/" in sym else None,
        "as_of": None,
        "as_of_kind": None,
        "age_seconds": None,
        "market_open": None,
        "data_kind": None,
        "freshness": "unknown",
        "note": "",
    }


def _attach_timestamp(out: dict, timestamp: dt.datetime | None, kind: str) -> None:
    if timestamp is None:
        out["note"] += " Provider did not supply a valid observation timestamp."
        return
    out["as_of"] = _iso(timestamp)
    out["as_of_kind"] = kind
    elapsed = (dt.datetime.now(UTC) - timestamp).total_seconds()
    if elapsed < -60:
        out["freshness"] = "future_timestamp_warning"
        out["note"] += " Source time is unexpectedly ahead of the local clock."
        return
    out["age_seconds"] = max(0, int(elapsed))
    if out["market_open"] is False:
        out["freshness"] = "market_closed_last_available"
    elif elapsed > 300:
        out["freshness"] = "older_than_5_minutes"
    else:
        out["freshness"] = "recent_observation"
    # 'recent' does not mean complete coverage or guaranteed streaming.


def _kraken_quote(asset: str, sym: str, timeout: float) -> dict:
    base, counter = sym.split("/")
    # Kraken Spot's common legacy aliases.
    aliases = {"BTC": "XBT", "DOGE": "XDG"}
    pair = aliases.get(base, base) + aliases.get(counter, counter)
    _pace_kraken()
    data = _request_json(
        "https://api.kraken.com/0/public/Trades?" + urllib.parse.urlencode({"pair": pair, "count": 20}),
        timeout=timeout,
    )
    if not isinstance(data, dict):
        raise MarketError("Unexpected Kraken response.")
    if data.get("error"):
        codes = data["error"] if isinstance(data["error"], list) else []
        limited = any("rate limit" in str(c).lower() or "throttl" in str(c).lower() for c in codes)
        raise MarketError(
            "Kraken rate limit reached; wait before polling again." if limited else
            "Kraken rejected the requested spot pair or is unavailable.",
            limited=limited,
        )
    result = data.get("result")
    if not isinstance(result, dict):
        raise MarketError("Missing Kraken trade result.")
    matches = [(k, v) for k, v in result.items() if k != "last" and isinstance(v, list)]
    if len(matches) != 1:
        raise MarketError("No unique matching Kraken spot pair.")
    venue_symbol, trades = matches[0]
    observations = []
    for trade in trades[:1000]:
        if isinstance(trade, list) and len(trade) >= 3:
            timestamp = _parse_timestamp(trade[2])
            if timestamp:
                observations.append((timestamp, trade))
    if not observations:
        raise MarketError("No recent timestamped Kraken trades returned.")
    timestamp, trade = max(observations, key=lambda x: x[0])
    out = _base_output(asset, sym, "kraken")
    out.update(
        price=_price(trade[0]),
        source_symbol=_safe_metadata(venue_symbol),
        data_kind="exchange_last_trade_snapshot",
        note="Latest returned Kraken spot trade, not a composite crypto price or bid/ask quote. REST polling, not a tick stream.",
    )
    _attach_timestamp(out, timestamp, "trade_time")
    return out


def _frankfurter_quote(asset: str, sym: str, provider: str, timeout: float) -> dict:
    base, counter = sym.split("/")
    path = f"/v2/rate/{base.lower()}/{counter.lower()}"
    if provider == "frankfurter-cbn":
        if "NGN" not in (base, counter):
            raise MarketError("CBN reference mode is restricted to pairs containing NGN.")
        path = "/v2/providers/cbn" + path.removeprefix("/v2")
    data = _request_json("https://api.frankfurter.dev" + path, timeout=timeout)
    if not isinstance(data, dict):
        raise MarketError("Unexpected Frankfurter reference rate response.")
    if str(data.get("base", "")).upper() != base or str(data.get("quote", "")).upper() != counter:
        raise MarketError("Frankfurter did not return the requested reference pair.")
    try:
        observation_date = dt.date.fromisoformat(str(data.get("date")))
    except (ValueError, TypeError):
        raise MarketError("Frankfurter did not report a valid reference date.") from None
    out = _base_output(asset, sym, provider)
    out.update(
        price=_price(data.get("rate")),
        as_of=observation_date.isoformat(),
        as_of_kind="reference_date",
        data_kind="official_provider_reference_rate" if provider == "frankfurter-cbn" else "blended_reference_rate",
        freshness="reference_rate_not_live",
        note="Reference FX rate (usually daily), not a live or executable forex quote. Publication date is not a trade time."
        + (" Source: Central Bank of Nigeria via Frankfurter." if provider == "frankfurter-cbn"
           else " Blended data from official sources; not necessarily one central bank's exact rate."),
    )
    return out


def _twelve_quote(asset: str, sym: str, provider: str, key: str | None, timeout: float) -> dict:
    _limit_twelve()
    # Free demo key is for explicit test requests only; not a live integration.
    auth_key = "demo" if provider == "twelvedata-demo" else key
    params = {"symbol": sym, "interval": "1min", "timezone": "UTC", "prepost": "false"}
    data = _request_json(
        "https://api.twelvedata.com/quote?" + urllib.parse.urlencode(params),
        headers={"Authorization": "apikey " + str(auth_key)},
        timeout=timeout,
    )
    if not isinstance(data, dict):
        raise MarketError("Unexpected Twelve Data response.")
    if data.get("status") == "error" or data.get("code") not in (None, 200, "200"):
        code = str(data.get("code", ""))
        limited = code == "429"
        if limited:
            raise MarketError("Twelve Data quota exhausted; stop polling until reset.", limited=True)
        # Don't leak provider messages, credentials or arbitrary upstream content.
        raise MarketError(
            f"Twelve Data did not return this quote (code {code if code.isdigit() and len(code) <= 3 else 'unknown'}); "
            "check the API key, symbol, and free-plan coverage."
        )
    if str(data.get("symbol", "")).upper() != sym:
        raise MarketError("Twelve Data did not return the requested instrument.")
    out = _base_output(asset, sym, provider)
    market_open = data.get("is_market_open")
    note = (
        "Latest one-minute quote/bar from Twelve Data. The free US real-time feed covers approximately 5% "
        "of US trading volume, not the full consolidated market; other venues and symbols depend on the plan."
        if asset in {"stock", "etf"} else
        "Latest one-minute quote/bar from Twelve Data, subject to pair coverage, market hours, source latency and quota."
    )
    out.update(
        price=_price(data.get("close")),
        currency=_safe_metadata(data.get("currency")) or out["currency"],
        exchange=_safe_metadata(data.get("exchange")),
        market_open=market_open if isinstance(market_open, bool) else None,
        data_kind="provider_minute_quote_snapshot",
        note=note,
    )
    quote_time = _parse_timestamp(data.get("last_quote_at"))
    update_time = _parse_timestamp(data.get("last_update_at"))
    bar_time = _parse_timestamp(data.get("timestamp"))
    out["bar_open_at"] = _iso(bar_time) if bar_time else None
    if quote_time:
        _attach_timestamp(out, quote_time, "provider_last_minute_candle")
    elif update_time:
        _attach_timestamp(out, update_time, "provider_reported_update")
    else:
        # Never mislabel opening-candle time as last price update.
        out["note"] += " Only bar opening time, if supplied, is known; freshness is unverified."
    if out["market_open"] is False:
        out["note"] += " Market is closed; this is the last available data, not a live session."
        out["freshness"] = "market_closed_last_available"
    if provider == "twelvedata-demo":
        out["note"] += " Official shared demo key: sample data can be historical or restricted; do not treat as live."
        out["freshness"] = "demo_not_verified_live"
    return out


def get_quote(asset_class: str, symbol: str, provider: str = "auto", *, timeout: float = 12.0) -> dict:
    """Fetch a single current observation using a documented read-only endpoint.

    No API key is accepted from a model prompt. Set a Twelve Data Basic account's
    key privately in ARK_TWELVEDATA_API_KEY if desired. Output timestamps
    distinguish retrieval time from reference dates or actual source times.
    """
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout) or not 0.5 <= timeout <= 30:
        raise MarketError("Timeout must be between 0.5 and 30 seconds.")
    asset, sym = _normalize(asset_class, symbol)
    key = os.environ.get(TWELVE_KEY, "").strip()
    # Prevent CRLF header injection from malformed local configuration.
    if key and (len(key) > 256 or not re.fullmatch(r"[A-Za-z0-9._\-]+", key)):
        raise MarketError("Malformed Twelve Data key configuration.")
    selected = _resolve_provider(asset, provider, bool(key))
    if selected == "kraken":
        return _kraken_quote(asset, sym, timeout)
    if selected.startswith("frankfurter"):
        return _frankfurter_quote(asset, sym, selected, timeout)
    return _twelve_quote(asset, sym, selected, key, timeout)


def _watch_requests(requests: Iterable[tuple]) -> list[tuple[str, str, str]]:
    result = []
    key = bool(os.environ.get(TWELVE_KEY, "").strip())
    for req in requests:
        if not isinstance(req, (tuple, list)) or len(req) not in (2, 3):
            raise MarketError("Each watch item must be (asset_class, symbol[, provider]).")
        asset, sym = _normalize(req[0], req[1])
        p = _resolve_provider(asset, req[2] if len(req) == 3 else "auto", key)
        if p == "twelvedata-demo":
            raise MarketError("A demo key is not a live watch provider.")
        if (asset, sym, p) not in result:
            result.append((asset, sym, p))
        if len(result) > 8:
            raise MarketError("Watch at most eight distinct instruments in this implementation.")
    if not result:
        raise MarketError("Choose at least one instrument to monitor.")
    return result


def watch_quotes(requests: Iterable[tuple], interval_seconds: float | None = None, cycles: int = 5,
                 *, timeout: float = 12.0) -> Iterator[dict]:
    """Yield bounded, timestamped REST polling observations, no trading.

    Defaults throttle Twelve Data to <=720 requests/day if run continuously
    with these symbols (one request per symbol per cycle). Actual account quota
    includes other apps. Keyless reference rates are checked much less often.
    Provider quota errors stop the monitor instead of retrying or bypassing.
    """
    selected = _watch_requests(requests)
    if isinstance(cycles, bool) or not isinstance(cycles, int) or not 1 <= cycles <= 1000:
        raise MarketError("Watch cycles must be from 1 to 1000; rerun explicitly afterward.")
    n_td = sum(p == "twelvedata" for _, _, p in selected)
    n_kraken = sum(p == "kraken" for _, _, p in selected)
    has_reference = any(p.startswith("frankfurter") for _, _, p in selected)
    minimum = max(15, 120 * n_td, 2 * n_kraken, 300 if has_reference else 0)
    suggested = max(minimum, 900 if has_reference else 0)
    interval = suggested if interval_seconds is None else interval_seconds
    if (not isinstance(interval, (float, int)) or isinstance(interval, bool) or not math.isfinite(interval)
            or not minimum <= interval <= 86400):
        raise MarketError(f"Choose a polling interval between {minimum} and 86400 seconds for those feeds.")
    if n_td * cycles > 800:
        raise MarketError("A watch must not exceed the 800-request free Twelve Data daily allowance.")
    for cycle in range(1, cycles + 1):
        start = time.monotonic()
        for asset, sym, source in selected:
            try:
                observation = get_quote(asset, sym, source, timeout=timeout)
                yield {"cycle": cycle, **observation}
            except MarketError as exc:
                yield {
                    "cycle": cycle, "asset_class": asset, "symbol": sym, "provider": source,
                    "retrieved_at": _iso(dt.datetime.now(UTC)), "error": str(exc),
                    "rate_limited": exc.limited,
                }
                if exc.limited:
                    return
        if cycle < cycles:
            time.sleep(max(0.0, interval - (time.monotonic() - start)))


def _watch_arg(token: str) -> tuple[str, str]:
    if ":" not in token:
        raise argparse.ArgumentTypeError("Use asset:SYMBOL, e.g. crypto:BTC/USD.")
    return tuple(token.split(":", 1))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ARK read-only market monitor. No orders or account access.")
    sub = parser.add_subparsers(dest="action", required=True)
    quote = sub.add_parser("quote", help="Fetch one market observation.")
    quote.add_argument("asset_class", choices=sorted(ASSETS))
    quote.add_argument("symbol")
    quote.add_argument("--provider", choices=PROVIDERS, default="auto")
    quote.add_argument("--timeout", type=float, default=12.0)
    watch = sub.add_parser("watch", help="Poll up to eight symbols; JSON lines, finite cycles.")
    watch.add_argument("requests", type=_watch_arg, nargs="+")
    watch.add_argument("--interval", type=float)
    watch.add_argument("--cycles", type=int, default=5)
    watch.add_argument("--timeout", type=float, default=12.0)
    args = parser.parse_args(argv)
    try:
        if args.action == "quote":
            print(json.dumps(get_quote(args.asset_class, args.symbol, args.provider, timeout=args.timeout), ensure_ascii=False))
            return 0
        failed = False
        for item in watch_quotes(args.requests, args.interval, args.cycles, timeout=args.timeout):
            print(json.dumps(item, ensure_ascii=False), flush=True)
            failed |= bool(item.get("error"))
        return int(failed)
    except MarketError as exc:
        print(json.dumps({"error": str(exc), "rate_limited": exc.limited}), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
