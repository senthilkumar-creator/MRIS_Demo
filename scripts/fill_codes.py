"""Fill the mcc and naics columns of a labels CSV from the industry list (config/industries.yaml).

Usage (project folder, venv active):
    python scripts/fill_codes.py --list                       # print the 62 categories with their numbers and codes
    python scripts/fill_codes.py data/labels_testing.csv      # fill mcc / naics from the numbers you typed

How it works: you add a column called industry_id to the CSV and type, for each site, the NUMBER of the category that
matches what the site mainly sells (see --list). The script copies the matching MCC and NAICS into the mcc and naics
columns. You choose the category by reading the site, so the label is still yours. Category 62 ("Other or unclear")
has no codes and leaves mcc and naics empty.
"""
import os
import sys

import pandas as pd
import yaml

PATH = os.path.join(os.path.dirname(__file__), "..", "config", "industries.yaml")
cats = {str(c["id"]): c for c in yaml.safe_load(open(PATH, encoding="utf-8"))["categories"]}

if len(sys.argv) < 2 or sys.argv[1] == "--list":
    for c in cats.values():
        print(f"{c['id']:>3}  {c['name']:<48} MCC {str(c['mcc'] or ''):<5} NAICS {c['naics'] or ''}")
    sys.exit()

df = pd.read_csv(sys.argv[1], dtype=str).fillna("")
if "industry_id" not in df.columns:
    df.insert(df.columns.get_loc("mcc") if "mcc" in df.columns else len(df.columns), "industry_id", "")
    df.to_csv(sys.argv[1], index=False)
    print("Added an empty industry_id column. Type a category number (1-62) for each site, save, and run again.")
    sys.exit()
filled = unknown = 0
for i, v in df["industry_id"].items():
    v = v.strip().split(".")[0]
    if not v:
        continue
    if v not in cats:
        unknown += 1
        print(f"row {i + 2}: '{v}' is not a category number (1-62)")
        continue
    df.at[i, "mcc"], df.at[i, "naics"] = str(cats[v]["mcc"] or ""), str(cats[v]["naics"] or "")
    filled += 1
df.to_csv(sys.argv[1], index=False)
print(f"Filled mcc and naics for {filled} rows ({unknown} problems, {int((df['industry_id'].str.strip() == '').sum())} rows still without a number).")
