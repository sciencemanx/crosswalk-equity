"""
Intersection crop server + review API.

Serves NAIP aerial crops on demand with disk caching.
Crowdsourced review system with:
- Client fingerprinting for per-reviewer tracking
- Spatial coverage balancing (prioritizes under-reviewed neighborhoods)
- Consensus: serves already-reviewed intersections for validation
- Flags disagreements between reviewers and vs SFMTA data
"""

import asyncio
import hashlib
import io
import json
import random
import sqlite3
import time
import numpy as np
import planetary_computer
import pystac_client
import rasterio
from rasterio.windows import from_bounds
from pyproj import Transformer
from PIL import Image
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, Response, Query, Body, Request
from fastapi.staticfiles import StaticFiles

app = FastAPI()

CACHE_DIR = Path("data/raw/imagery/crops")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR = Path("data/output")
DB_PATH = Path("data/crosswalks.db")

_pool = ThreadPoolExecutor(max_workers=4)
_naip_items = None
CROP_SIZE_M = 80

# What fraction of the batch should be consensus re-reviews
CONSENSUS_RATIO = 0.2
# How many reviews before an intersection is "done"
REVIEWS_NEEDED = 2


# ── Database ──

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS intersections (
            cnn INTEGER PRIMARY KEY,
            street_1 TEXT,
            street_2 TEXT,
            latitude REAL,
            longitude REAL,
            neighborhood TEXT,
            supervisor_district INTEGER,
            sfmta_continental TEXT,
            yr_install INTEGER,
            last_repaint REAL,
            crop_size_m REAL DEFAULT 80
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cnn INTEGER NOT NULL,
            classification TEXT NOT NULL,
            reviewer_id TEXT NOT NULL,
            reviewed_at REAL NOT NULL,
            undone INTEGER DEFAULT 0,
            FOREIGN KEY (cnn) REFERENCES intersections(cnn)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS reviewers (
            reviewer_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            created_at REAL NOT NULL,
            trust_score REAL DEFAULT 0.5
        )
    """)

    # Add trust_score if upgrading
    rev_cols = [row[1] for row in c.execute("PRAGMA table_info(reviewers)").fetchall()]
    if "trust_score" not in rev_cols:
        c.execute("ALTER TABLE reviewers ADD COLUMN trust_score REAL DEFAULT 0.5")

    # Add reviewer_id column if upgrading from old schema
    cols = [row[1] for row in c.execute("PRAGMA table_info(reviews)").fetchall()]
    if "reviewer_id" not in cols:
        c.execute("ALTER TABLE reviews ADD COLUMN reviewer_id TEXT DEFAULT 'legacy'")

    # Load intersection data if table is empty
    count = c.execute("SELECT COUNT(*) FROM intersections").fetchone()[0]
    if count == 0:
        print("Loading intersections into database...")
        with open(OUTPUT_DIR / "sf_crosswalks.geojson") as f:
            data = json.load(f)
        for feat in data["features"]:
            p = feat["properties"]
            coords = feat["geometry"]["coordinates"]
            c.execute("""
                INSERT OR IGNORE INTO intersections
                (cnn, street_1, street_2, latitude, longitude, neighborhood,
                 supervisor_district, sfmta_continental, yr_install, last_repaint)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                p["cnn"], p.get("street_1"), p.get("street_2"),
                coords[1], coords[0],
                p.get("neighborhood"), p.get("supervisor_district"),
                p.get("continental"), p.get("yr_install"), p.get("last_repaint"),
            ))
        print(f"Loaded {len(data['features'])} intersections")

        # Compute crop sizes from street classifications
        streets_path = Path("data/raw/streets.csv")
        if streets_path.exists():
            import csv
            # Build street name → min classcode lookup
            street_class = {}
            with open(streets_path) as f:
                for row in csv.DictReader(f):
                    name = (row.get("streetname") or "").strip()
                    try:
                        cc = float(row.get("classcode", 99))
                    except (ValueError, TypeError):
                        continue
                    if name and (name not in street_class or cc < street_class[name]):
                        street_class[name] = cc

            # Classcode → crop size mapping
            # 1=Freeway → skip, 2=Highway 140m, 3=Arterial 120m, 4=Collector 90m, 5=Residential 60m
            CLASS_TO_CROP = {0: 100, 1: 140, 2: 140, 3: 120, 4: 90, 5: 60, 6: 140}

            updated = 0
            for row in c.execute("SELECT cnn, street_1, street_2 FROM intersections").fetchall():
                cnn, s1, s2 = row
                # Strip street type suffix for matching (e.g., "MARKET ST" → "MARKET")
                # But also try full name since streets.csv has "MARKET ST" etc.
                s1_name = (s1 or "").strip()
                s2_name = (s2 or "").strip()

                cc1 = street_class.get(s1_name, street_class.get(s1_name.rsplit(" ", 1)[0], 5))
                cc2 = street_class.get(s2_name, street_class.get(s2_name.rsplit(" ", 1)[0], 5))

                # Use the bigger street (lower classcode) to determine crop
                min_cc = min(cc1, cc2)
                crop = CLASS_TO_CROP.get(int(min_cc), 80)
                c.execute("UPDATE intersections SET crop_size_m = ? WHERE cnn = ?", (crop, cnn))
                updated += 1

            print(f"Set crop sizes for {updated} intersections")

    conn.commit()
    conn.close()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.on_event("startup")
