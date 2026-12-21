"""Per-transfer (history-free) features for IBM AML. Every value is a function of its own row."""

from __future__ import annotations

import polars as pl

PAYMENT_FORMATS = ["ACH", "Bitcoin", "Cash", "Cheque", "Credit Card", "Reinvestment", "Wire"]
# Droppable tabular groups ('tabular+graph-format'). Every AMLworld laundering attempt is
# ACH, so the format one-hots are a dataset artifact the format-blind model must not see.
TABULAR_GROUPS: dict[str, list[str]] = {"format": [f"fmt_{f}" for f in PAYMENT_FORMATS]}


def ibm_tabular_features(df: pl.DataFrame, currencies: list[str]) -> pl.DataFrame:
    """Numeric feature frame aligned row-for-row with ``df``.

    ``df`` must already have USD amounts (``add_usd_amounts``). ``currencies`` fixes
    the one-hot columns so every split gets the same layout.
    """
    exprs = [
        pl.col("amount_paid_usd").log1p().alias("log_amount_paid_usd"),
        pl.col("amount_received_usd").log1p().alias("log_amount_received_usd"),
        (pl.col("amount_received_usd") / pl.col("amount_paid_usd").clip(lower_bound=1e-9)).alias(
            "usd_received_over_paid"
        ),
        ((pl.col("amount_paid") % 1) == 0).cast(pl.Int8).alias("whole_amount"),
        ((pl.col("amount_paid") % 100) == 0).cast(pl.Int8).alias("round_100"),
        (pl.col("payment_currency") == pl.col("receiving_currency"))
        .cast(pl.Int8)
        .alias("same_currency"),
        (pl.col("src") == pl.col("dst")).cast(pl.Int8).alias("self_transfer"),
        (pl.col("from_bank") == pl.col("to_bank")).cast(pl.Int8).alias("same_bank"),
        # Hour only: the data spans ~2.5 weeks, so weekday mostly encodes the
        # simulation's schedule rather than behaviour.
        pl.col("timestamp").dt.hour().cast(pl.Int8).alias("hour"),
    ]
    exprs += [
        (pl.col("payment_format") == f).cast(pl.Int8).alias(f"fmt_{f}") for f in PAYMENT_FORMATS
    ]
    exprs += [(pl.col("payment_currency") == c).cast(pl.Int8).alias(f"pay_{c}") for c in currencies]
    exprs += [
        (pl.col("receiving_currency") == c).cast(pl.Int8).alias(f"recv_{c}") for c in currencies
    ]
    return df.select(exprs)
