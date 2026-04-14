# SF Crosswalk Classification Pipeline

A computer vision pipeline that classifies crosswalk types at every street intersection in San Francisco using NAIP aerial imagery and the Claude vision API. Built for [fogline.city](https://fogline.city) urban policy research.

## What It Does

1. **Fetches** ~6,500 SF street intersections from DataSF
2. **Downloads** NAIP aerial imagery (0.6m/px) for each intersection via Microsoft Planetary Computer — using HTTP range requests on Cloud-Optimized GeoTIFFs, no full tile downloads
3. **Classifies** crosswalk type per intersection leg (N/S/E/W) using Claude's vision API
4. **Exports** a GeoJSON dataset for visualization and analysis

Crosswalk types classified: `ladder` (high-visibility continental), `parallel` (standard two-line), `diagonal` (Barnes Dance/scramble), `unmarked`, `none`, `unclear`

Historical vintages available: 2010, 2012, 2014, 2016, 2018, 2020, 2022 — enabling change detection over time.

## Data Sources

| Source | Details |
|--------|---------|
| [DataSF Street Intersections](https://data.sfgov.org/Geographic-Locations-and-Boundaries/Street-Intersections/ctsg-7znq) | ~6,500 intersections, WGS84, public domain |
| [NAIP via Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/dataset/naip) | 0.6m/px aerial imagery, USDA public domain |
| Claude API (claude-opus-4-5) | Vision classification, Anthropic |

## Pipeline Phases

| Phase | Description | Status |
|-------|-------------|--------|
| 1 | Sample download & manual validation (20 intersections) | |
| 2 | Classification pipeline on sample | |
| 3 | Historical comparison (all vintages, sample) | |
| 4 | Full dataset — 2022 vintage, all ~6,500 intersections | |
| 5 | Historical full dataset — all vintages | |
| 6 | GeoJSON export & summary report | |

## Setup

```bash
# Install dependencies (uses uv)
uv sync

# Set environment variables
export ANTHROPIC_API_KEY=...
export PLANETARY_COMPUTER_API_KEY=...   # free at planetarycomputer.microsoft.com
```

## Usage

Run each pipeline step in order:

```bash
uv run python src/01_fetch_intersections.py   # fetch & sample intersections
uv run python src/02_download_naip.py         # download NAIP imagery crops
uv run python src/03_classify.py              # run Claude classification
uv run python src/05_build_geojson.py         # export GeoJSON output
```

Progress is tracked in `data/crosswalks.db` (SQLite) — jobs can be interrupted and resumed.

## Output Format

```json
{
  "type": "Feature",
  "properties": {
    "cnn": "17208000",
    "intersection": "GEARY BLVD & MASONIC AVE",
    "years": {
      "2022": {
        "N": "ladder", "S": "ladder", "E": "parallel", "W": "none",
        "confidence": 0.91,
        "notes": ""
      }
    },
    "latest_year": "2022",
    "latest_N": "ladder",
    "latest_S": "ladder",
    "latest_E": "parallel",
    "latest_W": "none"
  },
  "geometry": { "type": "Point", "coordinates": [-122.45, 37.78] }
}
```

## Cost Estimate

- ~6,500 intersections × ~800 tokens/call ≈ 5.2M input tokens
- Claude Batch API: ~$7.50 for 2022 vintage
- All 7 vintages: ~$52 total

## Known Limitations

- Imagery is from 2022 — ~3.5 years old as of publication
- 0.6m resolution is marginal for distinguishing `parallel` from `unmarked`
- Tree canopy may obscure crosswalk markings (leaf-on collection)
- Classification is probabilistic — manual review recommended for policy decisions
- Does not capture crosswalk condition (faded, damaged) — only type

## Attribution

- NAIP imagery: public domain, USDA FPAC — "USDA NAIP Imagery"
- Intersection data: public domain, SF open data
- Classifications: original work, fogline.city
- Output dataset: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) with USDA attribution
