"""IBM AMLworld loader (Kaggle: ealtman2019/ibm-transactions-for-anti-money-laundering-aml).

Files for a variant such as ``HI-Small``:
  HI-Small_Trans.csv      one row per transfer (an edge between two accounts)
  HI-Small_Patterns.txt   laundering attempts, each a block of transfer rows

Accounts are only unique within a bank, so an account node is (bank, account).
Amounts come in many currencies; ``add_usd_amounts`` normalises them using
exchange rates implied by cross-currency transfers in the data itself.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from pathlib import Path

import polars as pl

TRANS_COLUMNS = [
    "timestamp",
    "from_bank",
    "from_account",
    "to_bank",
    "to_account",
    "amount_received",
    "receiving_currency",
    "amount_paid",
    "payment_currency",
    "payment_format",
    "is_laundering",
]
_SCHEMA = {
    "timestamp": pl.Utf8,
    "from_bank": pl.Utf8,
    "from_account": pl.Utf8,
    "to_bank": pl.Utf8,
    "to_account": pl.Utf8,
    "amount_received": pl.Float64,
    "receiving_currency": pl.Utf8,
    "amount_paid": pl.Float64,
    "payment_currency": pl.Utf8,
    "payment_format": pl.Utf8,
    "is_laundering": pl.Int8,
}
# Columns that identify one transfer, used to join pattern rows to transactions.
MATCH_KEY = [
    "timestamp",
    "from_bank",
    "from_account",
    "to_bank",
    "to_account",
    "amount_paid",
    "payment_currency",
    "payment_format",
]
USD = "US Dollar"


def _normalise(df: pl.DataFrame) -> pl.DataFrame:
    """Parse timestamps, strip leading zeros from bank ids, build account node keys."""
    df = df.with_columns(
        pl.col("timestamp").str.strptime(pl.Datetime("us"), "%Y/%m/%d %H:%M"),
        pl.col("from_bank").str.strip_chars().cast(pl.Int64),
        pl.col("to_bank").str.strip_chars().cast(pl.Int64),
        pl.col("from_account").str.strip_chars(),
        pl.col("to_account").str.strip_chars(),
    )
    return df.with_columns(
        src=pl.format("{}:{}", "from_bank", "from_account"),
        dst=pl.format("{}:{}", "to_bank", "to_account"),
    )


def _read_rows(source, has_header: bool) -> pl.DataFrame:
    return pl.read_csv(
        source, has_header=has_header, new_columns=TRANS_COLUMNS, schema_overrides=_SCHEMA
    )


def load_transactions(root: str | Path, variant: str = "HI-Small") -> pl.DataFrame:
    """Load transfers sorted by time, with a stable ``txn_id`` that breaks timestamp ties.

    Timestamps have minute resolution, so many transfers share one; ``txn_id``
    (file order within a minute) is the deterministic tie-break that every
    feature computation must respect.
    """
    df = _normalise(_read_rows(Path(root) / f"{variant}_Trans.csv", has_header=True))
    df = df.with_row_index("file_row").sort(["timestamp", "file_row"], maintain_order=True)
    return df.with_row_index("txn_id").drop("file_row")


def estimate_usd_rates(df: pl.DataFrame) -> dict[str, float]:
    """Units of each currency per 1 USD, from the median implied rate of USD transfers.

    Uses transfers paid in USD and received in currency C (rate = received/paid),
    plus those paid in C and received in USD (rate = paid/received).
    """
    a = df.filter(
        (pl.col("payment_currency") == USD)
        & (pl.col("receiving_currency") != USD)
        & (pl.col("amount_paid") > 0)
    ).select(
        currency=pl.col("receiving_currency"),
        rate=pl.col("amount_received") / pl.col("amount_paid"),
    )
    b = df.filter(
        (pl.col("receiving_currency") == USD)
        & (pl.col("payment_currency") != USD)
        & (pl.col("amount_received") > 0)
    ).select(
        currency=pl.col("payment_currency"), rate=pl.col("amount_paid") / pl.col("amount_received")
    )
    med = pl.concat([a, b]).group_by("currency").agg(pl.col("rate").median())
    rates = dict(zip(med["currency"].to_list(), med["rate"].to_list(), strict=True))
    rates[USD] = 1.0
    return rates


def add_usd_amounts(df: pl.DataFrame, rates: dict[str, float] | None = None) -> pl.DataFrame:
    """Add ``amount_paid_usd`` / ``amount_received_usd``. Fit ``rates`` on train data only."""
    rates = rates if rates is not None else estimate_usd_rates(df)
    currencies = set(df["payment_currency"].unique()) | set(df["receiving_currency"].unique())
    missing = currencies - rates.keys()
    if missing:
        raise ValueError(f"no USD rate for currencies: {sorted(missing)}")
    return df.with_columns(
        amount_paid_usd=pl.col("amount_paid")
        / pl.col("payment_currency").replace_strict(rates, return_dtype=pl.Float64),
        amount_received_usd=pl.col("amount_received")
        / pl.col("receiving_currency").replace_strict(rates, return_dtype=pl.Float64),
    )


@dataclass
class Attempt:
    attempt_id: int
    pattern: str  # e.g. FAN-OUT, CYCLE, SCATTER-GATHER
    detail: str  # e.g. "Max 16-degree Fan-Out"
    rows: list[str]


_BEGIN = re.compile(r"^BEGIN LAUNDERING ATTEMPT - ([A-Z\-]+)\s*:?\s*(.*)$")


def parse_patterns(path: str | Path) -> list[Attempt]:
    attempts: list[Attempt] = []
    current: Attempt | None = None
    for raw in Path(path).read_text().splitlines():
        line = raw.strip()
        if not line:
            continue
        if m := _BEGIN.match(line):
            current = Attempt(len(attempts), m.group(1), m.group(2).strip(), [])
        elif line.startswith("END LAUNDERING ATTEMPT"):
            if current is not None:
                attempts.append(current)
            current = None
        elif current is not None:
            current.rows.append(line)
    return attempts


def attempts_frame(attempts: list[Attempt]) -> pl.DataFrame:
    """One row per (attempt, transfer), normalised like ``load_transactions``."""
    lines, ids, patterns = [], [], []
    for a in attempts:
        lines += a.rows
        ids += [a.attempt_id] * len(a.rows)
        patterns += [a.pattern] * len(a.rows)
    if not lines:
        return pl.DataFrame(schema={**_SCHEMA, "attempt_id": pl.Int64, "pattern": pl.Utf8})
    df = _read_rows(io.StringIO("\n".join(lines)), has_header=False)
    return _normalise(df).with_columns(attempt_id=pl.Series(ids), pattern=pl.Series(patterns))


def attach_attempts(trans: pl.DataFrame, attempts: list[Attempt]) -> pl.DataFrame:
    """Add ``attempt_id`` / ``pattern`` columns (null for transfers in no attempt).

    If one transfer appears in several attempts, the first attempt wins.
    """
    att = (
        attempts_frame(attempts)
        .select([*MATCH_KEY, "attempt_id", "pattern"])
        .unique(subset=MATCH_KEY, keep="first", maintain_order=True)
    )
    return trans.join(att, on=MATCH_KEY, how="left", coalesce=True).sort("txn_id")
