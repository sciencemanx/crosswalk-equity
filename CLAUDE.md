# SF Crosswalk Classification Pipeline
## fogline.city urban policy research

Build a pipeline that:
1. Fetches SF street intersections from DataSF
2. Downloads NAIP aerial imagery for each intersection via Microsoft Planetary Computer
3. Classifies crosswalk type per intersection leg using the Claude vision API
4. Outputs a GeoJSON dataset for fogline.city visualization

---

## Background & Data Sources

### NAIP (National Agriculture Imagery Program)
- **What it is**: USDA public domain aerial imagery, freely available with no usage restrictions
- **Resolution**: 0.6m/px GSD for California (since 2018 standard). Older vintages are 1m/px.
- **Bands**: RGBN (4-band: Red, Green, Blue, Near-Infrared). Use RGB for classification.
- **Format**: Cloud-Optimized GeoTIFF (COG) — supports HTTP range requests, no full file download needed
- **California vintages available**: 2009, 2010, 2012, 2014, 2016, 2018, 2020, 2022
- **Most recent for SF**: 2022 (3+ years old as of 2026 — note this limitation in outputs)
- **Horizontal accuracy**: within 6 meters of ground control points
- **Known limitation**: Collected during agricultural growing season (leaf-on). For SF this is fine.
- **Attribution required**: "USDA NAIP Imagery" in any published outputs

### Access Method: Microsoft Planetary Computer STAC API
- Free, no API key required for basic access (key gives higher rate limits — register free at planetarycomputer.microsoft.com)
- Python libraries: `pystac-client`, `planetary-computer`, `rasterio`, `rioxarray`
- Collection ID: `naip`
- STAC endpoint: `https://planetarycomputer.microsoft.com/api/stac/v1`
- Items are quarter-quad tiles (~4km x 5km). SF fits within ~4-6 tiles per vintage.
- Use `rasterio.windows` to extract intersection crops from COG without downloading full tiles.

### SF Intersections: DataSF
- Dataset: "Street Intersections" — https://data.sfgov.org/Geographic-Locations-and-Boundaries/Street-Intersections/ctsg-7znq
- ~6,500 intersections with CNN IDs, street names, lat/lng (WGS84)
- Download as CSV or GeoJSON. CNN (Centerline Node Network) ID is the stable unique key.
- Filter out freeway intersections if desired (they have no pedestrian crosswalks)

### Crosswalk Typology
Classify each intersection **per leg** (N, S, E, W):
- `ladder` — high-visibility / continental (parallel bars with two edge lines). Most visible from aerial.
- `parallel` — standard two-line only. Harder to distinguish at 0.6m.
- `diagonal` — Barnes Dance / scramble (diagonal markings). Rare, very visible.
- `unmarked` — legal crosswalk at intersection, but no paint
- `none` — no crosswalk on this leg (e.g., freeway on-ramp, non-intersection leg)
- `unclear` — imagery resolution insufficient or obscured (tree canopy, shadows, vehicles)

---

## Project Structure

```
sf-crosswalk-classifier/
├── CLAUDE.md               ← this file
├── data/
│   ├── raw/
│   │   ├── intersections.csv        # from DataSF
│   │   └── imagery/                 # downloaded NAIP crops (JPG/PNG)
│   ├── processed/
│   │   ├── intersections_sample.csv # Phase 1 sample (20 intersections)
│   │   └── classifications/         # JSON results per intersection
│   └── output/
│       └── sf_crosswalks.geojson    # final dataset
├── src/
│   ├── 01_fetch_intersections.py
│   ├── 02_download_naip.py
│   ├── 03_classify.py
│   ├── 04_export_geojson.py
│   └── utils/
│       ├── naip.py                  # NAIP/STAC helpers
│       ├── imagery.py               # crop/window extraction
│       └── classify.py             # Claude API classification helpers
├── notebooks/
│   └── explore.ipynb               # spot-check imagery and results
├── requirements.txt
└── README.md
```

---

## Phases

