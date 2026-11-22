"""Customers and retail prices by ISO, and per-utility figures, from EIA Form 861.

File: Sales_Ult_Cust_YYYY.xlsx, sheet "States" (one row per utility x state x balancing
authority x Schedule 4 part).

Schedule 4 parts (EIA-861 instructions):
  A = bundled (utility supplies energy and delivery)
  B = energy-only (supplier such as a CCA; another utility delivers)
  C = delivery-only (the wires utility for B's customers)
  D = bundled service by Texas retail electric providers
Each customer appears once in A, C or D; B duplicates C. So, for a region:
  customers = A + C + D,  MWh = A + C + D,  revenue = A + B + C + D (B = energy part of C's bills)
Cells shown as "." are withheld / not applicable: treated as missing, never zero.

Two kinds of rows in Sales_Ult_Cust are not utilities:
  "Adjustment YYYY" (utility number 99999, data type I = imputed), one per state x BA x part. Per EIA, the
    file's state adjustment covers "non-respondents and customer-sited respondents". In the 2025 file each
    Adjustment row equals the short-form (EIA-861S) utilities of that state and BA, plus customer-sited
    sales (Sales_Ult_Cust_CS), minus the customers of behind-the-meter sellers (who are also counted by
    their local utility), within ~16,000 accounts per cell. So the full file already counts every customer
    once, and the short form must NOT be added to totals.
  Ownership "Behind the Meter": third-party rooftop-solar companies (Sunrun, Tesla, ...) selling on-site
    electricity. Their MWh and revenue are real retail sales and stay in totals; their customers are
    netted out by the Adjustment rows. They are left out of utility lists.
"""

from __future__ import annotations

import io
import zipfile
from collections import defaultdict
from pathlib import Path

import openpyxl

ISO_BY_BA = {"CISO": "CAISO", "ERCO": "ERCOT", "SWPP": "SPP", "MISO": "MISO", "PJM": "PJM", "NYIS": "NYISO", "ISNE": "ISO-NE"}

# Column positions in the "States" sheet (checked against the 2025 header rows).
C_YEAR, C_ID, C_NAME, C_PART, C_SERVICE, C_DTYPE, C_STATE, C_OWNER, C_BA = range(9)
C_REV, C_MWH, C_CUST = 21, 22, 23  # TOTAL revenue (thousand $), sales (MWh), customers


def _num(v):
    return v if isinstance(v, (int, float)) else None