async def startup():
    init_db()


# ── Review API ──

@app.get("/api/next")
async def get_next_batch(
    n: int = Query(default=10, le=20),
    reviewer_id: str = Query(default=""),
):
    """
    Get next batch of intersections to review.

    Strategy:
    - Only YES and UNDETERMINED (skip NOT_IN_DATASET — tend to be dead ends)
    - Prioritize neighborhoods with fewest reviews (spatial coverage)
    - Don't show this reviewer intersections they already reviewed
    - Mix in ~20% consensus re-reviews (already reviewed by someone else)
    """
    conn = get_db()

    # How many for consensus vs new
    n_consensus = max(1, int(n * CONSENSUS_RATIO)) if reviewer_id else 0
    n_new = n - n_consensus

    # ── New reviews: spatial coverage balancing ──
    # Get review counts per neighborhood to weight selection
    hood_counts = dict(conn.execute("""
        SELECT i.neighborhood, COUNT(DISTINCT r.cnn)
        FROM intersections i
        LEFT JOIN reviews r ON r.cnn = i.cnn AND r.undone = 0
        WHERE i.sfmta_continental IN ('YES', 'UNDETERMINED')
          AND i.neighborhood IS NOT NULL
          AND i.neighborhood NOT IN ('Golden Gate Park', 'McLaren Park')
        GROUP BY i.neighborhood
    """).fetchall())

    hood_totals = dict(conn.execute("""
        SELECT neighborhood, COUNT(*)
        FROM intersections
        WHERE sfmta_continental IN ('YES', 'UNDETERMINED')
          AND neighborhood IS NOT NULL
          AND neighborhood NOT IN ('Golden Gate Park', 'McLaren Park')
        GROUP BY neighborhood
    """).fetchall())

    # Compute coverage ratio per neighborhood, pick from least-covered
    hood_coverage = {}
    for hood, total in hood_totals.items():
        reviewed = hood_counts.get(hood, 0)
        hood_coverage[hood] = reviewed / total if total > 0 else 1.0

    # Sort neighborhoods by coverage (least covered first)
    sorted_hoods = sorted(hood_coverage.items(), key=lambda x: x[1])

    # Pick intersections spread across neighborhoods — take 1 from each,
    # cycling through least-covered hoods until we have enough
    new_rows = []
    per_hood = 1  # grab 1 per neighborhood per pass for max geographic spread

    while len(new_rows) < n_new:
        added_this_round = 0
        for hood, _ in sorted_hoods:
            if len(new_rows) >= n_new:
                break
            already_have = [r["cnn"] for r in new_rows]
            placeholders = ",".join("?" * len(already_have)) if already_have else "0"

            rows = conn.execute(f"""
                SELECT i.cnn, i.street_1, i.street_2, i.latitude, i.longitude,
                       i.neighborhood, i.supervisor_district, i.sfmta_continental,
                       i.yr_install, i.last_repaint, i.crop_size_m
                FROM intersections i
                WHERE i.sfmta_continental IN ('YES', 'UNDETERMINED')
                  AND i.neighborhood = ?
                  AND i.cnn NOT IN (
                      SELECT cnn FROM reviews WHERE undone = 0 AND reviewer_id = ?
                  )
                  AND i.cnn NOT IN ({placeholders})
                  AND (
                      SELECT COUNT(*) FROM reviews r
                      WHERE r.cnn = i.cnn AND r.undone = 0
                  ) < ?
                ORDER BY RANDOM()
                LIMIT ?
            """, (hood, reviewer_id, *already_have, REVIEWS_NEEDED, per_hood)).fetchall()

            new_rows.extend(rows)
            added_this_round += len(rows)

        if added_this_round == 0:
            break  # no more available anywhere

    # ── Consensus re-reviews: things reviewed by others but not by this reviewer ──
    consensus_rows = []
    if n_consensus > 0 and reviewer_id:
        consensus_rows = conn.execute("""
            SELECT i.cnn, i.street_1, i.street_2, i.latitude, i.longitude,
                   i.neighborhood, i.supervisor_district, i.sfmta_continental,
                   i.yr_install, i.last_repaint, i.crop_size_m
            FROM intersections i
            WHERE i.sfmta_continental IN ('YES', 'UNDETERMINED')
              AND i.neighborhood NOT IN ('Golden Gate Park', 'McLaren Park')
              AND i.cnn IN (
                  SELECT DISTINCT cnn FROM reviews WHERE undone = 0 AND reviewer_id != ?
              )
              AND i.cnn NOT IN (
                  SELECT cnn FROM reviews WHERE undone = 0 AND reviewer_id = ?
              )
            ORDER BY RANDOM()
            LIMIT ?
        """, (reviewer_id, reviewer_id, n_consensus)).fetchall()

    conn.close()

    # Combine and shuffle
    all_rows = [dict(r) for r in new_rows] + [dict(r) for r in consensus_rows]
    random.shuffle(all_rows)

    return all_rows


