"""
Crosswalk classification using Claude vision API.

Sends NAIP aerial crop images to Claude and parses structured
crosswalk type classifications for each intersection leg.
"""

import base64
import json
from pathlib import Path

import anthropic
import yaml

_config_path = Path(__file__).parent.parent.parent / "config.yaml"
_config = yaml.safe_load(_config_path.read_text())

client = anthropic.Anthropic(api_key=_config["anthropic_api_key"])

SYSTEM_PROMPT = """You are classifying aerial imagery of San Francisco street intersections for urban planning research.
You are looking at a ~120m x 120m crop of NAIP aerial imagery at 0.6m/pixel resolution.
The image center is the intersection. North is up.
USDA NAIP imagery, public domain."""

USER_PROMPT = """Classify the crosswalk type for each leg of this intersection.

Legs: N (top of image), S (bottom), E (right), W (left)

Classes:
- ladder: high-visibility continental crosswalk (parallel bars between two edge lines)
- parallel: standard two white lines only
- diagonal: diagonal/scramble crosswalk markings
- unmarked: intersection leg exists but no painted crosswalk visible
- none: no street/crosswalk on this leg (e.g., building, park, dead end)
- unclear: cannot determine from imagery (shadows, vehicles, tree canopy, resolution)

Look at each leg independently — they may differ.

Respond ONLY with valid JSON, no preamble:
{"N": "...", "S": "...", "E": "...", "W": "...", "confidence": 0.0-1.0, "notes": "brief description of what you see"}"""


def classify_intersection(img_path: str | Path, cnn_id: int | str) -> dict:
    """Classify crosswalk types for an intersection image.

    Args:
        img_path: Path to the intersection crop JPEG.
        cnn_id: CNN ID for logging.

    Returns:
        Dict with keys N, S, E, W, confidence, notes.
    """
    img_path = Path(img_path)
    if not img_path.exists():
        return _error_result(f"Image not found: {img_path}")

    img_data = base64.standard_b64encode(img_path.read_bytes()).decode("utf-8")
    media_type = "image/jpeg"

    try:
        response = client.messages.create(
            model="claude-sonnet-4-5-20250929",
            max_tokens=256,
            system=SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": img_data,
                            },
                        },
                        {
                            "type": "text",
                            "text": USER_PROMPT,
                        },
                    ],
                }
            ],
        )

        text = response.content[0].text.strip()
        # Strip markdown code fences if present
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
            if text.endswith("```"):
                text = text[:-3].strip()

        result = json.loads(text)
        result["cnn"] = str(cnn_id)
        result["raw_response"] = text
        result["input_tokens"] = response.usage.input_tokens
        result["output_tokens"] = response.usage.output_tokens
        return result

    except json.JSONDecodeError as e:
        return _error_result(f"JSON parse error: {e}", raw=text)
    except anthropic.APIError as e:
        return _error_result(f"API error: {e}")


def _error_result(reason: str, raw: str = "") -> dict:
    return {
        "N": "error", "S": "error", "E": "error", "W": "error",
        "confidence": 0.0,
        "notes": reason,
        "raw_response": raw,
    }