Work through phases sequentially. **Do not proceed to the next phase until the current phase is validated.**

---

### Phase 1: Sample Download & Manual Validation (20 intersections)

Goal: Prove the full stack works end-to-end before touching all 6,500 intersections.

**Step 1.1 — Fetch intersections**
- Download the DataSF Street Intersections CSV
- Load into a dataframe, inspect columns
- Select a diverse sample of 20 intersections covering:
  - Different neighborhoods (Downtown, Richmond, Mission, Sunset, Bayview)
  - Known high-visibility crosswalks (near schools, transit hubs)
  - Mix of intersection types
- Save as `data/processed/intersections_sample.csv`

**Step 1.2 — NAIP tile discovery**
- Use `pystac-client` to query Planetary Computer for NAIP tiles covering SF
- Query: collection=`naip`, bbox=[-122.52, 37.70, -122.35, 37.84], datetime=`2022-01-01/2022-12-31`
- Print all matching items (should be ~4-6 tiles). Log their item IDs and capture dates.
- Save tile metadata to `data/raw/naip_tiles_2022.json`

**Step 1.3 — Crop extraction**
- For each of the 20 sample intersections:
  - Find which NAIP tile(s) contain the intersection point
  - Use `rasterio` windowed reads (HTTP range requests on COG) to extract a 200x200 pixel crop (~120m x 120m at 0.6m/px) centered on the intersection lat/lng
  - Save as RGB JPEG to `data/raw/imagery/{cnn_id}_2022.jpg`
  - Also extract a tighter 100x100 crop for each cardinal leg (~30m offset from center)
- Log any failures (intersection outside tile coverage, etc.)

**Step 1.4 — Visual spot check**
- Create a simple HTML page or print a grid in the notebook showing all 20 intersection crops
- Manually verify: Does the imagery look correct? Are crosswalks visible? Is the resolution adequate?
- Document observations in a `notes/phase1_validation.md` file

**Validation gate**: All 20 crops must download successfully and look reasonable before proceeding.

---

### Phase 2: Classification Pipeline (20 sample intersections)

Goal: Build and validate the Claude classification pipeline on the sample.

**Step 2.1 — Classifier function**
- Write `src/utils/classify.py` with a `classify_intersection(img_path, cnn_id)` function
- Use the Anthropic Python SDK with `claude-opus-4-5` (best vision accuracy)
- Send the full intersection crop (200x200) — not individual leg crops
- System prompt engineering:
  ```
  You are classifying aerial imagery of San Francisco street intersections for urban planning research.
  You are looking at a {width}m x {height}m crop of NAIP aerial imagery at 0.6m/px resolution.
  The image center is the intersection. North is up.
  ```
- User prompt:
  ```
  Classify the crosswalk type for each leg of this intersection.
  
  Legs: N (top), S (bottom), E (right), W (left)
  
  Classes:
  - ladder: high-visibility continental crosswalk (parallel bars + two edge lines)
  - parallel: standard two white lines only
  - diagonal: diagonal/scramble crosswalk markings
  - unmarked: intersection leg exists but no painted crosswalk
  - none: no street/crosswalk on this leg
  - unclear: cannot determine from imagery (shadows, vehicles, resolution)
  
  Respond ONLY with valid JSON, no preamble:
  {"N": "...", "S": "...", "E": "...", "W": "...", "confidence": 0.0-1.0, "notes": "optional string"}
  ```
- Parse response with `json.loads()`, handle JSON parse errors gracefully
- Return a structured dict; on failure return `{"N": "error", "S": "error", "E": "error", "W": "error", "confidence": 0, "notes": "parse error"}`

**Step 2.2 — Run classifier on sample**
- Run `classify_intersection()` on all 20 sample intersections
- Save raw results to `data/processed/classifications/{cnn_id}.json`
- Log token usage and estimated cost

