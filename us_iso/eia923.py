"""Annual generation by fuel for each balancing authority, from EIA Form 923 (plant level, final).

File: EIA923_Schedules_2_3_4_5_M_12_YYYY_Final.xlsx, sheet "Page 1 Generation and Fuel Data".
Each row is a plant x prime mover x fuel with its annual net generation (MWh) and the plant's
balancing authority. This is EIA's most complete plant-level record, so it's used for every
region's annual mix: "generation from power plants located in the region" (including industrial
plants that use some of their own output on site).
"""

from __future__ import annotations

import io
import zipfile
from collections import defaultdict
from pathlib import Path

import openpyxl

# EIA fuel codes -> our categories (EIA-923 instructions, fuel type codes).
FUEL_CODES = {
    "NG": "gas", "OG": "gas", "BFG": "gas", "PG": "gas", "SGC": "gas",
    "BIT": "coal", "SUB": "coal", "LIG": "coal", "RC": "coal", "SC": "coal", "WC": "coal", "SGP": "coal",
    "DFO": "oil", "RFO": "oil", "JF": "oil", "KER": "oil", "PC": "oil", "WO": "oil",
    "NUC": "nuclear", "WAT": "hydro", "SUN": "solar", "WND": "wind", "GEO": "geothermal",
    "WDS": "biomass", "WDL": "biomass", "BLQ": "biomass", "LFG": "biomass", "OBG": "biomass",
    "AB": "biomass", "OBS": "biomass", "OBL": "biomass", "SLW": "biomass", "MSB": "biomass",
    "MSN": "waste", "MSW": "waste", "TDF": "waste",
    "MWH": "storage",  # batteries, net: charging is negative (pumped hydro "WAT"/PS: see category())
    "WH": "other", "PUR": "other", "OTH": "other", "H2": "other",
}
CATEGORIES = ["solar", "wind", "hydro", "geothermal", "biomass", "nuclear", "gas", "coal", "oil", "waste", "other", "storage"]
RENEWABLE = {"solar", "wind", "hydro", "geothermal", "biomass"}


def category(fuel: str, prime_mover: str) -> str | None:
    """Our category for one EIA-923 row. Pumped-storage hydro (prime mover "PS") reports fuel "WAT"
    but is storage: its net generation is negative (pumping uses more than it returns), so counting
    it as hydro would subtract pumping losses from conventional hydro and from the renewable share.
    Matches EIA-930, which reports "Hydropower Excluding Pumped Storage" separately."""
    if prime_mover == "PS":
        return "storage"
    return FUEL_CODES.get(fuel)


def load(zip_path: Path, year: int, split_ca: set | None = None) -> tuple[dict, list[str]]:
    """Annual MWh by category for every balancing authority, plus notes (unknown fuel codes).

    split_ca: BA codes whose California plants are keyed separately as "<BA>-CA" (see groups.py);
    merge_split() undoes it."""
    name = f"EIA923_Schedules_2_3_4_5_M_12_{year}_Final.xlsx"
    with zipfile.ZipFile(zip_path) as zf:
        data = zf.read(name)
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    rows = wb["Page 1 Generation and Fuel Data"].iter_rows(values_only=True)
    header = None
    for i, r in enumerate(rows):
        if i == 5:
            header = [str(c).replace("\n", " ") if c else "" for c in r]
            break
    ba = header.index("Balancing Authority Code")
    fuel = header.index("Reported Fuel Type Code")
    ng = header.index("Net Generation (Megawatthours)")
    st = header.index("Plant State")
    pm = header.index("Reported Prime Mover")
    out = defaultdict(lambda: defaultdict(float))
    unknown = defaultdict(float)
    for r in rows:
        if not r or not r[ba]:
            continue
        v = r[ng] if isinstance(r[ng], (int, float)) else None
        if v is None:
            continue
        cat = category(r[fuel], r[pm])
        if cat is None:
            unknown[r[fuel]] += v
            cat = "other"
        key = f"{r[ba]}-CA" if split_ca and r[ba] in split_ca and r[st] == "CA" else r[ba]
        out[key][cat] += v
    notes = [f"EIA-923 fuel code {k!r} not mapped ({v/1e3:.0f} GWh), counted as other" for k, v in unknown.items() if abs(v) > 1000]
    return {k: dict(v) for k, v in out.items()}, notes


def mix(annual: dict) -> tuple[dict, float, float]:
    """Shares of positive generation (storage excluded), renewable share, total MWh."""
    gen = {k: v for k, v in annual.items() if k != "storage" and v > 0}
    tot = sum(gen.values())
    shares = {k: round(v / tot, 5) for k, v in sorted(gen.items(), key=lambda x: -x[1])} if tot else {}
    ren = sum(v for k, v in gen.items() if k in RENEWABLE) / tot if tot else 0
    return shares, ren, tot


def merge_split(plants: dict) -> dict:
    """Undo load(split_ca=...): add each "<BA>-CA" entry back into its BA."""
    out: dict = {}
    for k, v in plants.items():
        base = k[:-3] if isinstance(k, str) and k.endswith("-CA") else k
        d = out.setdefault(base, {})
        for c, x in v.items():
            d[c] = d.get(c, 0) + x
    return out
