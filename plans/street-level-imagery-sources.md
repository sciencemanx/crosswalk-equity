# Street-Level Imagery Sources for Crosswalk Classification

Research conducted 2026-03-18.

---

## 1. Mapillary (Meta)

**API**: Mapillary API v4 — `https://graph.mapillary.com/`
- Search images by bounding box, radius from point, time range
- Python SDK available: `mapillary` package
- Authentication: Free access token required (register at mapillary.com/developer)

**Pricing**: Completely free. No paid tiers.
- Entity API: 60,000 requests/min/app
- Search API: 10,000 requests/min/app
- Tile API: 50,000 requests/day

**SF Coverage**: San Francisco is described as "one of the flagships of Mapillary coverage" due to systematic collection efforts. Excellent density.

**Pre-computed Crosswalk Detection**: YES — this is the big finding.
- Mapillary runs computer vision on all uploaded images and exposes detections via API
- **Map Features API** (points layer): Includes crosswalks as a detected object class, with geographic coordinates
- **Object Detections API**: Returns pixel-level bounding polygons within images for detected objects
- 42 point feature classes including crosswalks; 1,500 traffic sign classes
- A map feature requires detection in 3+ images to be generated (reduces false positives)
- Query: `GET /map_features?access_token=$TOKEN&fields=id,geometry,object_value&bbox=...`
- Filter by `object_value` to get crosswalk-specific features

**Licensing**: CC BY-SA 4.0 for contributed images. Map features/detections available freely via API. Compatible with classification/research use.

**Verdict**: STRONG CANDIDATE. The pre-computed crosswalk detections alone could provide a baseline dataset without any custom classification. Street-level images could supplement NAIP aerial imagery for higher-confidence classification. No restrictions on using for analysis/ML.

---

## 2. Google Street View Static API

**API**: Street View Static API — request static images by lat/lng, heading, pitch, FOV.
- `https://maps.googleapis.com/maps/api/streetview?location=LAT,LNG&size=600x400&key=KEY`
- Also available: Street View metadata endpoint (check if imagery exists at a location)

**Pricing** (post-March 2025 restructuring):
- ~$7.00 per 1,000 requests (Pro SKU tier)
- 5,000 free events/month for Pro SKUs
- For 6,500 intersections x 4 legs = 26,000 requests = ~$147 per run
- For 7 vintages: Google doesn't provide historical imagery via API (only latest)

**SF Coverage**: Excellent — near-complete street coverage, regularly updated.

**Pre-computed Detection**: None available via API.

**Licensing**: PROHIBITED FOR THIS USE CASE.
- Terms explicitly prohibit: "using Google Maps Content to improve machine learning and artificial intelligence models, including to train, test, validate or fine-tune the models"
- Prohibited: "creating data from Street View images, such as digitizing or tracing information from the imagery"
- Prohibited: "using applications to analyze and extract information from the Street View imagery"
- Cannot download/store images outside Google services
- Cannot construct derived datasets (e.g., "index of tree locations from Street View imagery")

**Verdict**: UNUSABLE. The terms of service explicitly prohibit exactly what this project would do — classifying features from Street View imagery to build a dataset. This applies regardless of whether the project is academic, nonprofit, or commercial.

---

## 3. KartaView (formerly OpenStreetCam)

**API**: REST API at `https://api.openstreetcam.org/api/doc.html`
- Search nearby photos by lat/lng + radius
- Search sequences by bounding box
- Upload API with access tokens
- Operated by Grab Holdings

**Pricing**: Free and open.

**SF Coverage**: Lower density than Mapillary. Primarily dashcam footage from vehicles. Coverage is uneven and community-dependent. A bulk transfer of ~30 million images from Mapillary occurred as a backup, but native contributions are sparser.

**Pre-computed Detection**: No crosswalk detection or object recognition features exposed via API.

**Licensing**: CC BY-SA 4.0. Free to use for analysis and derived works with attribution.