**Step 2.3 — Manual accuracy check**
- For each of the 20 intersections, compare Claude's classification to ground truth
- Ground truth: manually inspect the crops yourself + cross-reference Google Street View
- Create `notes/phase2_accuracy.md` tracking:
  - Overall accuracy per class
  - Common failure modes (e.g., "parallel often confused with unmarked")
  - Notes on imagery quality issues
- Target: >80% accuracy on ladder vs non-ladder before proceeding

**Step 2.4 — Prompt iteration**
- If accuracy is below target, iterate on the prompt
- Try: adding visual description hints, adjusting crop size, sending leg-level crops separately
- Document what worked in `notes/phase2_accuracy.md`

**Validation gate**: >80% classification accuracy on the 20-sample manual review.

---

### Phase 3: Historical Comparison (sample intersections, all vintages)

Goal: Demonstrate the historical capability before full dataset expansion.

**Step 3.1 — Multi-vintage download**
- For the same 20 intersections, download crops for ALL available CA NAIP years:
  - 2010, 2012, 2014, 2016, 2018, 2020, 2022
- Note: pre-2018 imagery is 1m/px (vs 0.6m). Adjust crop size to maintain consistent geographic extent.
- Save as `data/raw/imagery/{cnn_id}_{year}.jpg`
- Some years may have no coverage for SF — log gaps.

**Step 3.2 — Classify all vintages**
- Run classifier on all downloaded crops
- Save to `data/processed/classifications/{cnn_id}_{year}.json`

**Step 3.3 — Change detection spot check**
- For a few intersections, manually verify that year-over-year changes make sense
- Example: An intersection upgraded to ladder crosswalks should show the change in the correct year
- Document in `notes/phase3_change_detection.md`

**Validation gate**: Historical pipeline runs cleanly; at least one real change detected in sample.

---

### Phase 4: Full Dataset (all ~6,500 intersections, 2022 only)

Goal: Run the full SF crosswalk inventory for the 2022 vintage.

**Step 4.1 — Rate limiting & batching**
- Claude API: use `anthropic.Batch` (Batch API) for cost efficiency (~50% discount)
- Batch all 6,500 classification requests in a single batch job
- Alternatively, if using synchronous API: add `time.sleep(0.1)` between requests, handle 429s with exponential backoff
- Log progress to a SQLite database (`data/crosswalks.db`) so the job can resume if interrupted:
  - Table: `intersections(cnn_id, status, year, result_json, timestamp)`
  - Status values: `pending`, `downloaded`, `classified`, `error`

