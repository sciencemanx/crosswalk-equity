"""
Step 1.2 & 1.3: Discover NAIP tiles for SF and extract intersection crops.

Uses Microsoft Planetary Computer STAC API to find NAIP 2022 tiles,
then extracts 200x200 pixel crops (~120m x 120m at 0.6m/px) centered
on each sample intersection via COG windowed reads.
"""

import json
import numpy as np
import pandas as pd
import planetary_computer
import pystac_client
import rasterio
from rasterio.windows import from_bounds
from pyproj import Transformer
from PIL import Image
from pathlib import Path

DATA_RAW = Path("data/raw")
DATA_PROCESSED = Path("data/processed")
IMAGERY_DIR = DATA_RAW / "imagery"
IMAGERY_DIR.mkdir(parents=True, exist_ok=True)

SF_BBOX = [-122.52, 37.70, -122.35, 37.84]
NAIP_COLLECTION = "naip"
STAC_ENDPOINT = "https://planetarycomputer.microsoft.com/api/stac/v1"


def discover_tiles(year: str = "2022") -> list:
    """Query Planetary Computer for NAIP tiles covering SF."""
    print(f"Querying NAIP tiles for SF, year {year}...")
    catalog = pystac_client.Client.open(
        STAC_ENDPOINT,
        modifier=planetary_computer.sign_inplace,
    )

    search = catalog.search(
        collections=[NAIP_COLLECTION],
        bbox=SF_BBOX,
        datetime=f"{year}-01-01/{year}-12-31",
    )
    items = list(search.items())
    print(f"Found {len(items)} NAIP tiles:")

    tile_info = []
    for item in items:
        info = {
            "id": item.id,
            "datetime": str(item.datetime),
            "bbox": list(item.bbox),
            "href": item.assets["image"].href,
        }
        tile_info.append(info)
        print(f"  {item.id} — {item.datetime}")

    # Save tile metadata
    meta_path = DATA_RAW / f"naip_tiles_{year}.json"
    with open(meta_path, "w") as f:
        json.dump(tile_info, f, indent=2)
    print(f"Saved tile metadata to {meta_path}")

    return items


def extract_crop(href: str, lat: float, lon: float, size_m: float = 120) -> np.ndarray | None:
    """Extract a square RGB crop centered on lat/lon from a COG."""
    transformer = Transformer.from_crs("EPSG:4326", "EPSG:32610", always_xy=True)
    x, y = transformer.transform(lon, lat)
    half = size_m / 2

    try:
        with rasterio.open(href) as src:
            window = from_bounds(x - half, y - half, x + half, y + half, src.transform)
            data = src.read([1, 2, 3], window=window)  # RGB only
        return np.transpose(data, (1, 2, 0))  # (3, H, W) → (H, W, 3)
    except Exception as e:
        print(f"    Error extracting crop: {e}")
        return None


def point_in_bbox(lon: float, lat: float, bbox: list) -> bool:
    """Check if a point falls within a STAC item's bbox."""
    return bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]


def download_crops(items: list, sample_path: str, year: str = "2022"):
    """Extract crops for all sample intersections."""
    df = pd.read_csv(sample_path)
    # Normalize columns
    df.columns = df.columns.str.lower()

    print(f"\nExtracting crops for {len(df)} intersections...")
    success = 0
    failures = []

    for _, row in df.iterrows():
        cnn = int(row["cnn"])
        lat, lon = row["latitude"], row["longitude"]
        out_path = IMAGERY_DIR / f"{cnn}_{year}.jpg"

        if out_path.exists():
            print(f"  Already exists: {out_path.name}")
            success += 1
            continue

        # Find which tile contains this point
        crop = None
        for item in items:
            if point_in_bbox(lon, lat, item.bbox):
                href = item.assets["image"].href
                print(f"  CNN {cnn}: trying tile {item.id}...")
                crop = extract_crop(href, lat, lon, size_m=120)
                if crop is not None:
                    break

        if crop is not None and crop.size > 0:
            img = Image.fromarray(crop)
            img.save(out_path, "JPEG", quality=95)
            print(f"    Saved {out_path.name} ({crop.shape[0]}x{crop.shape[1]}px)")
            success += 1
        else:
            print(f"    FAILED: CNN {cnn} — no coverage or extraction error")
            failures.append(cnn)

    print(f"\nResults: {success} success, {len(failures)} failures")
    if failures:
        print(f"Failed CNNs: {failures}")


def main():
    items = discover_tiles("2022")
    sample_path = DATA_PROCESSED / "intersections_sample.csv"
    download_crops(items, sample_path, "2022")


if __name__ == "__main__":
    main()