**Verdict**: POSSIBLE BUT WEAK. Lower coverage density in SF, no pre-computed detections, and dashcam perspective may not capture crosswalk markings well (they're on the road surface, often ahead of or behind the camera). Could serve as supplementary data.

---

## 4. Apple Look Around

**API**: Available only through MapKit framework.
- `MKLookAroundSnapshotter` can capture static images from Look Around scenes
- Requires Apple Developer account and MapKit integration
- Only works within Apple's SDK (iOS/macOS apps or MapKit JS for web)
- No standalone REST API for bulk image retrieval

**Pricing**: MapKit has generous free tiers (250,000 map views/day), but Look Around snapshots count against usage. Specific Look Around pricing unclear.

**SF Coverage**: Good — Apple has collected Look Around imagery for major US cities including SF.

**Pre-computed Detection**: None.

**Licensing**: PROHIBITED FOR THIS USE CASE.
- Terms prohibit: "bulk downloads or feeds of Map Data"
- Terms prohibit: "extract, scrape or reutilize any portions of the Map Data"
- Terms prohibit: "training of any model"
- Terms prohibit: creating "secondary or derived database" from Map Data
- "Map Data" explicitly includes imagery

**Verdict**: UNUSABLE. Same fundamental problem as Google — terms prohibit extracting data or building derived datasets from their imagery.

---

## 5. Panoramax (IGN / OSM France)

**API**: STAC-compliant API at `https://api.panoramax.xyz/`
- Standard STAC endpoints for searching by bbox, time, etc.
- Fully open-source backend (Python/Flask + PostGIS)
- Federated architecture — multiple instances worldwide

**Pricing**: Completely free. Open source.

**SF Coverage**: VERY LIMITED. Panoramax is primarily a European project (started by French IGN and OSM France). As of late 2025, instances exist for France, Taiwan, and Wales. US coverage is minimal to nonexistent. San Francisco coverage is likely negligible.

**Pre-computed Detection**: Not mentioned in documentation. The platform is younger and focused on image hosting/sharing rather than computer vision.

**Licensing**: Openly licensed, no restrictions on analysis or derived works.

**Verdict**: NOT VIABLE FOR SF currently. Excellent model and licensing but no meaningful San Francisco coverage. Worth monitoring for future US expansion.

---

## 6. Other Sources Considered

### Bing Streetside (Microsoft)
- Limited API access, similar ToS restrictions as Google
- Not a practical option

### Nearmap / EagleView
- Commercial aerial imagery providers (oblique + nadir)
- Very high resolution but expensive ($$$)
- Would require enterprise licensing

### Planet Labs
- Satellite imagery, not street-level
- 3-5m resolution insufficient for crosswalk classification

### OpenAerialMap
- Open repository of aerial imagery
- Sparse, event-driven coverage — not systematic for SF

---

## Summary & Recommendations

| Source | API | Free | SF Coverage | Crosswalk Detection | Legal for ML | Verdict |
|--------|-----|------|-------------|---------------------|--------------|---------|
| **Mapillary** | Yes (v4) | Yes | Excellent | YES (map features) | Yes (CC BY-SA) | **USE THIS** |
| Google Street View | Yes | $7/1K req | Excellent | No | **NO** | Prohibited by ToS |
| KartaView | Yes | Yes | Low-Medium | No | Yes (CC BY-SA) | Supplementary only |
| Apple Look Around | SDK only | Free tier | Good | No | **NO** | Prohibited by ToS |
| Panoramax | Yes (STAC) | Yes | None in SF | No | Yes | Not viable for SF |

### Recommended Approach

**Mapillary is the clear winner** for supplementing the NAIP aerial imagery pipeline:

1. **Use Mapillary's pre-computed crosswalk map features** as a baseline/validation layer. Query the map features API for all crosswalk detections in SF's bounding box. This gives you crosswalk presence/absence at no cost with no classification needed.

2. **Download Mapillary street-level images** at each intersection for higher-confidence classification. The street-level perspective shows crosswalk markings from a different angle than aerial, making it easier to distinguish ladder vs. parallel vs. unmarked.

3. **Combine aerial (NAIP) + street-level (Mapillary)** for a multi-view classification approach:
   - NAIP gives top-down view of the full intersection
   - Mapillary gives ground-level view of individual crosswalks
   - Claude vision can analyze both perspectives together

4. **Use Mapillary crosswalk detections as ground truth** for validating the NAIP-based classifier accuracy.

### Mapillary Integration Example

```python
import requests

TOKEN = "your_mapillary_token"
SF_BBOX = "-122.52,37.70,-122.35,37.84"

# Get all crosswalk map features in SF
url = f"https://graph.mapillary.com/map_features"
params = {
    "access_token": TOKEN,
    "fields": "id,geometry,object_value,first_seen_at,last_seen_at",
    "bbox": SF_BBOX,
    "object_values": "object--crosswalk",  # check exact value in docs
    "limit": 2000,
}
response = requests.get(url, params=params)
crosswalks = response.json()

# Get nearby images for an intersection
url = f"https://graph.mapillary.com/images"
params = {
    "access_token": TOKEN,
    "fields": "id,geometry,captured_at,thumb_2048_url",
    "bbox": f"{lon-0.001},{lat-0.001},{lon+0.001},{lat+0.001}",
    "limit": 10,
}
```
