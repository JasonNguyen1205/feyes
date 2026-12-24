"""Ollama vision model integration for Visual AOI system.

Uses a local Ollama instance to rate the visual similarity of two component
images.  Both images are encoded to base64 JPEG and sent in a single
/api/generate request (temperature=0 for determinism).

Configuration via environment variables:
    OLLAMA_URL   - Ollama base URL          (default: http://localhost:11434)
    OLLAMA_MODEL - Vision model to use      (default: llama3.2-vision:11b)
"""

import base64
import json
import os
import re

import cv2
import numpy as np
import urllib.request
import urllib.error

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2-vision:11b")

_PROMPT = (
    "You are a precision industrial quality-inspection system. "
    "Image 1 is the golden reference sample (known good). "
    "Image 2 is the captured sample to inspect.\n\n"
    "Rate the VISUAL SIMILARITY of these two components on a scale from 0.00 to 1.00:\n"
    "  1.00 = identical (same orientation, markings, colours, no defects)\n"
    "  0.93+ = very similar with only minor lighting differences\n"
    "  0.80-0.93 = similar but with small visible differences\n"
    "  below 0.80 = different component or clear defect\n\n"
    "Focus on: component shape, text/labels, connector positions, colour "
    "regions, orientation.\n\n"
    "Respond with ONLY a single decimal number between 0.00 and 1.00. "
    "No other text."
)

# ---------------------------------------------------------------------------
# Custom exception
# ---------------------------------------------------------------------------
class OllamaUnavailableError(RuntimeError):
    """Raised when the Ollama service cannot be reached."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _encode_bgr_image(img: np.ndarray) -> str:
    """Encode a BGR numpy array to a base64 JPEG string."""
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ValueError("Failed to encode image to JPEG")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _parse_score(text: str) -> float:
    """Extract the first float in [0, 1] from the model response."""
    text = text.strip()
    # Try direct parse first
    try:
        val = float(text)
        return max(0.0, min(1.0, val))
    except ValueError:
        pass
    # Fall back to regex
    m = re.search(r"\b(0?\.\d+|1\.0+|0|1)\b", text)
    if m:
        return max(0.0, min(1.0, float(m.group(0))))
    raise ValueError(f"Cannot parse similarity score from response: {text!r}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def is_ollama_available(ollama_url: str = OLLAMA_URL, timeout: int = 2) -> bool:
    """Return True if the Ollama service is reachable."""
    try:
        req = urllib.request.Request(f"{ollama_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except Exception:
        return False


def compare_images_ollama(
    img1: np.ndarray,
    img2: np.ndarray,
    model: str = None,
    ollama_url: str = None,
) -> float:
    """Compare two BGR images with an Ollama vision model.

    Parameters
    ----------
    img1 : np.ndarray (BGR)
        Golden reference image crop.
    img2 : np.ndarray (BGR)
        Captured image crop to inspect.
    model : str, optional
        Ollama model tag.  Defaults to OLLAMA_MODEL env var.
    ollama_url : str, optional
        Ollama base URL.  Defaults to OLLAMA_URL env var.

    Returns
    -------
    float
        Similarity score in [0.0, 1.0].

    Raises
    ------
    OllamaUnavailableError
        If the Ollama service cannot be reached.
    """
    url = (ollama_url or OLLAMA_URL).rstrip("/")
    mdl = model or OLLAMA_MODEL

    img1_b64 = _encode_bgr_image(img1)
    img2_b64 = _encode_bgr_image(img2)

    payload = json.dumps({
        "model": mdl,
        "prompt": _PROMPT,
        "images": [img1_b64, img2_b64],
        "stream": False,
        "options": {"temperature": 0},
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{url}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise OllamaUnavailableError(
            f"Ollama unreachable at {url}: {exc}"
        ) from exc
    except Exception as exc:
        raise OllamaUnavailableError(
            f"Ollama request failed: {exc}"
        ) from exc

    raw_response = body.get("response", "")
    return _parse_score(raw_response)
