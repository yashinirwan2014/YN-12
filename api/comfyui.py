from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from typing import Any


def _replace(value: Any, token: str, replacement: str):
    if isinstance(value, dict):
        return {key: _replace(item, token, replacement) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace(item, token, replacement) for item in value]
    if isinstance(value, str):
        return value.replace(token, replacement)
    return value


def _base_url(base_url: str | None = None) -> str:
    base = (base_url or os.getenv("COMFYUI_BASE_URL", "")).strip().rstrip("/")
    if not base:
        raise RuntimeError("ComfyUI is not configured. Set COMFYUI_BASE_URL on the YN-12 API server.")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise RuntimeError("COMFYUI_BASE_URL must be a valid HTTP(S) URL.")
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError("Remote ComfyUI connections must use HTTPS.")
    return base


def _upload_image(base: str, image_bytes: bytes) -> str:
    boundary = b"----YN12ReferenceUpload"
    body = (
        b"--" + boundary + b"\r\n"
        b'Content-Disposition: form-data; name="image"; filename="yn12-reference.png"\r\n'
        b"Content-Type: image/png\r\n\r\n" + image_bytes + b"\r\n--" + boundary + b"--\r\n"
    )
    request = urllib.request.Request(
        base + "/upload/image",
        data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary.decode("ascii")},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode())
    name = result.get("name")
    if not name:
        raise RuntimeError("ComfyUI did not accept the reference image.")
    return name


def run_workflow(kind: str, prompt: str, workflow: dict, reference_image: bytes | None = None, base_url: str | None = None) -> tuple[bytes, str, str]:
    if kind not in ("image", "video"):
        raise ValueError("Workflow kind must be image or video.")
    if not isinstance(workflow, dict) or len(json.dumps(workflow)) > 1_000_000:
        raise ValueError("Workflow must be a JSON object under 1 MB.")
    base = _base_url(base_url)
    workflow = _replace(workflow, "__PROMPT__", prompt[:4000])
    if reference_image:
        image_name = _upload_image(base, reference_image)
        workflow = _replace(workflow, "__IMAGE__", image_name)
    payload = json.dumps({"prompt": workflow, "client_id": "yn12-website"}).encode()
    request = urllib.request.Request(base + "/prompt", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        queued = json.loads(response.read().decode())
    prompt_id = queued.get("prompt_id")
    if not prompt_id:
        raise RuntimeError("ComfyUI did not return a prompt ID.")
    deadline = time.time() + 1800
    while time.time() < deadline:
        time.sleep(2)
        with urllib.request.urlopen(base + "/history/" + urllib.parse.quote(prompt_id), timeout=30) as response:
            history = json.loads(response.read().decode())
        record = history.get(prompt_id, {})
        outputs = []
        for node in record.get("outputs", {}).values():
            for category in ("videos", "gifs", "images"):
                for item in node.get(category, []):
                    outputs.append((item, category))
        if outputs:
            preferred = ("videos", "gifs", "images") if kind == "video" else ("images", "gifs", "videos")
            outputs.sort(key=lambda item: preferred.index(item[1]))
            item, category = outputs[0]
            query = urllib.parse.urlencode({
                "filename": item["filename"],
                "subfolder": item.get("subfolder", ""),
                "type": item.get("type", "output"),
            })
            with urllib.request.urlopen(base + "/view?" + query, timeout=180) as response:
                data = response.read()
            if not data:
                raise RuntimeError("ComfyUI returned an empty output.")
            return data, item["filename"], category
        if record.get("status", {}).get("status_str") == "error":
            raise RuntimeError("ComfyUI workflow failed. Check the ComfyUI server logs.")
    raise TimeoutError("ComfyUI did not finish within 30 minutes.")
