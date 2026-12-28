"""Real public sales: UCI "Online Retail II" (Chen, 2012), CC BY 4.0, doi 10.24432/C5CG6D.

Daily sales of a UK online shop between 2009-12-01 and 2011-12-09. The file is downloaded once to
a folder outside the repository, checked against a known SHA-256 and cleaned with the rules below.

Cleaning rules
1. Cancelled invoices (number starts with C) and rows without a positive quantity and price are
   removed. A cancellation is matched to an earlier sale of the same customer, product and quantity
   within 30 days, and that sale is removed too: those pieces never left for good.
2. Codes that are not products (postage, bank charges, samples, manual entries, gift vouchers) are
   removed: a product code starts with five digits.
3. A single invoice line above the 99.9th percentile of its product and above 20 times the median
   line is a wholesale exception. It is capped at that percentile.
4. The shop closes between Christmas and early January: those days stay in the data with no sales.

Product choice (made on the development year only)
At least 40 days with sales in the development year, a first sale in its first 90 days and a last
sale in its last 60 days. The 400 products with the highest sales value are kept.
"""

import hashlib
import io
import json
import os
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

URL = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
SHA256 = "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb"
FIRST_DAY = pd.Timestamp("2009-12-01")
LAST_DAY = pd.Timestamp("2011-12-09")
# Choices are made on the first year. The second year is only used for the published numbers.
TEST_START = pd.Timestamp("2010-12-10")
PRODUCTS = 400
MIN_DAYS_WITH_SALES = 40
CANCEL_WINDOW = pd.Timedelta(days=30)


def data_dir() -> Path:
    """Folder for downloads and results. Override it with STOCKPILOT_DATA_DIR."""
    folder = Path(os.environ.get("STOCKPILOT_DATA_DIR", Path.home() / ".cache" / "stockpilot"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def download() -> Path:
    """Fetch the archive once and check it."""
    target = data_dir() / "raw" / "online_retail_ii.zip"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {URL} (about 41 MB)")
        with urllib.request.urlopen(URL, timeout=60) as response:
            target.write_bytes(response.read())
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if digest != SHA256:
        raise RuntimeError(f"{target} is damaged (SHA-256 {digest}). Delete it and run again.")
    return target


def read_raw() -> pd.DataFrame:
    """All invoice lines of both sheets."""
    cached = data_dir() / "lines.parquet"
    if cached.exists():
        return pd.read_parquet(cached)
    with zipfile.ZipFile(download()) as archive:
        workbook = io.BytesIO(archive.read("online_retail_II.xlsx"))
    sheets = pd.read_excel(workbook, sheet_name=None, engine="calamine", dtype={"StockCode": str})
    lines = pd.concat(sheets.values(), ignore_index=True)
    lines.columns = ["invoice", "code", "name", "quantity", "at", "price", "customer", "country"]
    lines = lines.astype({"invoice": str, "code": str, "name": str, "country": str})
    # The two sheets overlap between 2010-12-01 and 2010-12-09.
    lines = lines.drop_duplicates()
    lines.to_parquet(cached)
    return lines


def clean(lines: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Apply rules 1 to 3 and report how many lines each rule touched."""
    report: dict[str, Any] = {"lines": len(lines)}
    is_product = lines["code"].str.match(r"^\d{5}")
    report["not a product"] = int((~is_product).sum())
    lines = lines[is_product]
    cancelled = lines["invoice"].str.startswith("C")
    usable = ~cancelled & (lines["quantity"] > 0) & (lines["price"] > 0)
    report["cancellations"] = int(cancelled.sum())
    report["no positive quantity or price"] = int((~cancelled & ~usable).sum())
    keys = ["customer", "code", "quantity"]
    returns = lines[cancelled & lines["customer"].notna()].assign(
        quantity=lambda d: -d["quantity"],
        row=np.arange(int((cancelled & lines["customer"].notna()).sum())),
    )
    sales = lines[usable].sort_values("at")
    matched = pd.merge_asof(
        returns.sort_values("at")[[*keys, "at", "row"]],
        sales.reset_index()[[*keys, "at", "index"]].dropna(subset=["customer"]),
        on="at",
        by=keys,
        tolerance=CANCEL_WINDOW,
    )
    undone = matched["index"].dropna().astype(int).unique()
    report["sales removed with their cancellation"] = len(undone)
    sales = sales[~sales.index.isin(undone)]
    groups = sales.groupby("code")["quantity"]
    limit = groups.transform(lambda q: q.quantile(0.999))
    bulk = (sales["quantity"] > limit) & (sales["quantity"] > 20 * groups.transform("median"))
    report["bulk lines capped"] = int(bulk.sum())
    sales = sales.assign(quantity=sales["quantity"].where(~bulk, limit).round())
    return sales, report


def daily_sales() -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Return (days x products quantities, product facts, cleaning report)."""
    quantities_path, facts_path = data_dir() / "daily.parquet", data_dir() / "facts.parquet"
    report_path = data_dir() / "cleaning.json"
    if quantities_path.exists() and facts_path.exists() and report_path.exists():
        report = json.loads(report_path.read_text())
        return pd.read_parquet(quantities_path), pd.read_parquet(facts_path), report
    sales, report = clean(read_raw())
    sales = sales.assign(day=sales["at"].dt.normalize())
    development = sales[sales["day"] < TEST_START]
    facts = development.groupby("code").agg(
        name=("name", "last"),
        price=("price", "median"),
        days=("day", "nunique"),
        first=("day", "min"),
        last=("day", "max"),
    )
    value = development["quantity"] * development["price"]
    facts["value"] = value.groupby(development["code"]).sum()
    keep = (
        (facts["days"] >= MIN_DAYS_WITH_SALES)
        & (facts["first"] <= FIRST_DAY + pd.Timedelta(days=90))
        & (facts["last"] >= TEST_START - pd.Timedelta(days=60))
    )
    report["products with enough history"] = int(keep.sum())
    facts = facts[keep].nlargest(PRODUCTS, "value").sort_index()
    report["products kept"] = len(facts)
    table = sales.pivot_table(index="day", columns="code", values="quantity", aggfunc="sum")
    days = pd.date_range(FIRST_DAY, LAST_DAY, name="day")
    table = table.reindex(index=days, columns=facts.index).fillna(0.0)
    table.to_parquet(quantities_path)
    facts.to_parquet(facts_path)
    report_path.write_text(json.dumps(report))
    return table, facts, report


if __name__ == "__main__":
    quantities, products, summary = daily_sales()
    for label, number in summary.items():
        print(f"{label:42} {number:>10,}")
    products_count, days_count = quantities.shape[1], quantities.shape[0]
    empty = (quantities == 0).mean().mean()
    print(f"{products_count} products, {days_count} days, {empty:.1%} without a sale")
