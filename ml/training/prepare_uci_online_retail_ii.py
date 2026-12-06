"""Prepare a demonstration churn dataset from UCI Online Retail II.

Source: Chen, D. (2012), https://doi.org/10.24432/C5CG6D
License: Creative Commons Attribution 4.0 International (CC BY 4.0).
"""
import argparse
import json
import zipfile
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

SOURCE = "UCI Online Retail II, https://doi.org/10.24432/C5CG6D"
LICENSE = "CC BY 4.0, https://creativecommons.org/licenses/by/4.0/"
FEATURE_COLUMNS = [
    "observed_at",
    "recency_days",
    "purchase_count_365d",
    "spend_cents_365d",
    "avg_order_cents_365d",
    "event_count_90d",
    "support_events_90d",
    "churned",
]
SOURCE_COLUMN_ALIASES = {
    "invoice_no": ("invoiceno", "invoice"),
    "invoice_date": ("invoicedate",),
    "quantity": ("quantity",),
    "unit_price": ("unitprice", "price"),
    "customer_id": ("customerid",),
}


def read_source(path: Path) -> pd.DataFrame:
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            workbook_names = [name for name in archive.namelist() if Path(name).name.lower().endswith(".xlsx")]
            if len(workbook_names) != 1:
                raise ValueError("Expected exactly one Excel workbook in the UCI ZIP archive")
            workbook_bytes = BytesIO(archive.read(workbook_names[0]))
        excel = pd.ExcelFile(workbook_bytes, engine="openpyxl")
    else:
        excel = pd.ExcelFile(path, engine="openpyxl")

    frames = [excel.parse(sheet_name) for sheet_name in excel.sheet_names]
    return pd.concat(frames, ignore_index=True)


def prepare_dataset(source: pd.DataFrame) -> pd.DataFrame:
    source_columns = {str(column).strip().lower().replace(" ", ""): column for column in source.columns}
    columns = {
        target: next((source_columns[name] for name in aliases if name in source_columns), None)
        for target, aliases in SOURCE_COLUMN_ALIASES.items()
    }
    missing = sorted(name for name, column in columns.items() if column is None)
    if missing:
        raise ValueError(f"Source data is missing columns: {', '.join(missing)}")

    source_names = [columns[name] for name in SOURCE_COLUMN_ALIASES]
    transactions = source[source_names].copy()
    transactions.columns = list(SOURCE_COLUMN_ALIASES)
    transactions["invoice_no"] = transactions["invoice_no"].astype("string").str.strip()
    transactions["invoice_date"] = pd.to_datetime(transactions["invoice_date"], errors="coerce", dayfirst=True)
    transactions["customer_id"] = pd.to_numeric(transactions["customer_id"], errors="coerce")
    transactions["quantity"] = pd.to_numeric(transactions["quantity"], errors="coerce")
    transactions["unit_price"] = pd.to_numeric(transactions["unit_price"], errors="coerce")

    valid_sales = (
        transactions["invoice_no"].notna()
        & ~transactions["invoice_no"].str.upper().str.startswith("C", na=False)
        & transactions["invoice_date"].notna()
        & transactions["customer_id"].notna()
        & (transactions["quantity"] > 0)
        & (transactions["unit_price"] > 0)
    )
    transactions = transactions.loc[valid_sales].copy()
    if transactions.empty:
        raise ValueError("Source data has no identifiable positive sales")

    transactions["amount_cents"] = np.rint(transactions["quantity"] * transactions["unit_price"] * 100).astype("int64")
    orders = transactions.groupby(["customer_id", "invoice_no"], as_index=False).agg(
        invoice_date=("invoice_date", "min"),
        amount_cents=("amount_cents", "sum"),
    )

    first_full_history = orders["invoice_date"].min().normalize() + pd.Timedelta(days=365)
    first_snapshot = first_full_history.to_period("M").start_time
    if first_snapshot < first_full_history:
        first_snapshot += pd.offsets.MonthBegin(1)
    data_end_exclusive = orders["invoice_date"].max().normalize() + pd.Timedelta(days=1)
    last_snapshot = (data_end_exclusive - pd.Timedelta(days=90)).to_period("M").start_time
    snapshot_dates = pd.date_range(first_snapshot, last_snapshot, freq="MS")
    snapshot_dates = [date for date in snapshot_dates if date + pd.Timedelta(days=90) <= data_end_exclusive]
    if not snapshot_dates:
        raise ValueError("Source data does not span a complete 365-day feature window and 90-day label window")

    examples = []
    for observed_at in snapshot_dates:
        history = orders.loc[
            (orders["invoice_date"] >= observed_at - pd.Timedelta(days=365))
            & (orders["invoice_date"] < observed_at)
        ]
        if history.empty:
            continue
        features = history.groupby("customer_id").agg(
            last_purchase_at=("invoice_date", "max"),
            purchase_count_365d=("invoice_no", "nunique"),
            spend_cents_365d=("amount_cents", "sum"),
        )
        features["recency_days"] = (observed_at - features["last_purchase_at"]).dt.days
        features["avg_order_cents_365d"] = features["spend_cents_365d"] / features["purchase_count_365d"]
        future = orders.loc[
            (orders["invoice_date"] >= observed_at)
            & (orders["invoice_date"] < observed_at + pd.Timedelta(days=90)),
            "customer_id",
        ]
        future_customers = set(future.unique())
        features["churned"] = (~features.index.isin(future_customers)).astype("int8")
        features["observed_at"] = observed_at.date().isoformat()
        features["event_count_90d"] = np.nan
        features["support_events_90d"] = np.nan
        examples.append(features.reset_index()[FEATURE_COLUMNS])

    if not examples:
        raise ValueError("Source data did not produce any eligible customer snapshots")
    return pd.concat(examples, ignore_index=True)[FEATURE_COLUMNS]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="UCI Online Retail II .xlsx file or downloaded .zip archive")
    parser.add_argument("--output", type=Path, default=Path("ml/datasets/uci_online_retail_ii_churn.csv"))
    args = parser.parse_args()
    prepared = prepare_dataset(read_source(args.source))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    prepared.to_csv(args.output, index=False)
    metadata = {
        "source": SOURCE,
        "license": LICENSE,
        "attribution": "Chen, D. (2012). Online Retail II [Dataset]. UCI Machine Learning Repository.",
        "rows": len(prepared),
        "observed_at_values": int(prepared["observed_at"].nunique()),
        "churn_positive_rate": float(prepared["churned"].mean()),
        "demonstration_only": True,
        "target_definition": "No positive, non-cancellation purchase during the complete 90 days after observed_at.",
        "transformations": [
            "Features use the prior 365 days; invoices at observed_at are excluded from features and included in the future label window.",
            "Only rows with customer and invoice IDs, positive quantity, positive price, and non-cancellation invoice numbers are treated as purchases.",
            "Event and support counts are missing because this source contains no activity-event or support-ticket data.",
            "Customer IDs are removed from the derived file.",
        ],
        "limitation": "This public retail benchmark is for pipeline demonstration only and is not representative of a RetainAI customer's business data.",
    }
    args.output.with_suffix(".json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
