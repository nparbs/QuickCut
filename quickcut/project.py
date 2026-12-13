"""Saving and opening QuickCut projects (.qcut files: JSON with the clips and export settings)."""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, fields
from pathlib import Path

from . import __version__
from .framing import clamp_zoom
from .models import Clip, Layer

PROJECT_EXT = ".qcut"
FORMAT_VERSION = 1
CLIP_FIELDS = ("start", "end", "speed", "rotate", "hflip", "vflip", "reverse", "volume", "muted",
               "pan_x", "pan_y")
LAYER_FIELDS = {f.name: f for f in fields(Layer)}


def _relative(path: str, project_dir: Path) -> str | None:
    try:
        return os.path.relpath(path, project_dir)
    except ValueError:  # different drive on Windows
        return None


def clip_to_dict(clip: Clip, project_dir: Path) -> dict:
    data = {"path": clip.info.path}
    rel = _relative(clip.info.path, project_dir)
    if rel:
        data["relative"] = rel
    data.update({k: getattr(clip, k) for k in CLIP_FIELDS})
    data["zoom"] = clip.zoom
    return data


def layer_to_dict(layer: Layer, project_dir: Path) -> dict:
    data = asdict(layer)
    if layer.image:
        rel = _relative(layer.image, project_dir)
        if rel:
            data["image_relative"] = rel
    return data


def _locate(path: str, relative: str | None, project_dir: Path) -> str | None:
    """The file a project entry points at. The path relative to the project wins, so a folder
    copied together with its media uses the copies even while the originals still exist."""
    beside = os.path.normpath(project_dir / relative) if relative else ""
    if beside and os.path.isfile(beside):
        if path and os.path.isfile(path) and os.path.samefile(path, beside):
            return path          # not moved: keep the path exactly as saved
        return beside
    return path if path and os.path.isfile(path) else None


def layer_from_dict(entry: dict, project_dir: Path) -> Layer:
    layer = Layer()
    for key, value in entry.items():
        if key in LAYER_FIELDS and value is not None:
            target = type(getattr(layer, key))
            if target is bool:
                if isinstance(value, bool):
                    setattr(layer, key, value)
                continue  # anything else ("false", 0, ...) keeps the default
            if isinstance(value, bool):
                continue
            try:
                converted = target(value)
            except (TypeError, ValueError):
                continue
            if isinstance(converted, float) and not math.isfinite(converted):
                continue
            setattr(layer, key, converted)
    layer.opacity = max(0.0, min(1.0, layer.opacity))
    layer.size = max(1.0, min(100.0, layer.size))
    layer.start = max(0.0, layer.start)
    layer.duration = max(0.0, layer.duration)
    if layer.image:
        layer.image = _locate(layer.image, entry.get("image_relative"), project_dir) or layer.image
    if layer.kind not in ("text", "image"):
        layer.kind = "text"
    return layer


def save_project(path: str, clips: list[Clip], export_state: dict, autosave_of: str | None = None,
                 layers: list[Layer] | None = None):
    project_dir = Path(path).resolve().parent
    export = dict(export_state)
    if export.get("music"):
        rel = _relative(str(export["music"]), project_dir)
        if rel:
            export["music_relative"] = rel
    data = {
        "app": "QuickCut",
        "app_version": __version__,
        "format": FORMAT_VERSION,
        "clips": [clip_to_dict(c, project_dir) for c in clips],
        "export": export,
        "layers": [layer_to_dict(layer, project_dir) for layer in layers or []],
    }
    if autosave_of:
        data["autosave_of"] = autosave_of
    os.makedirs(project_dir, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_project(path: str) -> tuple[list[dict], dict]:
    """(clip entries with a resolved 'path' or 'missing': True, export state). Use load_layers for layers."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("app") != "QuickCut":
        raise ValueError("This isn't a QuickCut project file.")
    if data.get("format", 0) > FORMAT_VERSION:
        raise ValueError("This project was saved by a newer version of QuickCut.")
    raw_clips = data.get("clips", [])
    if not isinstance(raw_clips, list):
        raise ValueError("Invalid project file.")
    project_dir = Path(path).resolve().parent
    clips = []
    for entry in raw_clips:
        if not isinstance(entry, dict):
            continue
        entry = dict(entry)
        found = _locate(entry.get("path", ""), entry.get("relative"), project_dir)
        entry["missing"] = found is None
        if found:
            entry["path"] = found
        clips.append(entry)
    raw_export = data.get("export", {})
    export = dict(raw_export) if isinstance(raw_export, dict) else {}
    if export.get("music"):
        found_music = _locate(str(export["music"]), export.get("music_relative"), project_dir)
        if found_music:
            export["music"] = found_music
    export.pop("music_relative", None)
    return clips, export


def load_layers(path: str) -> list[Layer] | None:
    """The project's layers, or None for a project saved before layers existed."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("This isn't a QuickCut project file.")
    if "layers" not in data:
        return None
    if not isinstance(data["layers"], list):
        raise ValueError("Invalid project file.")
    project_dir = Path(path).resolve().parent
    return [layer_from_dict(e, project_dir) for e in data["layers"] if isinstance(e, dict)]


def autosave_origin(path: str) -> str | None:
    """The project an autosave file belongs to, if it had one."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("autosave_of")
    except (OSError, ValueError):
        return None


def apply_clip_fields(clip: Clip, entry: dict):
    for key in CLIP_FIELDS:
        if key in entry and entry[key] is not None:
            target = type(getattr(clip, key))
            val = entry[key]
            if target is not bool and isinstance(val, bool):
                continue
            try:
                converted = target(val)
            except (TypeError, ValueError):
                continue
            if isinstance(converted, float) and not math.isfinite(converted):
                continue
            setattr(clip, key, converted)
    clip.speed = max(0.25, min(4.0, clip.speed))
    clip.rotate = (round(clip.rotate / 90) * 90) % 360
    clip.volume = max(0.0, min(4.0, clip.volume))
    zoom = entry.get("zoom")
    if isinstance(zoom, (int, float)) and not isinstance(zoom, bool) and math.isfinite(float(zoom)):
        clip.zoom = clamp_zoom(float(zoom))
    else:
        clip.zoom = None
    min_end = min(0.1, clip.info.duration)
    clip.end = max(min_end, min(clip.end, clip.info.duration))
    clip.start = max(0.0, min(clip.start, max(0.0, clip.end - 0.1)))