def load_sales(zip_path: Path, year: int) -> list[tuple]:
    with zipfile.ZipFile(zip_path) as zf:
        data = zf.read(f"Sales_Ult_Cust_{year}.xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    rows = list(wb["States"].iter_rows(values_only=True))
    header = rows[2]
    assert header[C_ID] == "Utility Number" and header[C_PART] == "Part" and header[C_BA] == "BA Code", "EIA-861 layout changed"
    return [r for r in rows[3:] if r and r[C_ID] is not None]


# Short form (EIA-861S): ~1,700 small utilities that report only totals per state. Their rows are
# turned into the long-form layout as Part "A" (bundled: 861S filers sell energy and delivery
# together), so every region total includes them.
SF_ID, SF_NAME, SF_OWNER, SF_STATE, SF_BA, SF_REV, SF_MWH, SF_CUST = 1, 2, 3, 4, 5, 6, 7, 8


def load_short_form(zip_path: Path, year: int) -> list[tuple]:
    with zipfile.ZipFile(zip_path) as zf:
        data = zf.read(f"Short_Form_{year}.xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    h = rows[0]
    assert (h[SF_ID], h[SF_STATE], h[SF_BA], h[SF_CUST]) == ("Utility Number", "State", "BA Code", "Total Customers"), "EIA-861S layout changed"
    out = []
    for r in rows[1:]:
        if not r or r[SF_ID] is None:
            continue
        t = [None] * (C_CUST + 1)
        t[C_YEAR], t[C_ID], t[C_NAME], t[C_PART] = year, r[SF_ID], r[SF_NAME], "A"
        t[C_STATE], t[C_OWNER], t[C_BA] = r[SF_STATE], r[SF_OWNER], r[SF_BA]
        t[C_REV], t[C_MWH], t[C_CUST] = r[SF_REV], r[SF_MWH], r[SF_CUST]
        out.append(tuple(t))
    return out


ADJUSTMENT_ID = 99999
BTM_OWNER = "Behind the Meter"


def utility_rows(rows: list[tuple]) -> list[tuple]:
    """Long-form rows that are real utilities (no Adjustment, no behind-the-meter sellers)."""
    return [r for r in rows if r[C_ID] != ADJUSTMENT_ID and r[C_OWNER] != BTM_OWNER]


def check_adjustments(long_rows: list[tuple], short_rows: list[tuple]) -> tuple[list[str], list[str]]:
    """Confirm the short-form utilities are already inside the Adjustment rows (so they are counted once).

    Compares MWh by state x BA: each Adjustment cell should hold at least its short-form MWh
    (it also adds customer-sited sales and imputations). Returns (warnings, info)."""
    adj, sf = defaultdict(float), defaultdict(float)
    for r in long_rows:
        if r[C_ID] == ADJUSTMENT_ID and r[C_PART] != "B":
            adj[(r[C_STATE], r[C_BA])] += _num(r[C_MWH]) or 0
    for r in short_rows:
        sf[(r[C_STATE], r[C_BA])] += _num(r[C_MWH]) or 0
    tot_adj, tot_sf = sum(adj.values()), sum(sf.values())
    short = sorted(k for k, v in sf.items() if v > 10_000 and adj.get(k, 0) < 0.9 * v)
    warn, info = [], []
    if not adj:
        warn.append("EIA-861: no Adjustment rows in Sales_Ult_Cust; short-form utilities may be missing from totals (check EIA's file notes)")
    elif short:
        warn.append(f"EIA-861: {len(short)} state/BA cells have less Adjustment MWh than their short-form utilities "
                    f"(short form may not be included there; totals could miss them): {short[:5]}")
    info.append(f"EIA-861: Adjustment rows {tot_adj/1e6:.1f} TWh vs short-form utilities {tot_sf/1e6:.1f} TWh "
                f"({len(short_rows)} utilities): short form counted through the Adjustment rows, not added again")
    btm = sum(_num(r[C_CUST]) or 0 for r in long_rows if r[C_OWNER] == BTM_OWNER)
    info.append(f"EIA-861: behind-the-meter sellers report {btm:,.0f} customers (netted out by EIA's Adjustment rows; not listed as utilities)")
    return warn, info


def iso_totals(rows: list[tuple], region_of: dict | None = None) -> tuple[dict, list[str]]:
    """Customers, MWh, revenue and average price per region (default: ISO), plus check messages.

    region_of maps BA code -> region id; {ba: ba for ...} gives per-BA totals."""
    region_of = ISO_BY_BA if region_of is None else region_of
    t = defaultdict(lambda: defaultdict(float))
    missing = defaultdict(int)
    for r in rows:
        iso = region_of.get(r[C_BA])
        if not iso:
            continue
        p = r[C_PART]
        for col, key in ((C_CUST, "cust"), (C_MWH, "mwh"), (C_REV, "rev")):
            v = _num(r[col])
            if v is None:
                missing[iso] += 1
                continue
            t[iso][key + p] += v
    out, notes = {}, []
    for iso, x in t.items():
        mwh = x["mwhA"] + x["mwhC"] + x["mwhD"]
        rev_k = x["revA"] + x["revB"] + x["revC"] + x["revD"]
        out[iso] = {
            "customers": round(x["custA"] + x["custC"] + x["custD"]),
            "retail_mwh": round(mwh),
            "avg_price_cents_kwh": round(rev_k * 1000 / (mwh * 1000) * 100, 2) if mwh else None,
            "customers_other_supplier": round(x["custC"]),
        }
        if x["mwhB"] and (not x["mwhC"] or abs(x["mwhB"] - x["mwhC"]) / x["mwhC"] > 0.02):
            notes.append(f"{iso}: energy-only MWh ({x['mwhB']:.0f}) and delivery-only MWh ({x['mwhC']:.0f}) differ by more than 2%")
        if missing[iso]:
            notes.append(f"{iso}: {missing[iso]} withheld/blank cells treated as missing")
    return out, notes


def utilities(rows: list[tuple], region_of: dict | None = None) -> dict[str, list[dict]]:
    """Per region (default: ISO), every utility / retail provider with its customers and bundled price."""
    region_of = ISO_BY_BA if region_of is None else region_of
    u = defaultdict(lambda: defaultdict(float))
    meta = {}
    for r in rows:
        iso = region_of.get(r[C_BA])
        if not iso or r[C_PART] == "B":  # B (energy-only suppliers) shown via their delivery utility's split
            continue
        key = (iso, r[C_ID])
        if key not in meta:
            meta[key] = {"name": r[C_NAME], "ownership": r[C_OWNER], "states": set()}
        meta[key]["states"].add(r[C_STATE])
        p = r[C_PART]
        for col, k in ((C_CUST, "cust"), (C_MWH, "mwh"), (C_REV, "rev")):
            v = _num(r[col])
            if v is not None:
                u[key][k + p] += v
    out = defaultdict(list)
    for (iso, uid), x in u.items():
        cust = x["custA"] + x["custC"] + x["custD"]
        if cust <= 0:
            continue
        bundled_mwh = x["mwhA"] + x["mwhD"]
        bundled_rev = x["revA"] + x["revD"]
        m = meta[(iso, uid)]
        out[iso].append({
            "id": uid,
            "name": m["name"],
            "type": "Retail electric provider" if x["custD"] and not (x["custA"] or x["custC"]) else m["ownership"],
            "states": sorted(m["states"]),
            "customers": round(cust),
            # Average price paid by customers who buy both energy and delivery from this company.
            "bundled_price_cents_kwh": round(bundled_rev / bundled_mwh * 100, 2) if bundled_mwh > 0 else None,
            "share_other_supplier": round(x["custC"] / cust, 4) if cust else None,
        })
    for iso in out:
        out[iso].sort(key=lambda d: -d["customers"])
    return dict(out)
