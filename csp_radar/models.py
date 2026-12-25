from dataclasses import dataclass
from datetime import date

@dataclass
class OptionCandidate:
    ticker: str
    stock_price: float
    expiry: date
    dte: int
    strike: float
    bid: float
    ask: float
    mid: float
    delta: float | None
    iv: float | None
    open_interest: int | None
    volume: int | None
    rsi_14: float | None = None
    previous_close: float | None = None
    day_change_pct: float | None = None
    earnings_date: date | None = None
    category: str | None = None
    quote_time: str | None = None

@dataclass
class ScoredCandidate:
    candidate: OptionCandidate
    cash_required: float
    premium_received: float
    breakeven: float
    return_if_expires: float
    annualized_return: float
    distance_otm: float
    assignment_discount: float
    spread_pct: float
    premium_score: float
    assignment_score: float
    liquidity_score: float
    event_score: float
    technical_score: float
    total_score: float
    reject_reason: str | None = None
