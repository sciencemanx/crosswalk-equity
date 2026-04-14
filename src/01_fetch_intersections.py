"""
Step 1.1: Fetch SF street intersections from DataSF and select a sample of 20.

DataSF "Intersections by Each Cross Street Permutation" dataset:
https://data.sfgov.org/d/jfxm-zeee
"""

import pandas as pd
import requests
from pathlib import Path

DATA_RAW = Path("data/raw")
DATA_PROCESSED = Path("data/processed")

DATASF_URL = "https://data.sfgov.org/api/views/jfxm-zeee/rows.csv?accessType=DOWNLOAD"


def fetch_intersections():
    """Download the full intersections CSV from DataSF."""
    out_path = DATA_RAW / "intersections.csv"
    if out_path.exists():
        print(f"Already downloaded: {out_path}")
        return pd.read_csv(out_path)

    print("Downloading SF intersections from DataSF...")
    resp = requests.get(DATASF_URL, timeout=60)
    resp.raise_for_status()
    out_path.write_bytes(resp.content)
    print(f"Saved {out_path} ({len(resp.content) / 1024:.0f} KB)")
    return pd.read_csv(out_path)


def select_sample(df: pd.DataFrame, n: int = 20) -> pd.DataFrame:
    """Select a diverse sample of intersections across neighborhoods."""
    print(f"\nFull dataset: {len(df)} rows")
    print(f"Columns: {list(df.columns)}")
    print(f"\nSample rows:")
    print(df.head(3).to_string())

    # Normalize column names to lowercase
    df.columns = df.columns.str.lower()

    # Deduplicate by CNN — the permutation dataset has each intersection multiple times
    df_dedup = df.drop_duplicates(subset=["cnn"]).copy()
    print(f"\nUnique intersections (by CNN): {len(df_dedup)}")

    has_coords = df_dedup.dropna(subset=["latitude", "longitude"])
    print(f"With valid coordinates: {len(has_coords)}")

    # Curated sample of 20 intersections covering different neighborhoods and types.
    target_intersections = [
        # Downtown / Financial District
        ("MARKET ST", "05TH ST"),
        ("GEARY", "POWELL"),
        ("MISSION ST", "03RD ST"),
        # Civic Center
        ("MCALLISTER", "LARKIN"),
        ("GROVE", "VAN NESS"),
        # Richmond District
        ("GEARY", "MASONIC"),
        ("CLEMENT", "06TH AVE"),
        ("BALBOA", "25TH AVE"),
        # Sunset District
        ("IRVING", "19TH AVE"),
        ("JUDAH", "09TH AVE"),
        ("TARAVAL", "SUNSET"),
        # Mission District
        ("MISSION ST", "24TH ST"),
        ("VALENCIA", "16TH"),
        # Castro / Noe Valley
        ("CASTRO", "18TH"),
        ("CHURCH", "24TH"),
        # Bayview / Hunters Point
        ("03RD ST", "EVANS"),
        ("SILVER AVE", "SAN BRUNO"),
        # Haight / Western Addition
        ("HAIGHT", "MASONIC"),
        ("DIVISADERO", "FELL"),
        # North Beach
        ("COLUMBUS", "BROADWAY"),
        # Extra — avoid needing random fill-ins
        ("FULTON", "ARGUELLO"),
    ]

    sample_rows = []
    used = set()

    for street1, street2 in target_intersections:
        if len(sample_rows) >= n:
            break
        # Search in both column orderings
        mask = (
            (df_dedup["street_name_1"].str.upper().str.contains(street1, na=False) &
             df_dedup["street_name_2"].str.upper().str.contains(street2, na=False)) |
            (df_dedup["street_name_1"].str.upper().str.contains(street2, na=False) &
             df_dedup["street_name_2"].str.upper().str.contains(street1, na=False))
        )
        matches = df_dedup[mask].dropna(subset=["latitude", "longitude"])
        if len(matches) > 0:
            row = matches.iloc[0]
            cnn = row["cnn"]
            if cnn not in used:
                sample_rows.append(row)
                used.add(cnn)
                print(f"  Found: {row['street_name_1']} & {row['street_name_2']} (CNN {cnn})")
        else:
            print(f"  NOT FOUND: {street1} & {street2}")

    # Fill remaining slots with random intersections
    if len(sample_rows) < n:
        remaining = has_coords[~has_coords["cnn"].isin(used)]
        extra = remaining.sample(n - len(sample_rows), random_state=42)
        sample_rows.extend(row for _, row in extra.iterrows())
        print(f"  Added {len(extra)} random intersections to reach {n}")

    sample_df = pd.DataFrame(sample_rows)
    print(f"\nSample size: {len(sample_df)}")
    return sample_df


def main():
    df = fetch_intersections()
    sample = select_sample(df, n=20)

    out_path = DATA_PROCESSED / "intersections_sample.csv"
    sample.to_csv(out_path, index=False)
    print(f"\nSaved sample to {out_path}")

    print("\n--- Sample Summary ---")
    for _, row in sample.iterrows():
        print(f"  CNN {row['cnn']}: {row['street_name_1']} & {row['street_name_2']} "
              f"({row['latitude']:.5f}, {row['longitude']:.5f})")


if __name__ == "__main__":
    main()
