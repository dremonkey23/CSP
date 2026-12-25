from __future__ import annotations
import argparse, json
from dataclasses import asdict
from datetime import date
from pathlib import Path
import yaml
from .data_sources.tradier import TradierClient
from .data_sources.alpaca import AlpacaClient
from .data_sources.earnings import NasdaqEarningsClient
from .data_sources.finnhub import FinnhubClient
from .indicators import calculate_rsi
from .scoring import score_candidate
from .report import render_markdown


def universe_tickers(cfg: dict) -> tuple[list[str], dict[str, str]]:
    """Return a deduped ticker list plus optional category metadata.

    Supports the original flat `universe.tickers` config and the newer
    curated `universe.categories` shape used to keep the watchlist broad
    without turning it into an unbounded noisy scan.
    """
    universe = cfg.get('universe') or {}
    seen: set[str] = set()
    tickers: list[str] = []
    categories: dict[str, str] = {}

    for category, symbols in (universe.get('categories') or {}).items():
        for symbol in symbols or []:
            ticker = str(symbol).upper().strip()
            if not ticker:
                continue
            categories.setdefault(ticker, str(category))
            if ticker not in seen:
                seen.add(ticker)
                tickers.append(ticker)

    for symbol in universe.get('tickers') or []:
        ticker = str(symbol).upper().strip()
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        tickers.append(ticker)

    if not tickers:
        raise RuntimeError('No universe tickers configured')
    return tickers, categories


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--config', default='config.yaml')
    args=ap.parse_args()
    cfg=yaml.safe_load(Path(args.config).read_text())
    today=date.today()
    provider = (cfg.get('providers', {}).get('options') or 'tradier').lower()
    if provider == 'alpaca':
        market_data = AlpacaClient()
    elif provider == 'tradier':
        market_data = TradierClient()
    else:
        raise RuntimeError(f'Unsupported options provider: {provider}')
    earnings_clients=[]
    try:
        earnings_clients.append(FinnhubClient())
    except RuntimeError:
        pass
    earnings_clients.append(NasdaqEarningsClient())
    all_scored=[]
    tickers, ticker_categories = universe_tickers(cfg)
    from concurrent.futures import ThreadPoolExecutor

    def scan_one(ticker):
        market_data = AlpacaClient() if provider == 'alpaca' else shared_client
        batch=[]
        price=market_data.get_quote(ticker)
        previous_close=None
        day_change_pct=None
        if hasattr(market_data, 'stock_day_change'):
            try:
                previous_close, day_change_pct = market_data.stock_day_change(ticker, price)
            except Exception:
                previous_close, day_change_pct = None, None
        rsi_14=None
        if hasattr(market_data, 'daily_closes'):
            try:
                rsi_14=calculate_rsi(market_data.daily_closes(ticker), 14)
            except Exception:
                rsi_14=None
        next_earn = None
        if provider=='alpaca' and ticker_categories.get(ticker)!='index_etf' and ticker!='IBIT':
            import requests,re
            try:
                text=requests.get(f'https://finance.yahoo.com/quote/{ticker}/',headers={'User-Agent':'Mozilla/5.0'},timeout=5).text.replace(chr(92),'')
                matches=re.findall(r'"earningsDate":\[\{"raw":\d+,"fmt":"(\d{4}-\d{2}-\d{2})"',text)
                next_earn=min((date.fromisoformat(x) for x in matches if x>=today.isoformat()),default=None)
            except (ValueError,requests.RequestException):
                pass
        for earnings in earnings_clients:
            if next_earn or ticker_categories.get(ticker)=='index_etf' or ticker=='IBIT':break
            if provider=='alpaca' and isinstance(earnings,NasdaqEarningsClient):
                next_earn=earnings._estimated_next_earnings_date(ticker,today)
            else:
                next_earn = earnings.next_earnings_date(ticker, today)
            if next_earn:
                break
        for exp in market_data.expirations(ticker):
            exp_date=date.fromisoformat(exp)
            dte=(exp_date-today).days
            if not (cfg['filters']['min_dte'] <= dte <= cfg['filters']['max_dte']):
                continue
            for cand in market_data.chain(ticker, exp, price):
                cand.rsi_14=rsi_14
                cand.previous_close=previous_close
                cand.day_change_pct=day_change_pct
                cand.earnings_date=next_earn
                cand.category=ticker_categories.get(ticker)
                batch.append(score_candidate(cand, cfg, today))
        return batch
    shared_client=market_data
    with ThreadPoolExecutor(max_workers=5 if provider=='alpaca' else 1) as pool:
        for batch in pool.map(scan_one,tickers):
            all_scored.extend(batch)
    if provider=='alpaca' and len({row.candidate.ticker for row in all_scored}) < .9*len(tickers):
        raise RuntimeError('Incomplete put scan; retaining previous publication')
    if provider=='alpaca':
        from datetime import timedelta
        last=max((r.candidate.quote_time or '')[:10] for r in all_scored)
        if not last or not today-timedelta(days=4)<=date.fromisoformat(last)<=today:
            raise RuntimeError('Stale Alpaca options feed')
        for row in all_scored:
            if (row.candidate.quote_time or '')[:10]!=last:
                row.reject_reason='outdated option quote'
            elif row.candidate.earnings_date is None and row.candidate.category!='index_etf' and row.candidate.ticker!='IBIT':
                row.reject_reason='earnings unknown'
        if not any(not r.reject_reason for r in all_scored):
            raise RuntimeError('No validated puts; check feed')
    out_dir=Path('reports'); out_dir.mkdir(exist_ok=True)
    md=render_markdown(all_scored, cfg.get('ranking',{}).get('top_n',10))
    (out_dir/f'{today.isoformat()}.md').write_text(md)
    serial=[]
    for s in all_scored:
        d=asdict(s)
        d['candidate']['expiry']=s.candidate.expiry.isoformat()
        d['candidate']['earnings_date']=s.candidate.earnings_date.isoformat() if s.candidate.earnings_date else None
        serial.append(d)
    (out_dir/f'{today.isoformat()}.json').write_text(json.dumps(serial, indent=2))
    print(md)

if __name__ == '__main__':
    main()