**Step 4.2 — NAIP download for full dataset**
- Load all NAIP tiles for SF 2022 into memory as rasterio datasets (they're small enough)
- Extract all 6,500 crops in a single pass, ordered by tile to minimize HTTP requests
- Expected storage: ~6,500 × ~50KB ≈ 325MB

**Step 4.3 — Full classification run**
- Run via Batch API
- Monitor batch status, poll until complete
- Parse and store all results to SQLite

**Step 4.4 — QA pass**
- Flag low-confidence results (confidence < 0.6) for manual review
- Flag intersections where all 4 legs returned `unclear` — likely imagery issue
- Generate summary statistics:
  - Class distribution (% ladder, parallel, unmarked, etc.)
  - Low-confidence rate
  - Error rate

**Validation gate**: <5% error rate, <15% `unclear` rate citywide.

---

### Phase 5: Historical Full Dataset (all vintages, all intersections)

Goal: Extend the full dataset to all available NAIP years.

- Repeat Phase 4 for vintages: 2010, 2012, 2014, 2016, 2018, 2020
- Add `year` column to SQLite schema
- Expected total: ~6,500 × 7 vintages = ~45,500 classification records

---

### Phase 6: Export & Output

**Step 6.1 — GeoJSON export**
- Join classifications back to the DataSF intersection geometry
- Output `data/output/sf_crosswalks.geojson`:
  ```json
  {
    "type": "Feature",
    "properties": {
      "cnn": "17208000",
      "intersection": "GEARY BLVD & MASONIC AVE",
      "years": {
        "2022": {
          "N": "ladder", "S": "ladder", "E": "parallel", "W": "none",
          "confidence": 0.91, "notes": ""
        },
        "2020": { ... },
        ...
      },
      "latest_year": "2022",
      "latest_N": "ladder",
      "latest_S": "ladder",
      "latest_E": "parallel",
      "latest_W": "none"
    },
    "geometry": { "type": "Point", "coordinates": [...] }
  }
  ```
- Also export a flat CSV for tabular analysis

**Step 6.2 — Summary report**
- Generate `data/output/summary.md` with:
  - Total intersections classified
  - Class distribution by year (table)
  - Neighborhoods with highest/lowest ladder crosswalk rates
  - Intersections where type changed between vintages (upgrade events)
  - Data quality notes (cloud cover, resolution limitations)

---

## Technical Notes

### Rasterio windowed read pattern (use this, don't download full tiles)
```python
import rasterio
from rasterio.windows import from_bounds
from pyproj import Transformer

def extract_crop(href: str, lat: float, lon: float, size_m: float = 120) -> np.ndarray:
    """Extract a square crop centered on lat/lon from a COG via HTTP range request."""
    transformer = Transformer.from_crs("EPSG:4326", "EPSG:32610", always_xy=True)
    x, y = transformer.transform(lon, lat)
    half = size_m / 2
    
    with rasterio.open(href) as src:
        window = from_bounds(x - half, y - half, x + half, y + half, src.transform)
        data = src.read([1, 2, 3], window=window)  # RGB only
    
    # data shape: (3, H, W), dtype uint8
    return np.transpose(data, (1, 2, 0))  # → (H, W, 3)
```

### Planetary Computer STAC query pattern
```python
import planetary_computer
import pystac_client

catalog = pystac_client.Client.open(
    "https://planetarycomputer.microsoft.com/api/stac/v1",
    modifier=planetary_computer.sign_inplace,
)

SF_BBOX = [-122.52, 37.70, -122.35, 37.84]

items = list(catalog.search(
    collections=["naip"],
    bbox=SF_BBOX,
    datetime="2022-01-01/2022-12-31",
).items())

# Access COG href
href = planetary_computer.sign(items[0].assets["image"].href)
```

### NAIP tile naming convention
Items are named like: `ca_m_3712213_ne_10_060_20220816_20221101`
- `ca` = state
- `m` = mosaic
- `3712213` = quarter quad ID
- `ne` = quadrant
- `10` = UTM zone
- `060` = 0.60m GSD
- `20220816` = acquisition date
- `20221101` = processing date

### CRS notes
- NAIP is in UTM (zone 10N for SF = EPSG:32610)
- DataSF intersections are WGS84 (EPSG:4326)
- Always reproject before computing windows

### Cost estimate
- 6,500 intersections × ~800 tokens/call ≈ 5.2M input tokens
- Claude Batch API (claude-opus-4-5): ~$7.50 at batch pricing
- 7 vintages × $7.50 ≈ $52 total for full historical dataset

---

## Environment Setup

```bash
pip install pystac-client planetary-computer rasterio rioxarray \
            shapely geopandas anthropic pandas pillow numpy requests
```

Required environment variables:
```
ANTHROPIC_API_KEY=...
PLANETARY_COMPUTER_API_KEY=...   # optional but recommended (free at planetarycomputer.microsoft.com)
```

---

## Attribution & Licensing

- NAIP imagery: public domain, USDA FPAC. Credit: "USDA NAIP Imagery"
- DataSF intersections: public domain, SF open data
- Classifications: original work, fogline.city
- Final GeoJSON dataset: publish under CC BY 4.0 with USDA attribution

---

## Known Limitations to Document in Output

1. Imagery is from 2022 — ~3.5 years old as of publication
2. 0.6m resolution is marginal for distinguishing `parallel` from `unmarked` — confidence scores reflect this
3. Leaf-on collection: tree canopy may obscure some corner crosswalk markings
4. Claude classification is probabilistic — manual review recommended for policy decisions
5. Does not capture crosswalk condition (faded, damaged) — only type