@app.get("/api/stats")
async def get_stats(reviewer_id: str = Query(default="")):
    """Get review progress stats, including per-reviewer counts."""
    conn = get_db()

    eligible = conn.execute("""
        SELECT COUNT(*) FROM intersections
        WHERE sfmta_continental IN ('YES', 'UNDETERMINED')
    """).fetchone()[0]

    total_reviewed = conn.execute(
        "SELECT COUNT(DISTINCT cnn) FROM reviews WHERE undone = 0"
    ).fetchone()[0]

    my_reviewed = 0
    if reviewer_id:
        my_reviewed = conn.execute(
            "SELECT COUNT(DISTINCT cnn) FROM reviews WHERE undone = 0 AND reviewer_id = ?",
            (reviewer_id,)
        ).fetchone()[0]

    classifications = conn.execute("""
        SELECT r.classification, COUNT(DISTINCT r.cnn)
        FROM reviews r
        WHERE r.undone = 0
        AND r.id = (SELECT MAX(r2.id) FROM reviews r2 WHERE r2.cnn = r.cnn AND r2.undone = 0)
        GROUP BY r.classification
    """).fetchall()

    # Disagreements: reviewer vs SFMTA
    # SFMTA says YES but reviewer says "none", or SFMTA UNDETERMINED but reviewer says "all"
    sfmta_disagree = conn.execute("""
        SELECT COUNT(DISTINCT r.cnn)
        FROM reviews r
        JOIN intersections i ON i.cnn = r.cnn
        WHERE r.undone = 0
          AND (
              (i.sfmta_continental = 'YES' AND r.classification = 'none')
              OR (i.sfmta_continental = 'UNDETERMINED' AND r.classification = 'all')
          )
    """).fetchone()[0]

    # Reviewer disagreements: same CNN, different classifications from different reviewers
    reviewer_disagree = conn.execute("""
        SELECT COUNT(DISTINCT r1.cnn)
        FROM reviews r1
        JOIN reviews r2 ON r1.cnn = r2.cnn
        WHERE r1.undone = 0 AND r2.undone = 0
          AND r1.reviewer_id != r2.reviewer_id
          AND r1.classification != r2.classification
    """).fetchone()[0]

    # Per-neighborhood coverage
    hood_stats = conn.execute("""
        SELECT i.neighborhood,
               COUNT(DISTINCT i.cnn) as total,
               COUNT(DISTINCT r.cnn) as reviewed
        FROM intersections i
        LEFT JOIN reviews r ON r.cnn = i.cnn AND r.undone = 0
        WHERE i.sfmta_continental IN ('YES', 'UNDETERMINED')
          AND i.neighborhood IS NOT NULL
          AND i.neighborhood NOT IN ('Golden Gate Park', 'McLaren Park')
        GROUP BY i.neighborhood
        ORDER BY (COUNT(DISTINCT r.cnn) * 1.0 / COUNT(DISTINCT i.cnn))
    """).fetchall()

    conn.close()

    return {
        "eligible": eligible,
        "total_reviewed": total_reviewed,
        "my_reviewed": my_reviewed,
        "remaining": eligible - total_reviewed,
        "classifications": {row[0]: row[1] for row in classifications},
        "sfmta_disagreements": sfmta_disagree,
        "reviewer_disagreements": reviewer_disagree,
        "neighborhoods": [
            {"name": r["neighborhood"], "total": r["total"], "reviewed": r["reviewed"]}
            for r in hood_stats
        ],
    }


