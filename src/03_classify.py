"""
Step 2.2: Run crosswalk classifier on sample intersections.

Classifies each intersection crop using Claude vision API
and saves results to data/processed/classifications/.
"""

import json
import time
import pandas as pd
from pathlib import Path

# Add src to path for utils import
import sys
sys.path.insert(0, str(Path(__file__).parent))

from utils.classify import classify_intersection

DATA_PROCESSED = Path("data/processed")
IMAGERY_DIR = Path("data/raw/imagery")
CLASSIFICATIONS_DIR = DATA_PROCESSED / "classifications"
CLASSIFICATIONS_DIR.mkdir(parents=True, exist_ok=True)


def main():
    sample = pd.read_csv(DATA_PROCESSED / "intersections_sample.csv")
    sample.columns = sample.columns.str.lower()

    total_input_tokens = 0
    total_output_tokens = 0
    results = []

    for i, row in sample.iterrows():
        cnn = int(row["cnn"])
        img_path = IMAGERY_DIR / f"{cnn}_2022.jpg"
        out_path = CLASSIFICATIONS_DIR / f"{cnn}.json"

        if out_path.exists():
            print(f"  [{i+1}/20] CNN {cnn}: already classified")
            with open(out_path) as f:
                result = json.load(f)
            results.append(result)
            total_input_tokens += result.get("input_tokens", 0)
            total_output_tokens += result.get("output_tokens", 0)
            continue

        name = f"{row.get('street_name_1', '?')} & {row.get('street_name_2', '?')}"
        print(f"  [{i+1}/20] CNN {cnn}: {name}...", end=" ", flush=True)

        result = classify_intersection(img_path, cnn)
        result["cnn"] = str(cnn)
        result["intersection"] = name

        with open(out_path, "w") as f:
            json.dump(result, f, indent=2)

        in_tok = result.get("input_tokens", 0)
        out_tok = result.get("output_tokens", 0)
        total_input_tokens += in_tok
        total_output_tokens += out_tok

        conf = result.get("confidence", 0)
        print(f"N={result['N']} S={result['S']} E={result['E']} W={result['W']} "
              f"(conf={conf}, {in_tok}+{out_tok} tokens)")

        results.append(result)
        time.sleep(0.5)  # gentle rate limiting

    # Summary
    print("\n--- Classification Summary ---")
    print(f"Total input tokens:  {total_input_tokens:,}")
    print(f"Total output tokens: {total_output_tokens:,}")

    # Estimated cost (Opus batch pricing)
    cost_in = total_input_tokens * 15 / 1_000_000
    cost_out = total_output_tokens * 75 / 1_000_000
    print(f"Estimated cost: ${cost_in + cost_out:.2f} "
          f"(input: ${cost_in:.2f}, output: ${cost_out:.2f})")

    # Class distribution
    from collections import Counter
    all_classes = []
    for r in results:
        for leg in ["N", "S", "E", "W"]:
            all_classes.append(r.get(leg, "error"))
    counts = Counter(all_classes)
    print(f"\nClass distribution (80 legs total):")
    for cls, count in counts.most_common():
        print(f"  {cls}: {count} ({count/len(all_classes)*100:.0f}%)")


if __name__ == "__main__":
    main()
