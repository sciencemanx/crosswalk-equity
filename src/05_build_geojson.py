"""
Build GeoJSON dataset joining intersections with SFMTA continental crosswalk data.

Outputs a point feature for every SF intersection with:
- ladder crosswalk status (YES / UNDETERMINED / NOT_IN_DATASET)
- install year and repaint date (where available)
- neighborhood and supervisor district
"""

import json
import pandas as pd
from pathlib import Path

DATA_RAW = Path("data/raw")
DATA_OUTPUT = Path("data/output")
DATA_OUTPUT.mkdir(parents=True, exist_ok=True)


def main():
    # Load intersections (deduplicated by CNN)
    ints = pd.read_csv(DATA_RAW / "intersections.csv")
    ints.columns = ints.columns.str.lower()
    ints = ints.drop_duplicates(subset="cnn")

    # Load continental crosswalks (intersections only)
    cross = pd.read_csv(DATA_RAW / "continental_crosswalks.csv")
    cross = cross[cross["nodelayer"].str.upper() == "INTERSECTIONS"].copy()

    # Join
    merged = ints.merge(
        cross[["cnn", "continental", "yr_install", "last_repaint_date",
               "analysis_neighborhood", "supervisor_district"]],
        on="cnn",
        how="left",
    )

    merged["continental"] = merged["continental"].fillna("NOT_IN_DATASET")
    merged["yr_install"] = merged["yr_install"].fillna(0).astype(int)

    # Build GeoJSON
    features = []
    for _, row in merged.iterrows():
        lat, lon = row["latitude"], row["longitude"]
        if pd.isna(lat) or pd.isna(lon):
            continue

        props = {
            "cnn": int(row["cnn"]),
            "street_1": row.get("street_name_1", ""),
            "street_2": row.get("street_name_2", ""),
            "continental": row["continental"],
            "yr_install": row["yr_install"] if row["yr_install"] > 0 else None,
            "last_repaint": row.get("last_repaint_date"),
            "neighborhood": row.get("analysis_neighborhood"),
            "supervisor_district": int(row["supervisor_district"]) if pd.notna(row.get("supervisor_district")) else None,
        }
        # Clean NaN values
        props = {k: (v if pd.notna(v) else None) for k, v in props.items()}

        feature = {
            "type": "Feature",
            "properties": props,
            "geometry": {
                "type": "Point",
                "coordinates": [round(lon, 6), round(lat, 6)],
            },
        }
        features.append(feature)

    geojson = {
        "type": "FeatureCollection",
        "features": features,
    }

    out_path = DATA_OUTPUT / "sf_crosswalks.geojson"
    with open(out_path, "w") as f:
        json.dump(geojson, f)
    print(f"Wrote {len(features)} features to {out_path}")
    print(f"File size: {out_path.stat().st_size / 1024 / 1024:.1f} MB")

    # Summary stats
    cont = merged["continental"].value_counts()
    print(f"\nSummary:")
    for status, count in cont.items():
        print(f"  {status}: {count} ({count/len(merged)*100:.1f}%)")

    # Also export CSV
    csv_path = DATA_OUTPUT / "sf_crosswalks.csv"
    export_cols = ["cnn", "street_name_1", "street_name_2", "latitude", "longitude",
                   "continental", "yr_install", "last_repaint_date",
                   "analysis_neighborhood", "supervisor_district"]
    merged[[c for c in export_cols if c in merged.columns]].to_csv(csv_path, index=False)
    print(f"Wrote CSV to {csv_path}")


if __name__ == "__main__":
    main()