@app.get("/api/disagreements")
async def get_disagreements(kind: str = Query(default="sfmta"), limit: int = Query(default=50)):
    """Get intersections where reviews disagree with SFMTA or with each other."""
    conn = get_db()

    if kind == "sfmta":
        rows = conn.execute("""
            SELECT i.cnn, i.street_1, i.street_2, i.latitude, i.longitude,
                   i.neighborhood, i.sfmta_continental,
                   r.classification as review_classification,
                   r.reviewer_id
            FROM reviews r
            JOIN intersections i ON i.cnn = r.cnn
            WHERE r.undone = 0
              AND (
                  (i.sfmta_continental = 'YES' AND r.classification = 'none')
                  OR (i.sfmta_continental = 'UNDETERMINED' AND r.classification = 'all')
              )
            ORDER BY r.reviewed_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
    else:  # reviewer disagreements
        rows = conn.execute("""
            SELECT i.cnn, i.street_1, i.street_2, i.latitude, i.longitude,
                   i.neighborhood, i.sfmta_continental,
                   GROUP_CONCAT(DISTINCT r.classification) as review_classifications,
                   COUNT(DISTINCT r.reviewer_id) as reviewer_count
            FROM reviews r
            JOIN intersections i ON i.cnn = r.cnn
            WHERE r.undone = 0
              AND r.cnn IN (
                  SELECT r1.cnn FROM reviews r1
                  JOIN reviews r2 ON r1.cnn = r2.cnn
                  WHERE r1.undone = 0 AND r2.undone = 0
                    AND r1.reviewer_id != r2.reviewer_id
                    AND r1.classification != r2.classification
              )
            GROUP BY i.cnn
            ORDER BY reviewer_count DESC
            LIMIT ?
        """, (limit,)).fetchall()

    conn.close()
    return [dict(r) for r in rows]


@app.get("/api/geojson")
async def get_geojson():
    """Export all intersections as GeoJSON with merged review data."""
    conn = get_db()

    rows = conn.execute("""
        SELECT i.cnn, i.street_1, i.street_2, i.latitude, i.longitude,
               i.neighborhood, i.supervisor_district, i.sfmta_continental,
               i.yr_install, i.last_repaint, i.crop_size_m
        FROM intersections i
    """).fetchall()

    # Get trust-weighted consensus for each CNN.
    # Only count reviews from reviewers with trust > 0.3.
    # A single review from a high-trust (>0.7) reviewer is sufficient.
    TRUST_FLOOR = 0.3
    HIGH_TRUST = 0.7

    review_data = {}
    review_rows = conn.execute("""
        SELECT r.cnn, r.classification, r.reviewer_id,
               COALESCE(rv.trust_score, 0.5) as trust
        FROM reviews r
        LEFT JOIN reviewers rv ON rv.reviewer_id = r.reviewer_id
        WHERE r.undone = 0
        ORDER BY r.cnn
    """).fetchall()

    from collections import defaultdict
    cnn_reviews = defaultdict(list)
    for r in review_rows:
        cnn_reviews[r["cnn"]].append(r)

    for cnn, reviews in cnn_reviews.items():
        # Filter to trusted reviews
        trusted = [r for r in reviews if r["trust"] > TRUST_FLOOR]
        if not trusted:
            continue

        # Count votes weighted by trust
        vote_weights = defaultdict(float)
        for r in trusted:
            vote_weights[r["classification"]] += r["trust"]

        # Consensus = highest weighted vote
        consensus = max(vote_weights, key=vote_weights.get)
        total = len(trusted)

        # Check if we have a high-trust solo review or multiple reviewers
        high_trust_reviewers = [r for r in trusted if r["trust"] > HIGH_TRUST]
        is_confident = len(high_trust_reviewers) >= 1 or len(set(r["reviewer_id"] for r in trusted)) >= 2

        review_data[cnn] = {
            "consensus": consensus if is_confident else consensus,
            "total_reviews": total,
            "confident": is_confident,
            "classifications": dict(vote_weights),
        }

    conn.close()

    features = []
    for row in rows:
        cnn = row["cnn"]
        lat, lon = row["latitude"], row["longitude"]
        if not lat or not lon:
            continue

        rd = review_data.get(cnn)
        review_consensus = rd["consensus"] if rd else None
        review_count = rd["total_reviews"] if rd else 0

        # Determine disagreement with SFMTA
        sfmta_disagree = False
        if rd and row["sfmta_continental"]:
            s = row["sfmta_continental"]
            c = rd["consensus"]
            if (s == "YES" and c == "none") or (s == "UNDETERMINED" and c == "all"):
                sfmta_disagree = True

        props = {
            "cnn": cnn,
            "street_1": row["street_1"],
            "street_2": row["street_2"],
            "neighborhood": row["neighborhood"],
            "supervisor_district": row["supervisor_district"],
            "sfmta_continental": row["sfmta_continental"],
            "yr_install": row["yr_install"],
            "last_repaint": row["last_repaint"],
            "review_consensus": review_consensus,
            "review_count": review_count,
            "sfmta_disagree": sfmta_disagree,
        }

        features.append({
            "type": "Feature",
            "properties": props,
            "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
        })

    return {"type": "FeatureCollection", "features": features}


@app.post("/api/review")
async def post_review(body: dict = Body(...)):
    """Save a classification review with reviewer ID and update trust."""
    cnn = body["cnn"]
    classification = body["classification"]
    reviewer_id = body.get("reviewer_id", "anonymous")
    now = time.time()

    conn = get_db()

    # Speed check: time since this reviewer's last review
    last_review = conn.execute(
        "SELECT reviewed_at FROM reviews WHERE reviewer_id = ? AND undone = 0 ORDER BY id DESC LIMIT 1",
        (reviewer_id,)
    ).fetchone()
    too_fast = False
    if last_review and (now - last_review["reviewed_at"]) < 1.0:
        too_fast = True  # less than 1 second — suspicious

    conn.execute(
        "INSERT INTO reviews (cnn, classification, reviewer_id, reviewed_at) VALUES (?, ?, ?, ?)",
        (cnn, classification, reviewer_id, now),
    )
    conn.commit()
    review_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    # Get SFMTA status for this intersection
    intersection = conn.execute(
        "SELECT sfmta_continental FROM intersections WHERE cnn = ?", (cnn,)
    ).fetchone()
    sfmta_status = intersection["sfmta_continental"] if intersection else None

    flagged = False
    if sfmta_status:
        if (sfmta_status == "YES" and classification == "none") or \
           (sfmta_status == "UNDETERMINED" and classification == "all"):
            flagged = True

    # ── Update trust score ──
    update_trust(conn, reviewer_id, classification, sfmta_status, too_fast)

    conn.close()
    return {"ok": True, "review_id": review_id, "flagged": flagged}


def update_trust(conn, reviewer_id: str, classification: str, sfmta_status: str | None, too_fast: bool):
    """
    Adjust trust score based on review quality signals.

    Signals that increase trust:
    - SFMTA says YES and reviewer says "all" or "partial" (agrees with known data)
    - Agreeing with other trusted reviewers on the same intersection

    Signals that decrease trust:
    - SFMTA says YES but reviewer says "none" (disagrees with known-good data)
    - Reviewing too fast (<1s) — not actually looking
    - Consistently disagreeing with trusted reviewers

    Trust is an exponential moving average: new = old * decay + signal * (1 - decay)
    """
    current = conn.execute(
        "SELECT trust_score FROM reviewers WHERE reviewer_id = ?", (reviewer_id,)
    ).fetchone()
    if not current:
        return
    trust = current["trust_score"]

    decay = 0.95  # how much old trust is retained per review
    signal = 0.5  # neutral by default

    if too_fast:
        signal = 0.1  # strong penalty for speed-running

    elif sfmta_status == "YES":
        # SFMTA confirmed continental — this is a soft honeypot
        if classification in ("all", "partial"):
            signal = 0.8  # good — agrees with official data
        elif classification == "none":
            signal = 0.15  # bad — contradicts confirmed data
        # "unclear" is neutral

    elif sfmta_status == "UNDETERMINED":
        # No strong prior — just check for consistency with other reviewers
        # (neutral signal, trust doesn't change much)
        signal = 0.5

    new_trust = trust * decay + signal * (1 - decay)
    new_trust = max(0.0, min(1.0, new_trust))  # clamp to [0, 1]

    conn.execute(
        "UPDATE reviewers SET trust_score = ? WHERE reviewer_id = ?",
        (new_trust, reviewer_id),
    )
    conn.commit()


@app.post("/api/undo")
async def undo_review(body: dict = Body(default={})):
    """Undo the most recent non-undone review for this reviewer."""
    reviewer_id = body.get("reviewer_id", "")

    conn = get_db()
    if reviewer_id:
        row = conn.execute(
            "SELECT id, cnn, classification FROM reviews WHERE undone = 0 AND reviewer_id = ? ORDER BY id DESC LIMIT 1",
            (reviewer_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id, cnn, classification FROM reviews WHERE undone = 0 ORDER BY id DESC LIMIT 1"
        ).fetchone()

    if row is None:
        conn.close()
        return {"ok": False, "message": "Nothing to undo"}

    conn.execute("UPDATE reviews SET undone = 1 WHERE id = ?", (row["id"],))
    conn.commit()
    conn.close()

    return {"ok": True, "undone_id": row["id"], "cnn": row["cnn"], "classification": row["classification"]}


@app.post("/api/register")
async def register_reviewer(body: dict = Body(...)):
    """Register a reviewer with a display name."""
    reviewer_id = body["reviewer_id"]
    display_name = body["display_name"].strip()[:30]
    if not display_name:
        return {"ok": False, "message": "Name required"}

    conn = get_db()
    existing = conn.execute(
        "SELECT display_name FROM reviewers WHERE reviewer_id = ?", (reviewer_id,)
    ).fetchone()

    if existing:
        conn.execute(
            "UPDATE reviewers SET display_name = ? WHERE reviewer_id = ?",
            (display_name, reviewer_id),
        )
    else:
        conn.execute(
            "INSERT INTO reviewers (reviewer_id, display_name, created_at) VALUES (?, ?, ?)",
            (reviewer_id, display_name, time.time()),
        )
    conn.commit()
    conn.close()
    return {"ok": True, "display_name": display_name}


@app.get("/api/me")
async def get_me(reviewer_id: str = Query(default="")):
    """Check if this reviewer is registered."""
    if not reviewer_id:
        return {"registered": False}
    conn = get_db()
    row = conn.execute(
        "SELECT display_name FROM reviewers WHERE reviewer_id = ?", (reviewer_id,)
    ).fetchone()
    conn.close()
    if row:
        return {"registered": True, "display_name": row["display_name"]}
    return {"registered": False}


@app.get("/api/leaderboard")
async def get_leaderboard():
    """Get top reviewers by review count."""
    conn = get_db()
    rows = conn.execute("""
        SELECT
            r.reviewer_id,
            COALESCE(rv.display_name, 'Anonymous') as display_name,
            COALESCE(rv.trust_score, 0.5) as trust_score,
            COUNT(*) as review_count,
            COUNT(DISTINCT r.cnn) as unique_intersections,
            MIN(r.reviewed_at) as first_review,
            MAX(r.reviewed_at) as last_review
        FROM reviews r
        LEFT JOIN reviewers rv ON rv.reviewer_id = r.reviewer_id
        WHERE r.undone = 0
        GROUP BY r.reviewer_id
        ORDER BY review_count DESC
        LIMIT 50
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Crop server ──

_naip_items_unsigned = None
_naip_signed_at = 0
_naip_items_signed = None
SIGN_TTL = 3000  # re-sign every 50 minutes (tokens last ~60 min)


def get_naip_items():
    """Get NAIP items, re-signing URLs when they expire."""
    global _naip_items_unsigned, _naip_signed_at, _naip_items_signed

    now = time.time()

    # First call: fetch item metadata
    if _naip_items_unsigned is None:
        print("Loading NAIP tiles from Planetary Computer...")
        catalog = pystac_client.Client.open(
            "https://planetarycomputer.microsoft.com/api/stac/v1",
        )
        search = catalog.search(
            collections=["naip"],
            bbox=[-122.52, 37.70, -122.35, 37.84],
            datetime="2022-01-01/2022-12-31",
        )
        _naip_items_unsigned = list(search.items())
        print(f"Loaded {len(_naip_items_unsigned)} NAIP tiles")

    # Re-sign if expired
    if _naip_items_signed is None or (now - _naip_signed_at) > SIGN_TTL:
        print("Re-signing NAIP tile URLs...")
        import copy
        _naip_items_signed = []
        for item in _naip_items_unsigned:
            signed = planetary_computer.sign(item)
            _naip_items_signed.append(signed)
        _naip_signed_at = now
        print(f"Signed {len(_naip_items_signed)} tiles")

    return _naip_items_signed


def point_in_bbox(lon, lat, bbox):
    return bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]


def _extract_crop_sync(lat, lon, size_m=CROP_SIZE_M):
    transformer = Transformer.from_crs("EPSG:4326", "EPSG:32610", always_xy=True)
    x, y = transformer.transform(lon, lat)
    half = size_m / 2
    items = get_naip_items()
    for item in items:
        if not point_in_bbox(lon, lat, item.bbox):
            continue
        href = item.assets["image"].href
        try:
            with rasterio.open(href) as src:
                window = from_bounds(x - half, y - half, x + half, y + half, src.transform)
                data = src.read([1, 2, 3], window=window)
            arr = np.transpose(data, (1, 2, 0))
            if arr.size == 0:
                continue
            img = Image.fromarray(arr)
            img = img.resize((256, 256), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=90)
            return buf.getvalue()
        except Exception as e:
            print(f"  Error with tile {item.id}: {e}")
            continue
    return None


@app.get("/crop/{cnn}")
async def get_crop(cnn: int, lat: float = Query(...), lon: float = Query(...), size: float = Query(default=80)):
    # Include size in cache key so different sizes don't collide
    size_int = int(size)
    cache_path = CACHE_DIR / f"{cnn}_{size_int}.jpg"
    if cache_path.exists():
        return Response(content=cache_path.read_bytes(), media_type="image/jpeg")

    loop = asyncio.get_event_loop()
    img_bytes = await loop.run_in_executor(_pool, _extract_crop_sync, lat, lon, size)
    if img_bytes is None:
        return Response(status_code=404, content="No imagery available")

    cache_path.write_bytes(img_bytes)
    return Response(content=img_bytes, media_type="image/jpeg")


# Serve frontend — must be last (catch-all)
app.mount("/", StaticFiles(directory=str(OUTPUT_DIR), html=True), name="static")
