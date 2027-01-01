"""Focal Whole-Slide H&E, LMD Capture & GeoJSON Overlay Engine.

Incorporates pyramid tile & spatial-grid GeoJSON overlay concepts from Peek v2.2.1
(https://github.com/liuxiaZzz/peek, Apache-2.0 License) tailored for Focal's
per-patient LCM workflow, with NVIDIA RTX / nvimgcodec GPU JPEG acceleration
and zero-zarr direct TIFF pyramid tile decoding.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import db

try:
    from PIL import Image, ImageDraw

    Image.MAX_IMAGE_PIXELS = None
except Exception:  # pragma: no cover
    Image = ImageDraw = None  # type: ignore[assignment]

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore[assignment]

try:
    import orjson
except Exception:  # pragma: no cover
    orjson = None  # type: ignore[assignment]

try:
    import openslide
    from openslide.deepzoom import DeepZoomGenerator
except Exception:  # pragma: no cover
    openslide = None  # type: ignore[assignment]
    DeepZoomGenerator = None  # type: ignore[assignment]

try:
    import tifffile
except Exception:  # pragma: no cover
    tifffile = None  # type: ignore[assignment]

try:
    import cupy as cp
    from nvidia import nvimgcodec

    _GPU_DEVICE_NAME = cp.cuda.runtime.getDeviceProperties(0)["name"].decode("utf-8", "replace")
    _NV_ENCODER = nvimgcodec.Encoder()
    # Warm CUDA context once cleanly
    _ = _NV_ENCODER.encode(cp.zeros((16, 16, 3), dtype=cp.uint8), "jpeg")
except Exception:  # pragma: no cover
    cp = None  # type: ignore[assignment]
    nvimgcodec = None  # type: ignore[assignment]
    _GPU_DEVICE_NAME = ""
    _NV_ENCODER = None

TILE = 254
OVERLAP = 2
JPEG_QUALITY = 84

WSI_EXTS = {
    ".svs",
    ".ndpi",
    ".mrxs",
    ".scn",
    ".vms",
    ".vmu",
    ".bif",
    ".svslide",
    ".qptiff",
    ".tif",
    ".tiff",
    ".btf",
    ".tf2",
    ".tf8",
    ".dcm",
}
FLAT_IMG_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
ALL_SLIDE_EXTS = WSI_EXTS | FLAT_IMG_EXTS
GEOJSON_EXTS = (".geojson", ".geo.json")

FORBIDDEN_DIR_NAMES = {
    "restricted",
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".ssh",
    ".gnupg",
}

COMPARTMENT_COLORS: dict[str, str] = {
    "EPITHELIAL": "#3b82f6",
    "EPI": "#3b82f6",
    "STROMAL": "#10b981",
    "STROMA": "#10b981",
    "SEROMUCOGLAND": "#a855f7",
    "SMG": "#a855f7",
    "TUMOR": "#f43f5e",
    "TUM": "#f43f5e",
    "PAPILLOMA": "#1fb37a",
    "HYPERPLASTIC": "#f59e0b",
    "CRYPT": "#06b6d4",
    "ROI": "#eab308",
}

PALETTE_RGB: list[tuple[int, int, int]] = [
    (59, 130, 246),
    (16, 185, 129),
    (168, 85, 247),
    (245, 158, 11),
    (244, 63, 94),
    (6, 182, 212),
    (255, 159, 210),
    (134, 171, 255),
    (103, 232, 176),
    (255, 128, 96),
]

_GPU_ENCODE_LOCK = threading.Lock()
_TIFF_OPEN_LOCK = threading.RLock()


def get_engine_status() -> dict[str, Any]:
    return {
        "available": bool(Image is not None),
        "gpu_accelerated": bool(_NV_ENCODER is not None and cp is not None),
        "gpu_name": _GPU_DEVICE_NAME,
        "tifffile": bool(tifffile is not None),
        "openslide": bool(openslide is not None),
        "numpy": bool(np is not None),
        "orjson": bool(orjson is not None),
    }


def _loads_json(raw: bytes) -> Any:
    return orjson.loads(raw) if orjson is not None else json.loads(raw.decode("utf-8", "replace"))


def _rgb_tuple(val: Any) -> tuple[int, int, int] | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        if isinstance(val, (list, tuple)) and len(val) >= 3:
            return (
                max(0, min(255, int(float(val[0])))),
                max(0, min(255, int(float(val[1])))),
                max(0, min(255, int(float(val[2])))),
            )
        if isinstance(val, int):
            return ((val >> 16) & 255, (val >> 8) & 255, val & 255)
        if isinstance(val, str):
            s = val.strip().lstrip("#")
            if len(s) in (6, 8):
                return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except (TypeError, ValueError):
        pass
    return None


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{int(rgb[0]):02x}{int(rgb[1]):02x}{int(rgb[2]):02x}"


def _compartment_hex(name: str, idx: int = 0) -> str:
    up = (name or "").strip().upper()
    if up in COMPARTMENT_COLORS:
        return COMPARTMENT_COLORS[up]
    return _rgb_to_hex(PALETTE_RGB[idx % len(PALETTE_RGB)])


def encode_jpeg(img_or_arr: Any, quality: int = JPEG_QUALITY) -> bytes:
    """Encode an RGB uint8 numpy array or PIL Image to JPEG using RTX GPU nvJPEG when available."""
    if _NV_ENCODER is not None and cp is not None and np is not None:
        try:
            arr = np.asarray(img_or_arr)
            if arr.ndim == 3 and arr.shape[2] == 3 and arr.dtype == np.uint8 and min(arr.shape[0], arr.shape[1]) >= 16:
                contig = np.ascontiguousarray(arr)
                with _GPU_ENCODE_LOCK:
                    params = nvimgcodec.EncodeParams(quality=quality)
                    return bytes(_NV_ENCODER.encode(cp.asarray(contig), "jpeg", params=params))
        except Exception:
            pass
    if Image is None:
        raise RuntimeError("Pillow is required for image encoding")
    pil_img = img_or_arr if isinstance(img_or_arr, Image.Image) else Image.fromarray(np.asarray(img_or_arr))
    if pil_img.mode != "RGB":
        pil_img = pil_img.convert("RGB")
    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _empty_png_bytes() -> bytes:
    if Image is None:
        return b""
    buf = io.BytesIO()
    Image.new("RGBA", (1, 1), (0, 0, 0, 0)).save(buf, format="PNG")
    return buf.getvalue()


_EMPTY_PNG: bytes | None = None


def empty_png() -> bytes:
    global _EMPTY_PNG
    if _EMPTY_PNG is None:
        _EMPTY_PNG = _empty_png_bytes()
    return _EMPTY_PNG


# ---------------------------------------------------------------------------
# Path safety & Per-Project Folder Configuration (#4)
# ---------------------------------------------------------------------------


def _assert_safe_histo_path(p: Path, allow_missing_leaf: bool = False) -> Path:
    raw_parts = [pt.lower() for pt in p.parts]
    if any(pt in FORBIDDEN_DIR_NAMES for pt in raw_parts):
        raise PermissionError(f"Access to restricted directory is forbidden: {p.name}")
    resolved = p.resolve(strict=False)
    res_parts = [pt.lower() for pt in resolved.parts]
    if any(pt in FORBIDDEN_DIR_NAMES for pt in res_parts):
        raise PermissionError(f"Resolved path enters restricted directory: {p.name}")
    res_posix = resolved.as_posix()
    for bad_prefix in ("/etc/", "/proc/", "/sys/", "/root/", "/var/run/", "/run/"):
        if res_posix.startswith(bad_prefix) or res_posix == bad_prefix.rstrip("/"):
            raise PermissionError("System directory is not permitted for histology storage")
    home_cfg = (Path.home() / ".config").resolve(strict=False).as_posix()
    if res_posix.startswith(home_cfg):
        raise PermissionError("Config directory is not permitted for histology storage")
    if not allow_missing_leaf and not resolved.exists():
        raise FileNotFoundError(f"Path does not exist: {p}")
    return resolved


def _load_all_histo_configs() -> dict[str, dict[str, Any]]:
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM user_kv WHERE key = 'project_histo_configs'").fetchone()
    if not row or not row["value"]:
        return {}
    try:
        parsed = json.loads(row["value"])
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _default_project_dirs(project_slug: str) -> dict[str, Any]:
    projects_dir = db.get_paths()["projects_dir"]
    pdir = projects_dir / project_slug
    slide_dirs: list[str] = []
    overlay_dirs: list[str] = []
    annotation_dir = ""
    lmd_dirs: list[str] = []

    if pdir.is_dir():
        for rel in (
            "3_histo_analysis/OME-TIFF",
            "OME-TIFF",
            "3_histo_analysis/WSI",
            "WSI",
            "histo/OME-TIFF",
            "histo",
        ):
            cand = pdir / rel
            if cand.is_dir():
                try:
                    _assert_safe_histo_path(cand)
                    slide_dirs.append(str(cand))
                except Exception:
                    pass
        for rel in (
            "3_histo_analysis/consensus",
            "3_histo_analysis/overlays",
            "overlays",
        ):
            cand = pdir / rel
            if cand.is_dir():
                try:
                    _assert_safe_histo_path(cand)
                    overlay_dirs.append(str(cand))
                except Exception:
                    pass
        ann_cand = pdir / "annotations"
        try:
            _assert_safe_histo_path(ann_cand, allow_missing_leaf=True)
            annotation_dir = str(ann_cand)
        except Exception:
            annotation_dir = ""

    # Sibling Dissection Record directory (e.g. ../Dissection Record)
    lmd_cand = projects_dir.parent / "Dissection Record"
    if lmd_cand.is_dir():
        try:
            _assert_safe_histo_path(lmd_cand)
            lmd_dirs.append(str(lmd_cand))
        except Exception:
            pass

    return {
        "slide_dirs": slide_dirs,
        "overlay_dirs": overlay_dirs,
        "annotation_dir": annotation_dir,
        "lmd_dirs": lmd_dirs,
    }


def get_project_histo_config(project_slug: str) -> dict[str, Any]:
    ps = (project_slug or "").strip()
    if not ps:
        raise ValueError("project_slug is required")
    defaults = _default_project_dirs(ps)
    saved_all = _load_all_histo_configs()
    saved = saved_all.get(ps)

    def _clean_dir_list(raw_list: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in raw_list:
            s = str(item or "").strip()
            if not s or s in seen:
                continue
            try:
                p = Path(s).expanduser()
                _assert_safe_histo_path(p)
                if p.is_dir():
                    seen.add(s)
                    out.append(str(p))
            except Exception:
                continue
        return out

    if not isinstance(saved, dict):
        return {
            "project_slug": ps,
            "is_custom": False,
            "slide_dirs": defaults["slide_dirs"],
            "overlay_dirs": defaults["overlay_dirs"],
            "annotation_dir": defaults["annotation_dir"],
            "lmd_dirs": defaults["lmd_dirs"],
            "defaults": defaults,
        }

    ann_raw = str(saved.get("annotation_dir") if "annotation_dir" in saved else defaults["annotation_dir"]).strip()
    ann_clean = ""
    if ann_raw:
        try:
            ap = Path(ann_raw).expanduser()
            _assert_safe_histo_path(ap, allow_missing_leaf=True)
            ann_clean = str(ap)
        except Exception:
            ann_clean = defaults["annotation_dir"]

    return {
        "project_slug": ps,
        "is_custom": True,
        "slide_dirs": _clean_dir_list(saved.get("slide_dirs", defaults["slide_dirs"])),
        "overlay_dirs": _clean_dir_list(saved.get("overlay_dirs", defaults["overlay_dirs"])),
        "annotation_dir": ann_clean,
        "lmd_dirs": _clean_dir_list(saved.get("lmd_dirs", defaults["lmd_dirs"])),
        "defaults": defaults,
    }


def save_project_histo_config(project_slug: str, payload: dict[str, Any]) -> dict[str, Any]:
    ps = (project_slug or "").strip()
    if not ps:
        raise ValueError("project_slug is required")
    with db.connect() as conn:
        prow = conn.execute("SELECT slug FROM projects WHERE slug = ?", (ps,)).fetchone()
        if not prow:
            raise KeyError(f"Unknown project: {ps}")

    saved_all = _load_all_histo_configs()
    if payload.get("reset_defaults"):
        saved_all.pop(ps, None)
    else:
        def _validate_list(key: str) -> list[str]:
            raw = payload.get(key) or []
            if isinstance(raw, str):
                raw = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            out: list[str] = []
            for item in raw:
                s = str(item or "").strip()
                if not s:
                    continue
                p = Path(s).expanduser()
                _assert_safe_histo_path(p)
                if not p.is_dir():
                    raise ValueError(f"Directory not found: {s}")
                if str(p) not in out:
                    out.append(str(p))
            return out

        slide_dirs = _validate_list("slide_dirs")
        overlay_dirs = _validate_list("overlay_dirs")
        lmd_dirs = _validate_list("lmd_dirs")
        ann_raw = str(payload.get("annotation_dir") or "").strip()
        ann_str = ""
        if ann_raw:
            ap = Path(ann_raw).expanduser()
            _assert_safe_histo_path(ap, allow_missing_leaf=True)
            if not ap.parent.is_dir():
                raise ValueError(f"Parent directory for annotations does not exist: {ap.parent}")
            ann_str = str(ap)

        saved_all[ps] = {
            "slide_dirs": slide_dirs,
            "overlay_dirs": overlay_dirs,
            "annotation_dir": ann_str,
            "lmd_dirs": lmd_dirs,
        }

    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO user_kv (key, value, updated_at) VALUES ('project_histo_configs', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (json.dumps(saved_all), db.now_iso()),
        )
    invalidate_index_cache(ps)
    return get_project_histo_config(ps)


# ---------------------------------------------------------------------------
# Patient (block_id) <-> WSI Slides, LMD Captures & GeoJSON Indexer
# ---------------------------------------------------------------------------

_INDEX_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_INDEX_LOCK = threading.Lock()


def invalidate_index_cache(project_slug: str | None = None) -> None:
    with _INDEX_LOCK:
        if project_slug is None:
            _INDEX_CACHE.clear()
        else:
            for k in [k for k in _INDEX_CACHE if len(k) >= 4 and k[3] == project_slug]:
                _INDEX_CACHE.pop(k, None)


def _slide_stem(filename: str) -> str:
    low = filename.lower()
    for suf in (".ome.tiff", ".ome.tif", ".geo.json", ".geojson"):
        if low.endswith(suf):
            base = filename[: -len(suf)]
            break
    else:
        base = os.path.splitext(filename)[0]
    # Handle Zeiss export names like '0107-OME TIFF-Export-09'
    m_exp = re.match(r"^([A-Za-z0-9_]+?)[-_ ]+OME[ _-]*TIFF.*$", base, re.IGNORECASE)
    if m_exp:
        return m_exp.group(1)
    return base


def _block_tokens(block_id: str) -> list[str]:
    b = (block_id or "").strip()
    if not b:
        return []
    toks: list[str] = []

    def _add(t: str) -> None:
        tl = t.strip().lower()
        if tl and tl not in toks:
            toks.append(tl)

    _add(b)
    _add(b.replace("_", "").replace("-", ""))
    # Archival prefix blocks e.g. 9900001_07 -> 01_07 & 0107
    m = re.match(r"^\d{4,7}?(\d{2}_\d{2}[A-Za-z]?)$", b)
    if m:
        _add(m.group(1))
        _add(m.group(1).replace("_", ""))
    if "_" in b:
        parts = b.split("_")
        if len(parts) == 2 and len(parts[0]) >= 5 and parts[0].isdigit():
            tail = f"{parts[0][-2:]}_{parts[1]}"
            _add(tail)
            _add(tail.replace("_", ""))
    return toks


def _classify_lmd_capture(fname: str, parent_parts: tuple[str, ...]) -> tuple[str, str]:
    low = fname.lower()
    if "_pre_" in low or "precut" in low:
        stage = "Pre-cut"
    elif "_cut_" in low or "postcut" in low:
        stage = "Post-cut"
    elif "__wol_" in low or "cap" in low:
        stage = "Collector"
    else:
        stage = "LMD"
    m_num = re.search(r"_(\d{1,5})_ch\d+", low) or re.search(r"(\d{1,5})\.[A-Za-z]+$", low)
    num_tag = f" #{m_num.group(1)}" if m_num else ""
    date_tag = next((pt for pt in parent_parts if re.match(r"^\d{4}-\d{2}-\d{2}$", pt)), "")
    prefix = f"{date_tag} · " if date_tag else ""
    return stage, f"{prefix}{stage}{num_tag}"


def _make_slide_id(project_slug: str, kind: str, full_path: str) -> str:
    h = hashlib.sha1(f"{project_slug}|{kind}|{full_path}".encode("utf-8")).hexdigest()[:14]
    return f"s_{h}"


def _make_overlay_id(project_slug: str, full_path: str) -> str:
    h = hashlib.sha1(f"{project_slug}|ov|{full_path}".encode("utf-8")).hexdigest()[:14]
    return f"ov_{h}"


def _count_geojson_features_fast(path: Path) -> int:
    try:
        raw = path.read_bytes()
        if len(raw) > 5_000_000:
            return raw.count(b'"Feature"')
        doc = _loads_json(raw)
        if isinstance(doc, dict) and isinstance(doc.get("features"), list):
            return len(doc["features"])
    except Exception:
        pass
    return 0


def build_project_histo_index(project_slug: str, force: bool = False) -> dict[str, Any]:
    u = db.current_user()
    uname = u["username"] if u else "_anon"
    paths = db.get_paths()
    with db.connect() as conn:
        b_rows = conn.execute(
            """
            SELECT DISTINCT block_id FROM rnaseq_libraries WHERE project_slug = ?
            UNION
            SELECT DISTINCT block_id FROM rnaseq_block_status WHERE project_slug = ?
            UNION
            SELECT DISTINCT block_id FROM lcm_blocks WHERE project_slug = ?
            """,
            (project_slug, project_slug, project_slug),
        ).fetchall()
    block_ids = sorted([r["block_id"] for r in b_rows if r["block_id"]], key=db.natural_sort_key)
    cache_key = (str(paths["projects_dir"]), str(paths["data_dir"]), uname, project_slug, tuple(block_ids))
    now_t = time.monotonic()
    if not force:
        with _INDEX_LOCK:
            hit = _INDEX_CACHE.get(cache_key)
            if hit and (now_t - hit[0]) < 12.0:
                return hit[1]

    cfg = get_project_histo_config(project_slug)

    token_to_blocks: dict[str, list[str]] = {}
    for bid in block_ids:
        for tok in _block_tokens(bid):
            token_to_blocks.setdefault(tok, []).append(bid)

    ann_dir = Path(cfg["annotation_dir"]) if cfg["annotation_dir"] else None
    ann_resolved = ann_dir.resolve(strict=False) if ann_dir else None

    # 1. Scan reference GeoJSON files in overlay_dirs + slide_dirs
    overlay_files_by_stem: dict[str, list[dict[str, Any]]] = {}
    seen_ov_paths: set[str] = set()
    for odir_str in [*cfg["overlay_dirs"], *cfg["slide_dirs"]]:
        odir = Path(odir_str)
        if not odir.is_dir():
            continue
        try:
            _assert_safe_histo_path(odir)
        except Exception:
            continue
        for root_s, dnames, fnames in os.walk(odir):
            dnames[:] = [d for d in dnames if d.lower() not in FORBIDDEN_DIR_NAMES and not d.startswith(".")]
            rp = Path(root_s).resolve(strict=False)
            if ann_resolved and (rp == ann_resolved or ann_resolved in rp.parents):
                dnames[:] = []
                continue
            if len(Path(root_s).relative_to(odir).parts) > 2:
                dnames[:] = []
                continue
            for fn in sorted(fnames):
                low = fn.lower()
                if not low.endswith(GEOJSON_EXTS):
                    continue
                fp = Path(root_s) / fn
                fp_str = str(fp.resolve(strict=False))
                if fp_str in seen_ov_paths:
                    continue
                seen_ov_paths.add(fp_str)
                raw_stem = fn[:-8] if low.endswith(".geojson") else fn[:-9]
                raw_low = raw_stem.lower()
                ov_id = _make_overlay_id(project_slug, fp_str)
                ov_kb = max(1, fp.stat().st_size // 1024)
                overlay_files_by_stem.setdefault(raw_low, []).append(
                    {"id": ov_id, "name": fn, "label": raw_stem, "path": fp_str, "size_kb": ov_kb}
                )
                # Register every prefix split on '_' or '-' so compound stems (e.g. 01_07_consensus) match cleanly
                for m_sep in re.finditer(r"[_-]", raw_stem):
                    pfx = raw_stem[: m_sep.start()].lower()
                    sfx = raw_stem[m_sep.end() :].lstrip("_- ") or raw_stem
                    if pfx and pfx != raw_low:
                        overlay_files_by_stem.setdefault(pfx, []).append(
                            {"id": ov_id, "name": fn, "label": sfx, "path": fp_str, "size_kb": ov_kb}
                        )

    # 2. Scan Whole-Slide H&E images in slide_dirs
    slides_by_id: dict[str, dict[str, Any]] = {}
    patient_slides: dict[str, list[dict[str, Any]]] = {bid: [] for bid in block_ids}
    seen_slide_paths: set[str] = set()

    # Optional he_inventory.csv mapping inside project 3_histo_analysis
    inv_map: dict[str, list[str]] = {}
    proj_root = db.get_paths()["projects_dir"] / project_slug
    inv_csv = proj_root / "3_histo_analysis" / "he_inventory.csv"
    if inv_csv.is_file():
        try:
            _assert_safe_histo_path(inv_csv)
            with inv_csv.open("r", encoding="utf-8", errors="replace") as fh:
                for row in csv.DictReader(fh):
                    bid = (row.get("block_id") or "").strip()
                    if not bid:
                        continue
                    for col in ("ome_tiff", "czi"):
                        v = (row.get(col) or "").strip()
                        if v:
                            st = _slide_stem(os.path.basename(v)).lower()
                            if st:
                                inv_map.setdefault(st, []).append(bid)
        except Exception:
            pass

    for sdir_str in cfg["slide_dirs"]:
        sdir = Path(sdir_str)
        if not sdir.is_dir():
            continue
        try:
            _assert_safe_histo_path(sdir)
        except Exception:
            continue
        for root_s, dnames, fnames in os.walk(sdir):
            dnames[:] = [d for d in dnames if d.lower() not in FORBIDDEN_DIR_NAMES and not d.startswith(".")]
            if len(Path(root_s).relative_to(sdir).parts) > 3:
                dnames[:] = []
                continue
            for fn in sorted(fnames):
                ext = os.path.splitext(fn)[1].lower()
                if ext not in ALL_SLIDE_EXTS:
                    continue
                fp = Path(root_s) / fn
                fp_str = str(fp.resolve(strict=False))
                if fp_str in seen_slide_paths:
                    continue
                seen_slide_paths.add(fp_str)
                stem = _slide_stem(fn)
                stem_low = stem.lower()
                stem_compact = stem_low.replace("_", "").replace("-", "")

                matched_bids: list[str] = []
                for b in inv_map.get(stem_low, []):
                    if b in patient_slides and b not in matched_bids:
                        matched_bids.append(b)
                if not matched_bids:
                    for b in block_ids:
                        bl = b.lower()
                        bc = bl.replace("_", "").replace("-", "")
                        if bl == stem_low or bc == stem_compact:
                            matched_bids.append(b)
                if not matched_bids:
                    for cand_key in (stem_low, stem_compact):
                        cands = token_to_blocks.get(cand_key, [])
                        if len(cands) == 1 and cands[0] not in matched_bids:
                            matched_bids.append(cands[0])
                if not matched_bids:
                    # Prefix token match e.g. 0107_HE_scan.svs -> 0107
                    lead = re.split(r"[-_ .]", stem_low)[0]
                    cands = token_to_blocks.get(lead, [])
                    if len(cands) == 1:
                        matched_bids.append(cands[0])

                if not matched_bids:
                    continue

                sid = _make_slide_id(project_slug, "wsi", fp_str)
                ovs = list(
                    {
                        o["id"]: o
                        for o in [
                            *overlay_files_by_stem.get(stem_low, []),
                            *overlay_files_by_stem.get(stem_compact, []),
                        ]
                    }.values()
                )
                ann_count = 0
                if ann_dir:
                    ann_file = ann_dir / f"{stem}.geojson"
                    if ann_file.is_file():
                        ann_count = _count_geojson_features_fast(ann_file)

                rec = {
                    "slide_id": sid,
                    "kind": "wsi",
                    "stage": "H&E WSI",
                    "label": f"H&E · {fn}",
                    "short_label": stem,
                    "filename": fn,
                    "stem": stem,
                    "path": fp_str,
                    "size_mb": round(fp.stat().st_size / (1024 * 1024), 1),
                    "overlays": ovs,
                    "annotation_count": ann_count,
                    "block_ids": matched_bids,
                }
                slides_by_id[sid] = rec
                for b in matched_bids:
                    patient_slides[b].append(rec)

    # 3. Scan Post-Dissection LMD Capture Images (#3C)
    for ldir_str in cfg["lmd_dirs"]:
        ldir = Path(ldir_str)
        if not ldir.is_dir():
            continue
        try:
            _assert_safe_histo_path(ldir)
        except Exception:
            continue
        for root_s, dnames, fnames in os.walk(ldir):
            dnames[:] = [
                d
                for d in dnames
                if d.lower() not in FORBIDDEN_DIR_NAMES
                and d.lower() != "metadata"
                and not d.startswith(".")
            ]
            rel_parts = Path(root_s).relative_to(ldir).parts
            if len(rel_parts) > 4:
                dnames[:] = []
                continue
            if not rel_parts:
                continue
            folder_tok = rel_parts[-1].lower().replace("_", "").replace("-", "")
            matched_bids = list(
                dict.fromkeys(
                    [
                        *token_to_blocks.get(rel_parts[-1].lower(), []),
                        *token_to_blocks.get(folder_tok, []),
                    ]
                )
            )
            if not matched_bids:
                continue
            img_files = sorted(
                fn for fn in fnames if os.path.splitext(fn)[1].lower() in FLAT_IMG_EXTS
            )
            for fn in img_files:
                fp = Path(root_s) / fn
                fp_str = str(fp.resolve(strict=False))
                if fp_str in seen_slide_paths:
                    continue
                seen_slide_paths.add(fp_str)
                stage, nice_lbl = _classify_lmd_capture(fn, rel_parts)
                sid = _make_slide_id(project_slug, "lmd", fp_str)
                stem = _slide_stem(fn)
                lmd_stem = f"{rel_parts[-1]}_{stem}"
                lmd_ann_count = 0
                if ann_dir:
                    lmd_ann_file = ann_dir / f"{lmd_stem}__{sid[-6:]}.geojson"
                    if lmd_ann_file.is_file():
                        lmd_ann_count = _count_geojson_features_fast(lmd_ann_file)
                rec = {
                    "slide_id": sid,
                    "kind": "lmd",
                    "stage": stage,
                    "label": nice_lbl,
                    "short_label": nice_lbl,
                    "filename": fn,
                    "stem": lmd_stem,
                    "path": fp_str,
                    "size_mb": round(fp.stat().st_size / (1024 * 1024), 2),
                    "overlays": [],
                    "annotation_count": lmd_ann_count,
                    "block_ids": matched_bids,
                }
                slides_by_id[sid] = rec
                for b in matched_bids:
                    patient_slides[b].append(rec)

    # Sort each patient's slides: WSI first, then LMD captures chronologically (Pre-cut -> Post-cut -> Collector)
    stage_rank = {"H&E WSI": 0, "Pre-cut": 1, "Post-cut": 2, "Collector": 3, "LMD": 4}
    patient_summary: dict[str, dict[str, Any]] = {}
    patients_with_wsi = 0
    patients_with_lmd = 0

    for bid, slist in patient_slides.items():
        if not slist:
            continue
        slist.sort(key=lambda x: (0 if x["kind"] == "wsi" else 1, stage_rank.get(x["stage"], 9), x["label"]))
        wsi_list = [x for x in slist if x["kind"] == "wsi"]
        lmd_list = [x for x in slist if x["kind"] == "lmd"]
        if wsi_list:
            patients_with_wsi += 1
        if lmd_list:
            patients_with_lmd += 1
        primary = wsi_list[0] if wsi_list else slist[0]
        patient_summary[bid] = {
            "has_slides": True,
            "primary_slide_id": primary["slide_id"],
            "primary_kind": primary["kind"],
            "wsi_count": len(wsi_list),
            "lmd_count": len(lmd_list),
            "overlay_count": sum(len(x["overlays"]) for x in wsi_list),
            "annotation_count": sum(int(x["annotation_count"]) for x in slist),
        }

    overlays_by_id: dict[str, dict[str, Any]] = {}
    for s in slides_by_id.values():
        for o in s["overlays"]:
            overlays_by_id[o["id"]] = o

    out = {
        "project_slug": project_slug,
        "engine": get_engine_status(),
        "config": cfg,
        "total_patients": len(block_ids),
        "patients_with_wsi": patients_with_wsi,
        "patients_with_lmd": patients_with_lmd,
        "total_wsi_slides": sum(1 for x in slides_by_id.values() if x["kind"] == "wsi"),
        "total_lmd_captures": sum(1 for x in slides_by_id.values() if x["kind"] == "lmd"),
        "patient_summary": patient_summary,
        "_slides_by_id": slides_by_id,
        "_patient_slides": patient_slides,
        "_overlays_by_id": overlays_by_id,
    }
    with _INDEX_LOCK:
        _INDEX_CACHE[cache_key] = (now_t, out)
    return out


def get_public_project_histo_summary(project_slug: str) -> dict[str, Any]:
    idx = build_project_histo_index(project_slug)
    return {
        k: v
        for k, v in idx.items()
        if not k.startswith("_")
    }


def get_patient_slides_detail(project_slug: str, block_id: str) -> dict[str, Any]:
    idx = build_project_histo_index(project_slug)
    slist = idx["_patient_slides"].get(block_id, [])
    public_slides = []
    for s in slist:
        public_slides.append(
            {
                "slide_id": s["slide_id"],
                "kind": s["kind"],
                "stage": s["stage"],
                "label": s["label"],
                "short_label": s["short_label"],
                "filename": s["filename"],
                "stem": s["stem"],
                "size_mb": s["size_mb"],
                "annotation_count": s["annotation_count"],
                "overlays": [
                    {"id": o["id"], "name": o["name"], "label": o["label"], "size_kb": o["size_kb"]}
                    for o in s["overlays"]
                ],
            }
        )
    return {
        "project_slug": project_slug,
        "block_id": block_id,
        "engine": idx["engine"],
        "slides": public_slides,
    }


def _resolve_slide_record(project_slug: str, slide_id: str) -> dict[str, Any]:
    if project_slug == "__DISSECT__":
        didx = build_dissection_workspace_index()
        rec = didx["_wsi_slides_by_id"].get(slide_id)
        if not rec:
            didx = build_dissection_workspace_index(force=True)
            rec = didx["_wsi_slides_by_id"].get(slide_id)
        if not rec:
            raise KeyError(f"Dissection WSI slide not found: {slide_id}")
        _assert_safe_histo_path(Path(rec["path"]))
        return rec
    idx = build_project_histo_index(project_slug)
    rec = idx["_slides_by_id"].get(slide_id)
    if not rec:
        idx = build_project_histo_index(project_slug, force=True)
        rec = idx["_slides_by_id"].get(slide_id)
    if not rec:
        raise KeyError(f"Slide not found in project {project_slug}: {slide_id}")
    _assert_safe_histo_path(Path(rec["path"]))
    return rec


# ---------------------------------------------------------------------------
# Pyramid Image Sources (Direct TiffPyramidSource, SlideSource, PilSource)
# ---------------------------------------------------------------------------


class PilSource:
    """In-memory multi-level pyramid for standard images & LMD microscope captures."""

    def __init__(self, path: str):
        if Image is None:
            raise RuntimeError("Pillow is not installed")
        img = Image.open(path)
        if img.size[0] * img.size[1] > 400_000_000:
            raise RuntimeError(f"{img.size[0]}x{img.size[1]} flat image is too large without pyramid tiles")
        img.load()
        self.full = img.convert("RGB")
        self.width, self.height = self.full.size
        self.max_level = max(0, math.ceil(math.log2(max(self.width, self.height))))
        self.levels: dict[int, Any] = {self.max_level: self.full}
        self.lock = threading.Lock()
        self.offset = (0, 0)
        self.props: dict[str, Any] = {"format": img.format or "TIFF/Image", "levels": 1}

    def close(self) -> None:
        self.levels.clear()

    def level_size(self, level: int) -> tuple[int, int]:
        s = 2 ** (self.max_level - level)
        return max(1, math.ceil(self.width / s)), max(1, math.ceil(self.height / s))

    def _level_image(self, level: int) -> Any:
        with self.lock:
            if level in self.levels:
                return self.levels[level]
            src = min(lv for lv in self.levels if lv > level)
            im = self.levels[src]
            for lv in range(src - 1, level - 1, -1):
                im = im.resize(self.level_size(lv), Image.BILINEAR)
                if lv >= self.max_level - 4:
                    self.levels[lv] = im
            self.levels[level] = im
            return im

    def tile(self, level: int, col: int, row: int) -> Any:
        if level < 0 or level > self.max_level:
            return None
        w, h = self.level_size(level)
        x0 = col * TILE - (OVERLAP if col else 0)
        y0 = row * TILE - (OVERLAP if row else 0)
        x1 = min((col + 1) * TILE + OVERLAP, w)
        y1 = min((row + 1) * TILE + OVERLAP, h)
        if x0 >= w or y0 >= h:
            return None
        return self._level_image(level).crop((x0, y0, x1, y1))

    def thumbnail(self, size: int) -> Any:
        t = self.full.copy()
        t.thumbnail((size, size))
        return t


class SlideSource:
    """Whole-slide image via OpenSlide (.svs, .ndpi, .mrxs, .scn, .bif)."""

    def __init__(self, path: str):
        if openslide is None:
            raise RuntimeError("openslide-python is not installed")
        self.slide = openslide.OpenSlide(path)
        w, h = self.slide.dimensions
        if self.slide.level_count == 1 and max(w, h) > 20000:
            self.slide.close()
            raise RuntimeError("Single-level WSI in OpenSlide; requires SubIFD OME-TIFF reader")
        self.dz = DeepZoomGenerator(self.slide, tile_size=TILE, overlap=OVERLAP, limit_bounds=True)
        self.width, self.height = self.dz.level_dimensions[-1]
        self.max_level = self.dz.level_count - 1
        p = self.slide.properties
        self.props: dict[str, Any] = {
            "format": p.get(openslide.PROPERTY_NAME_VENDOR, "WSI"),
            "levels": self.slide.level_count,
        }
        for key, prop_name in (
            ("objective", openslide.PROPERTY_NAME_OBJECTIVE_POWER),
            ("mpp_x", openslide.PROPERTY_NAME_MPP_X),
            ("mpp_y", openslide.PROPERTY_NAME_MPP_Y),
        ):
            if p.get(prop_name):
                self.props[key] = p.get(prop_name)
        try:
            self.offset = (int(p.get("openslide.bounds-x") or 0), int(p.get("openslide.bounds-y") or 0))
        except ValueError:
            self.offset = (0, 0)

    def close(self) -> None:
        try:
            self.slide.close()
        except Exception:
            pass

    def level_size(self, level: int) -> tuple[int, int]:
        return self.dz.level_dimensions[level]

    def tile(self, level: int, col: int, row: int) -> Any:
        if level < 0 or level > self.max_level:
            return None
        cols, rows = self.dz.level_tiles[level]
        if col < 0 or row < 0 or col >= cols or row >= rows:
            return None
        return self.dz.get_tile(level, (col, row)).convert("RGB")

    def thumbnail(self, size: int) -> Any:
        return self.slide.get_thumbnail((size, size)).convert("RGB")


class TiffPyramidSource:
    """Zero-zarr direct tiled/SubIFD pyramidal TIFF & OME-TIFF reader with raw chunk LRU cache."""

    def __init__(self, path: str):
        if tifffile is None or np is None or Image is None:
            raise RuntimeError("tifffile, numpy, and Pillow are required for pyramidal OME-TIFF")
        with _TIFF_OPEN_LOCK:
            self.tif = tifffile.TiffFile(path)
            series = self.tif.series[0]
            ome = self.tif.ome_metadata if self.tif.is_ome else None
            if len(series.levels) == 1 and len(self.tif.pages) > 1:
                alt = tifffile.TiffFile(path, is_ome=False)
                if len(alt.series[0].levels) > 1:
                    self.tif.close()
                    self.tif, series = alt, alt.series[0]
                else:
                    alt.close()
            self.pages = [lv.keyframe for lv in series.levels]
            p0 = self.pages[0]
            if len(self.pages) == 1 and not p0.is_tiled and max(p0.imagewidth, p0.imagelength) > 20000:
                self.tif.close()
                raise RuntimeError("Untiled single-level giant TIFF")
            self.width = int(p0.imagewidth)
            self.height = int(p0.imagelength)
            self.downs = [self.width / max(1, pg.imagewidth) for pg in self.pages]
            self.max_level = max(0, math.ceil(math.log2(max(self.width, self.height))))
            self.offset = (0, 0)
            self.lock = threading.Lock()
            self.chunk_cache: OrderedDict[tuple[int, int], Any] = OrderedDict()
            self.flat_cache: dict[int, Any] = {}
            self.props: dict[str, Any] = {
                "format": "OME-TIFF" if ome else "Pyramidal TIFF",
                "levels": len(self.pages),
            }
            if ome:
                microns = {"pm": 1e-6, "nm": 1e-3, "µm": 1.0, "μm": 1.0, "um": 1.0, "mm": 1e3, "cm": 1e4, "m": 1e6}
                for ax in ("X", "Y"):
                    m = re.search(rf'PhysicalSize{ax}="([^"]+)"', ome)
                    u = re.search(rf'PhysicalSize{ax}Unit="([^"]+)"', ome)
                    if m:
                        try:
                            val = float(m.group(1)) * microns.get(u.group(1) if u else "µm", 1.0)
                            if math.isfinite(val) and val > 0:
                                self.props[f"mpp_{ax.lower()}"] = round(val, 6)
                        except ValueError:
                            pass
                mag = re.search(r'NominalMagnification="([^"]+)"', ome)
                if mag:
                    self.props["objective"] = mag.group(1)

    def close(self) -> None:
        with self.lock:
            self.chunk_cache.clear()
            self.flat_cache.clear()
            try:
                self.tif.close()
            except Exception:
                pass

    def level_size(self, level: int) -> tuple[int, int]:
        s = 2 ** (self.max_level - level)
        return max(1, math.ceil(self.width / s)), max(1, math.ceil(self.height / s))

    @staticmethod
    def _to_rgb_uint8(arr: Any) -> Any:
        a = np.asarray(arr)
        while a.ndim > 3:
            a = a[0]
        if a.ndim == 3 and a.shape[0] in (1, 3, 4) and a.shape[2] not in (1, 3, 4):
            a = np.transpose(a, (1, 2, 0))
        if a.dtype != np.uint8:
            hi = float(a.max()) or 1.0
            a = (a.astype(np.float32) * (255.0 / hi)).astype(np.uint8)
        if a.ndim == 2:
            return np.stack([a, a, a], axis=-1)
        if a.shape[2] == 1:
            return np.repeat(a, 3, axis=2)
        return np.ascontiguousarray(a[:, :, :3])

    def _decode_chunk(self, k: int, tile_idx: int) -> Any:
        key = (k, tile_idx)
        with self.lock:
            if key in self.chunk_cache:
                self.chunk_cache.move_to_end(key)
                return self.chunk_cache[key]
            pg = self.pages[k]
            offsets = pg.dataoffsets
            counts = pg.databytecounts
            if tile_idx >= len(offsets) or counts[tile_idx] == 0:
                return None
            fh = self.tif.filehandle
            fh.seek(offsets[tile_idx])
            raw = fh.read(counts[tile_idx])
        jpegtables = getattr(pg, "jpegtables", None)
        decoded, _, _ = pg.decode(raw, tile_idx, jpegtables=jpegtables) if jpegtables is not None else pg.decode(raw, tile_idx)
        rgb = self._to_rgb_uint8(decoded)
        with self.lock:
            self.chunk_cache[key] = rgb
            while len(self.chunk_cache) > 48:
                self.chunk_cache.popitem(last=False)
        return rgb

    def _read_region(self, k: int, x0: int, y0: int, x1: int, y1: int) -> Any:
        pg = self.pages[k]
        W, H = int(pg.imagewidth), int(pg.imagelength)
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(W, x1), min(H, y1)
        if x1 <= x0 or y1 <= y0:
            return None
        if not pg.is_tiled or pg.planarconfig == 2:
            with self.lock:
                if k not in self.flat_cache:
                    self.flat_cache[k] = self._to_rgb_uint8(pg.asarray())
                full = self.flat_cache[k]
            return full[y0:y1, x0:x1]

        tw, th = int(pg.tilewidth), int(pg.tilelength)
        nx = (W + tw - 1) // tw
        c0, c1 = x0 // tw, (x1 - 1) // tw
        r0, r1 = y0 // th, (y1 - 1) // th
        out = np.full((y1 - y0, x1 - x0, 3), 255, dtype=np.uint8)
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                chunk = self._decode_chunk(k, r * nx + c)
                if chunk is None:
                    continue
                tx0, ty0 = c * tw, r * th
                ix0, iy0 = max(x0, tx0), max(y0, ty0)
                ix1, iy1 = min(x1, tx0 + chunk.shape[1]), min(y1, ty0 + chunk.shape[0])
                if ix1 > ix0 and iy1 > iy0:
                    out[iy0 - y0 : iy1 - y0, ix0 - x0 : ix1 - x0] = chunk[iy0 - ty0 : iy1 - ty0, ix0 - tx0 : ix1 - tx0]
        return out

    def tile(self, level: int, col: int, row: int) -> Any:
        if level < 0 or level > self.max_level:
            return None
        w, h = self.level_size(level)
        x0 = col * TILE - (OVERLAP if col else 0)
        y0 = row * TILE - (OVERLAP if row else 0)
        x1 = min((col + 1) * TILE + OVERLAP, w)
        y1 = min((row + 1) * TILE + OVERLAP, h)
        if x0 >= w or y0 >= h:
            return None
        ds = 2 ** (self.max_level - level)
        cands = [i for i, d in enumerate(self.downs) if d <= ds * 1.0001]
        k = max(cands) if cands else 0
        d = self.downs[k]
        pg = self.pages[k]
        fx0, fy0 = int(x0 * ds / d), int(y0 * ds / d)
        fx1 = min(int(pg.imagewidth), math.ceil(x1 * ds / d))
        fy1 = min(int(pg.imagelength), math.ceil(y1 * ds / d))
        arr = self._read_region(k, fx0, fy0, fx1, fy1)
        if arr is None:
            return None
        target_w, target_h = x1 - x0, y1 - y0
        if arr.shape[1] == target_w and arr.shape[0] == target_h:
            return arr
        return np.asarray(Image.fromarray(arr).resize((target_w, target_h), Image.BILINEAR))

    def thumbnail(self, size: int) -> Any:
        k = len(self.pages) - 1
        while k > 0 and max(self.pages[k].imagewidth, self.pages[k].imagelength) < size:
            k -= 1
        arr = self._read_region(k, 0, 0, int(self.pages[k].imagewidth), int(self.pages[k].imagelength))
        im = Image.fromarray(arr)
        im.thumbnail((size, size))
        return im


class _SourcePool:
    def __init__(self, keep: int = 10):
        self.keep = keep
        self.cache: OrderedDict[str, Any] = OrderedDict()
        self.opening: dict[str, threading.Lock] = {}
        self.lock = threading.Lock()

    def get(self, path: str) -> Any:
        with self.lock:
            if path in self.cache:
                self.cache.move_to_end(path)
                return self.cache[path]
            op_lock = self.opening.setdefault(path, threading.Lock())
        with op_lock:
            with self.lock:
                if path in self.cache:
                    return self.cache[path]
            src = _open_best_source(path)
            with self.lock:
                self.opening.pop(path, None)
                self.cache[path] = src
                while len(self.cache) > self.keep:
                    _, evicted = self.cache.popitem(last=False)
                    try:
                        evicted.close()
                    except Exception:
                        pass
            return src


def _open_best_source(path: str) -> Any:
    ext = os.path.splitext(path)[1].lower()
    errs: list[str] = []
    if tifffile is not None and ext in {".tif", ".tiff", ".btf", ".tf2", ".tf8", ".qptiff", ".svs"}:
        try:
            with _TIFF_OPEN_LOCK, tifffile.TiffFile(path) as tf:
                s0 = tf.series[0]
                is_pyr = len(s0.levels) > 1 or tf.is_ome or tf.pages[0].is_tiled
            if is_pyr:
                return TiffPyramidSource(path)
        except Exception as exc:
            errs.append(f"tifffile: {exc}")
    if openslide is not None and ext in WSI_EXTS:
        try:
            return SlideSource(path)
        except Exception as exc:
            errs.append(f"openslide: {exc}")
    if Image is not None:
        try:
            return PilSource(path)
        except Exception as exc:
            errs.append(f"pil: {exc}")
    raise RuntimeError(f"Unable to open slide image ({'; '.join(errs) or 'no image backend installed'})")


_SOURCES = _SourcePool(keep=10)
_THUMB_CACHE: OrderedDict[tuple[str, int], bytes] = OrderedDict()
_THUMB_LOCK = threading.Lock()


def get_slide_info(project_slug: str, slide_id: str) -> dict[str, Any]:
    rec = _resolve_slide_record(project_slug, slide_id)
    src = _SOURCES.get(rec["path"])
    eng = get_engine_status()
    mpp_x = float(src.props["mpp_x"]) if src.props.get("mpp_x") else None
    mpp_y = float(src.props["mpp_y"]) if src.props.get("mpp_y") else mpp_x
    return {
        "slide_id": rec["slide_id"],
        "kind": rec["kind"],
        "stage": rec["stage"],
        "label": rec["label"],
        "short_label": rec["short_label"],
        "filename": rec["filename"],
        "stem": rec["stem"],
        "width": src.width,
        "height": src.height,
        "tile_size": TILE,
        "overlap": OVERLAP,
        "max_level": src.max_level,
        "mpp_x": mpp_x,
        "mpp_y": mpp_y,
        "objective": src.props.get("objective"),
        "format": src.props.get("format", ""),
        "pyramid_levels": src.props.get("levels", 1),
        "engine_label": f"GPU ({eng['gpu_name']} · nvJPEG)" if eng["gpu_accelerated"] else "CPU (Multi-thread)",
        "overlays": [
            {"id": o["id"], "name": o["name"], "label": o["label"], "size_kb": o["size_kb"]}
            for o in rec["overlays"]
        ],
        "compartments": get_project_annotation_compartments(project_slug),
    }


def get_slide_thumbnail_bytes(project_slug: str, slide_id: str, size: int = 320) -> bytes:
    rec = _resolve_slide_record(project_slug, slide_id)
    sz = max(64, min(1024, int(size or 320)))
    ck = (rec["path"], sz)
    with _THUMB_LOCK:
        if ck in _THUMB_CACHE:
            _THUMB_CACHE.move_to_end(ck)
            return _THUMB_CACHE[ck]
    src = _SOURCES.get(rec["path"])
    jpg = encode_jpeg(src.thumbnail(sz), quality=82)
    with _THUMB_LOCK:
        _THUMB_CACHE[ck] = jpg
        while len(_THUMB_CACHE) > 256:
            _THUMB_CACHE.popitem(last=False)
    return jpg


def get_slide_tile_bytes(project_slug: str, slide_id: str, level: int, col: int, row: int) -> bytes | None:
    rec = _resolve_slide_record(project_slug, slide_id)
    src = _SOURCES.get(rec["path"])
    tile = src.tile(int(level), int(col), int(row))
    if tile is None:
        return None
    return encode_jpeg(tile, quality=JPEG_QUALITY)


# ---------------------------------------------------------------------------
# Reference GeoJSON Spatial-Grid Overlay Engine (Adapted from Peek Apache-2.0)
# ---------------------------------------------------------------------------

_AREA, _LINE, _POINT = 1, 2, 3
_HOLE, _NUC = 1, 2
_GRID = 1024.0
_GEOM_TYPES = {"Polygon", "MultiPolygon", "LineString", "MultiLineString", "Point", "MultiPoint", "GeometryCollection"}
_DET_TYPES = {"detection", "cell", "tile"}


def _iter_geojson_features(doc: Any):
    if isinstance(doc, list):
        items = doc
    elif isinstance(doc, dict):
        t = doc.get("type")
        if t == "Feature" or (t is None and isinstance(doc.get("geometry"), dict)):
            items = [doc]
        elif t in _GEOM_TYPES:
            items = [{"geometry": doc}]
        elif isinstance(doc.get("features"), list):
            items = doc["features"]
        else:
            return
    else:
        return
    for f in items:
        if not isinstance(f, dict):
            continue
        t = f.get("type")
        if t == "FeatureCollection" or isinstance(f.get("features"), list):
            yield from _iter_geojson_features(f)
        elif t in _GEOM_TYPES:
            yield {"geometry": f}
        elif isinstance(f.get("geometry"), dict):
            yield f


def _iter_geom_units(g: Any):
    if not isinstance(g, dict):
        return
    t, c = g.get("type"), g.get("coordinates")
    if t == "Polygon":
        yield _AREA, [(r, _HOLE if i else 0) for i, r in enumerate(c or [])]
    elif t == "MultiPolygon":
        for poly in c or []:
            yield _AREA, [(r, _HOLE if i else 0) for i, r in enumerate(poly or [])]
    elif t == "LineString":
        yield _LINE, [(c, 0)]
    elif t == "MultiLineString":
        for line in c or []:
            yield _LINE, [(line, 0)]
    elif t == "Point":
        yield _POINT, [([c], 0)]
    elif t == "MultiPoint":
        for pt in c or []:
            yield _POINT, [([pt], 0)]
    elif t == "GeometryCollection":
        for gg in g.get("geometries") or []:
            yield from _iter_geom_units(gg)


def _describe_feature(p: dict[str, Any]) -> tuple[str, tuple[int, int, int] | None, str]:
    c = p.get("classification")
    name, color = "", None
    if isinstance(c, dict):
        nm = c.get("name")
        if not nm and isinstance(c.get("names"), list):
            nm = ": ".join(str(x) for x in c["names"])
        name = str(nm or "")
        color = _rgb_tuple(c.get("color", c.get("colorRGB")))
    elif isinstance(c, (str, int)) and not isinstance(c, bool):
        name = str(c)
    else:
        for k in ("class_name", "class", "label", "category", "cell_type", "type"):
            v = p.get(k)
            if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v) != "":
                name = str(v)
                break
    if color is None:
        color = _rgb_tuple(p.get("color"))
    ot = str(p.get("objectType") or p.get("object_type") or "").lower()
    return name, color, ot


class OverlaySpatialIndex:
    def __init__(self, doc: Any):
        if np is None:
            raise RuntimeError("numpy is required for GeoJSON overlay indexing")
        feats = list(_iter_geojson_features(doc))
        nf = len(feats)
        chunks: list[Any] = []
        buf: list[Any] = []
        ring_len: list[int] = []
        ring_flag: list[int] = []
        unit_nr: list[int] = []
        ufeat: list[int] = []
        ucls: list[int] = []
        udet: list[bool] = []
        ukind: list[int] = []
        self.names: list[str] = []
        self.colors: list[tuple[int, int, int]] = []
        self.props: list[tuple[dict[str, Any], str]] = []
        cidx: dict[str, int] = {}

        def _flush() -> None:
            if buf:
                chunks.append(np.asarray(buf, dtype=np.float32).reshape(-1, 2))
                buf.clear()

        def _add_ring(r: Any, flag: int) -> int:
            if not isinstance(r, list) or not r:
                return 0
            if not isinstance(r[0], (list, tuple)) or len(r[0]) < 2:
                return 0
            pts = [q[:2] for q in r] if len(r[0]) != 2 else r
            buf.extend(pts)
            ring_len.append(len(pts))
            ring_flag.append(flag)
            if len(buf) >= 400_000:
                _flush()
            return 1

        for f in feats:
            p = f.get("properties") if isinstance(f.get("properties"), dict) else {}
            name, color, ot = _describe_feature(p)
            ci = cidx.get(name)
            if ci is None:
                ci = cidx[name] = len(self.names)
                self.names.append(name)
                auto_c = PALETTE_RGB[(len(self.names) - 1) % len(PALETTE_RGB)] if name else (244, 63, 94)
                self.colors.append(color or auto_c)
            units = list(_iter_geom_units(f.get("geometry")))
            nuc_units = [u for u in _iter_geom_units(f.get("nucleusGeometry")) if u[0] == _AREA] if isinstance(f.get("nucleusGeometry"), dict) else []
            fidx = len(self.props)
            self.props.append((p, ot))
            is_det = ot in _DET_TYPES or len(units) > 50 or (not ot and nf > 500)
            for idx_u, (kind, rings) in enumerate(units):
                n = sum(_add_ring(r, fl) for r, fl in rings)
                if idx_u == 0 and kind == _AREA and nuc_units:
                    for _, nrings in nuc_units:
                        n += sum(_add_ring(r, fl | _NUC) for r, fl in nrings)
                if n:
                    unit_nr.append(n)
                    ufeat.append(fidx)
                    ucls.append(ci)
                    udet.append(is_det)
                    ukind.append(kind)
        _flush()
        self.xy = (chunks[0] if len(chunks) == 1 else np.concatenate(chunks)) if chunks else np.zeros((0, 2), np.float32)
        self.roff = np.zeros(len(ring_len) + 1, np.int64)
        if ring_len:
            np.cumsum(np.asarray(ring_len, np.int64), out=self.roff[1:])
        self.rflag = np.asarray(ring_flag, np.uint8)
        self.uoff = np.zeros(len(unit_nr) + 1, np.int64)
        if unit_nr:
            np.cumsum(np.asarray(unit_nr, np.int64), out=self.uoff[1:])
        self.ufeat = np.asarray(ufeat, np.int32)
        self.ucls = np.asarray(ucls, np.int32)
        self.udet = np.asarray(udet, bool)
        self.ukind = np.asarray(ukind, np.uint8)

        x, y, rs, us = self.xy[:, 0], self.xy[:, 1], self.roff[:-1], self.uoff[:-1]
        if not len(us):
            self.bbox = np.zeros((0, 4), np.float32)
            self.extent = (0.0, 0.0, 0.0, 0.0)
            self.ncx = self.ncy = 1
            self.s_idx = self.s_key = self.l_idx = np.zeros(0, np.int64)
            self.counts = np.zeros(len(self.names), np.int64)
            return

        self.bbox = np.stack(
            [
                np.minimum.reduceat(np.minimum.reduceat(x, rs), us),
                np.minimum.reduceat(np.minimum.reduceat(y, rs), us),
                np.maximum.reduceat(np.maximum.reduceat(x, rs), us),
                np.maximum.reduceat(np.maximum.reduceat(y, rs), us),
            ],
            1,
        )
        b = self.bbox
        self.extent = (float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 2].max()), float(b[:, 3].max()))
        gx0, gy0 = self.extent[:2]
        self.ncx = int((self.extent[2] - gx0) // _GRID) + 1
        self.ncy = int((self.extent[3] - gy0) // _GRID) + 1
        small = np.maximum(b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]) <= _GRID
        key = ((b[:, 1] - gy0) // _GRID).astype(np.int64) * self.ncx + ((b[:, 0] - gx0) // _GRID).astype(np.int64)
        si = np.nonzero(small)[0]
        order = np.argsort(key[si], kind="stable")
        self.s_idx, self.s_key = si[order], key[si][order]
        self.l_idx = np.nonzero(~small)[0]
        self.counts = np.bincount(self.ucls, minlength=len(self.names))

    def query(self, x0: float, y0: float, x1: float, y1: float) -> Any:
        if not len(self.ufeat):
            return np.zeros(0, np.int64)
        gx0, gy0 = self.extent[:2]
        cx0 = max(0, int((x0 - _GRID - gx0) // _GRID))
        cx1 = min(self.ncx - 1, int((x1 - gx0) // _GRID))
        cy0 = max(0, int((y0 - _GRID - gy0) // _GRID))
        cy1 = min(self.ncy - 1, int((y1 - gy0) // _GRID))
        parts = [self.l_idx]
        if cx0 <= cx1 and cy0 <= cy1:
            if (cx1 - cx0 + 1) * (cy1 - cy0 + 1) * 2 >= self.ncx * self.ncy:
                parts.append(self.s_idx)
            else:
                rows = np.arange(cy0, cy1 + 1, dtype=np.int64) * self.ncx
                lo = np.searchsorted(self.s_key, rows + cx0, "left")
                hi = np.searchsorted(self.s_key, rows + cx1, "right")
                parts += [self.s_idx[a:z] for a, z in zip(lo.tolist(), hi.tolist()) if z > a]
        idx = np.concatenate(parts) if len(parts) > 1 else parts[0]
        bb = self.bbox[idx]
        return idx[(bb[:, 0] <= x1) & (bb[:, 2] >= x0) & (bb[:, 1] <= y1) & (bb[:, 3] >= y0)]


_OVERLAY_CACHE: OrderedDict[tuple[str, int, int], OverlaySpatialIndex] = OrderedDict()
_OVERLAY_LOCK = threading.Lock()


def _get_loaded_overlay(project_slug: str, overlay_id: str) -> tuple[dict[str, Any], OverlaySpatialIndex]:
    if project_slug == "__DISSECT__":
        didx = build_dissection_workspace_index()
        ov_meta = didx["_wsi_overlays_by_id"].get(overlay_id)
        if not ov_meta:
            didx = build_dissection_workspace_index(force=True)
            ov_meta = didx["_wsi_overlays_by_id"].get(overlay_id)
    else:
        idx = build_project_histo_index(project_slug)
        ov_meta = idx["_overlays_by_id"].get(overlay_id)
        if not ov_meta:
            idx = build_project_histo_index(project_slug, force=True)
            ov_meta = idx["_overlays_by_id"].get(overlay_id)
    if not ov_meta:
        raise KeyError(f"Overlay not found: {overlay_id}")
    fp = Path(ov_meta["path"])
    _assert_safe_histo_path(fp)
    st = fp.stat()
    ck = (ov_meta["path"], st.st_mtime_ns, st.st_size)
    with _OVERLAY_LOCK:
        if ck in _OVERLAY_CACHE:
            _OVERLAY_CACHE.move_to_end(ck)
            return ov_meta, _OVERLAY_CACHE[ck]
    data = OverlaySpatialIndex(_loads_json(fp.read_bytes()))
    with _OVERLAY_LOCK:
        _OVERLAY_CACHE[ck] = data
        while len(_OVERLAY_CACHE) > 8:
            _OVERLAY_CACHE.popitem(last=False)
    return ov_meta, data


def get_overlay_metadata(project_slug: str, overlay_id: str) -> dict[str, Any]:
    meta, data = _get_loaded_overlay(project_slug, overlay_id)
    return {
        "id": meta["id"],
        "name": meta["name"],
        "label": meta["label"],
        "size_kb": meta["size_kb"],
        "objects": int(len(data.ufeat)),
        "features": int(len(data.props)),
        "classes": [
            {"name": n or "(Unclassified)", "raw_name": n, "color": _rgb_to_hex(c), "count": int(cnt)}
            for n, c, cnt in zip(data.names, data.colors, data.counts.tolist())
        ],
    }


def _parse_overlay_style(style_b64: str) -> dict[str, Any]:
    if not style_b64:
        return {"ids": [], "hidden": set(), "fill_opacity": 0.30}
    try:
        padded = style_b64 + "=" * (-len(style_b64) % 4)
        d = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        return {
            "ids": [str(x) for x in (d.get("o") or [])][:12],
            "hidden": {str(x) for x in (d.get("h") or [])},
            "fill_opacity": min(0.85, max(0.0, float(d.get("fo", 0.30)))),
        }
    except Exception:
        return {"ids": [], "hidden": set(), "fill_opacity": 0.30}


def render_overlay_tile_png(
    project_slug: str,
    slide_id: str,
    level: int,
    col: int,
    row: int,
    style_b64: str,
) -> bytes:
    if Image is None or ImageDraw is None or np is None:
        return empty_png()
    st = _parse_overlay_style(style_b64)
    if not st["ids"]:
        return empty_png()

    rec = _resolve_slide_record(project_slug, slide_id)
    src = _SOURCES.get(rec["path"])
    if level < 0 or level > src.max_level:
        return empty_png()
    lw, lh = src.level_size(level)
    x0 = col * TILE - (OVERLAP if col else 0)
    y0 = row * TILE - (OVERLAP if row else 0)
    x1 = min((col + 1) * TILE + OVERLAP, lw)
    y1 = min((row + 1) * TILE + OVERLAP, lh)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return empty_png()

    ds = float(2 ** (src.max_level - level))
    sx, sy = getattr(src, "offset", (0, 0))
    S = 2
    k = S / ds
    arr = np.zeros((h * S, w * S, 4), dtype=np.uint8)
    has_pixels = False
    jobs: list[tuple[int, OverlaySpatialIndex, int, float, float, float, tuple[int, int, int]]] = []

    for oid in st["ids"]:
        try:
            _, d = _get_loaded_overlay(project_slug, oid)
        except Exception:
            continue
        if not len(d.ufeat):
            continue
        vis = np.asarray([n not in st["hidden"] for n in d.names], dtype=bool)
        cols = np.asarray(d.colors, dtype=np.uint8)
        ox, oy = x0 * ds + sx, y0 * ds + sy
        pad = 4 * ds
        hit_idx = d.query(ox - pad, oy - pad, ox + w * ds + pad, oy + h * ds + pad)
        if not len(hit_idx):
            continue
        hit_idx = hit_idx[vis[d.ucls[hit_idx]]]
        if not len(hit_idx):
            continue
        bb = d.bbox[hit_idx]
        sizes = np.maximum(bb[:, 2] - bb[:, 0], bb[:, 3] - bb[:, 1]) * k
        kinds = d.ukind[hit_idx]
        tiny = (kinds != _POINT) & (sizes < 2 * S)
        if tiny.any():
            has_pixels = True
            tb = bb[tiny]
            px = (((tb[:, 0] + tb[:, 2]) * 0.5 - ox) * k).astype(np.int64)
            py = (((tb[:, 1] + tb[:, 3]) * 0.5 - oy) * k).astype(np.int64)
            rgb_tiny = cols[d.ucls[hit_idx[tiny]]]
            rgba = np.concatenate([rgb_tiny, np.full((len(rgb_tiny), 1), 225, dtype=np.uint8)], axis=1)
            H2, W2 = arr.shape[:2]
            for dy in (-1, 0):
                yy = py + dy
                my = (yy >= 0) & (yy < H2)
                for dx in (-1, 0):
                    xx = px + dx
                    m = my & (xx >= 0) & (xx < W2)
                    if m.any():
                        arr[yy[m], xx[m]] = rgba[m]
        for u, sz in zip(hit_idx[~tiny].tolist(), sizes[~tiny].tolist()):
            c_rgb = tuple(int(v) for v in cols[int(d.ucls[u])])
            jobs.append((0 if d.udet[u] else 1, d, int(u), float(sz), ox, oy, c_rgb))

    if not has_pixels and not jobs:
        return empty_png()

    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img, "RGBA")
    jobs.sort(key=lambda j: (j[0], -j[3]))
    fo = st["fill_opacity"]
    for is_ann, d, u, sz, ox, oy, (r, g, b) in jobs:
        kind = int(d.ukind[u])
        r0, r1 = int(d.uoff[u]), int(d.uoff[u + 1])
        if kind == _POINT:
            rad = 3 * S
            for ri in range(r0, r1):
                px_pt, py_pt = d.xy[d.roff[ri]].tolist()
                cx, cy = (px_pt - ox) * k, (py_pt - oy) * k
                draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(r, g, b, 235))
            continue
        rings = []
        for ri in range(r0, r1):
            a, z = int(d.roff[ri]), int(d.roff[ri + 1])
            pts = d.xy[a:z]
            n = z - a
            if n > 64 and n > 3 * sz:
                pts = pts[:: max(1, int(n / max(24.0, 3 * sz)))]
            rings.append((((pts - np.float32((ox, oy))) * np.float32(k)).ravel().tolist(), int(d.rflag[ri])))
        if kind == _AREA and fo > 0:
            fc = (r, g, b, int(255 * fo * (0.65 if is_ann else 1.0)))
            for poly_pts, fl in rings:
                if not (fl & (_HOLE | _NUC)) and len(poly_pts) >= 6:
                    draw.polygon(poly_pts, fill=fc)
        lw_px = (2 * S) if is_ann else S
        for poly_pts, _ in rings:
            if len(poly_pts) >= 4:
                draw.line(poly_pts + poly_pts[:2] if kind == _AREA else poly_pts, fill=(r, g, b, 255), width=lw_px)

    img_out = img.resize((w, h), Image.BILINEAR)
    buf = io.BytesIO()
    img_out.save(buf, format="PNG")
    return buf.getvalue()


def _point_in_poly(pts: Any, x: float, y: float) -> bool:
    xs, ys = pts[:, 0], pts[:, 1]
    xj, yj = np.roll(xs, 1), np.roll(ys, 1)
    dy = np.where(yj == ys, 1e-12, yj - ys)
    c = ((ys > y) != (yj > y)) & (x < (xj - xs) * (y - ys) / dy + xs)
    return bool(np.count_nonzero(c) & 1)


def _point_seg_dist2(pts: Any, x: float, y: float) -> float:
    if len(pts) == 0:
        return float("inf")
    if len(pts) == 1:
        return float((pts[0, 0] - x) ** 2 + (pts[0, 1] - y) ** 2)
    ax, ay = pts[:-1, 0], pts[:-1, 1]
    bx, by = pts[1:, 0], pts[1:, 1]
    dx, dy = bx - ax, by - ay
    denom = np.where((dx * dx + dy * dy) == 0, 1.0, dx * dx + dy * dy)
    t = np.clip(((x - ax) * dx + (y - ay) * dy) / denom, 0.0, 1.0)
    px, py = ax + t * dx, ay + t * dy
    return float(np.min((px - x) ** 2 + (py - y) ** 2))


def hit_test_overlay(
    project_slug: str,
    slide_id: str,
    x: float,
    y: float,
    tol: float,
    style_b64: str,
) -> dict[str, Any] | None:
    if np is None:
        return None
    st = _parse_overlay_style(style_b64)
    if not st["ids"]:
        return None
    rec = _resolve_slide_record(project_slug, slide_id)
    src = _SOURCES.get(rec["path"])
    sx, sy = getattr(src, "offset", (0, 0))
    qx, qy = float(x) + sx, float(y) + sy
    tol2 = float(tol) * float(tol)

    best: tuple[float, OverlaySpatialIndex, int, str] | None = None
    for oid in st["ids"]:
        try:
            meta, d = _get_loaded_overlay(project_slug, oid)
        except Exception:
            continue
        vis = np.asarray([n not in st["hidden"] for n in d.names], dtype=bool)
        cands = d.query(qx - tol, qy - tol, qx + tol, qy + tol)
        if not len(cands):
            continue
        cands = cands[vis[d.ucls[cands]]]
        if not len(cands):
            continue
        bb = d.bbox[cands]
        areas = (bb[:, 2] - bb[:, 0]) * (bb[:, 3] - bb[:, 1])
        order = np.argsort(areas)
        for u, ar in zip(cands[order].tolist(), areas[order].tolist()):
            kind = int(d.ukind[u])
            r0, r1 = int(d.uoff[u]), int(d.uoff[u + 1])
            matched = False
            score = float(ar)
            if kind == _POINT:
                for ri in range(r0, r1):
                    pts = d.xy[d.roff[ri] : d.roff[ri + 1]].astype(np.float64)
                    d2 = _point_seg_dist2(pts, qx, qy)
                    if d2 <= tol2:
                        matched = True
                        score = -1e9 + d2
                        break
            elif kind == _LINE:
                for ri in range(r0, r1):
                    pts = d.xy[d.roff[ri] : d.roff[ri + 1]].astype(np.float64)
                    d2 = _point_seg_dist2(pts, qx, qy)
                    if d2 <= tol2:
                        matched = True
                        score = -1e6 + d2
                        break
            else:
                inside = False
                for ri in range(r0, r1):
                    if int(d.rflag[ri]) & _NUC:
                        continue
                    pts = d.xy[d.roff[ri] : d.roff[ri + 1]].astype(np.float64)
                    if len(pts) >= 3 and _point_in_poly(pts, qx, qy):
                        inside = not inside
                matched = inside
            if matched:
                if best is None or score < best[0]:
                    best = (score, d, int(u), meta["label"])
                break

    if best is None:
        return None
    _, d, u, ov_label = best
    fi = int(d.ufeat[u])
    p, _ = d.props[fi]
    meas_list: list[list[Any]] = []
    m = p.get("measurements")
    if isinstance(m, dict):
        for mk, mv in list(m.items())[:24]:
            meas_list.append([str(mk), mv])
    rings_out = []
    for ri in range(int(d.uoff[u]), int(d.uoff[u + 1])):
        pts = d.xy[d.roff[ri] : d.roff[ri + 1]]
        if len(pts) > 1500:
            pts = pts[:: math.ceil(len(pts) / 1500)]
        rings_out.append(np.round(pts - np.float32((sx, sy)), 1).tolist())
    return {
        "overlay": ov_label,
        "kind": int(d.ukind[u]),
        "class": d.names[int(d.ucls[u])] or "(Unclassified)",
        "color": _rgb_to_hex(d.colors[int(d.ucls[u])]),
        "name": str(p.get("name") or ""),
        "measurements": meas_list,
        "rings": rings_out,
    }


# ---------------------------------------------------------------------------
# Working ROI Polygon Annotations (#2A — Project Compartments + Rename + µm²)
# ---------------------------------------------------------------------------


def get_project_annotation_compartments(project_slug: str) -> list[dict[str, str]]:
    """Return project-specific LCM compartments (no hardcoded Tumor/Non-Tumor)."""
    with db.connect() as conn:
        prow = conn.execute("SELECT compartments_json FROM projects WHERE slug = ?", (project_slug,)).fetchone()
        crows = conn.execute(
            """
            SELECT DISTINCT UPPER(compartment) AS c
            FROM rnaseq_libraries
            WHERE project_slug = ? AND lib_type = 'LCM' AND compartment != '' AND UPPER(compartment) != 'BULK'
            """,
            (project_slug,),
        ).fetchall()

    names: list[str] = []
    if project_slug == "Nasal_Polyp":
        names.extend(["EPITHELIAL", "STROMAL", "SEROMUCOGLAND"])
    if prow and prow["compartments_json"]:
        try:
            for c in json.loads(prow["compartments_json"]):
                cu = str(c).strip().upper()
                if project_slug == "Nasal_Polyp" and cu == "IMMUNE":
                    cu = "STROMAL"
                if cu and cu != "BULK" and cu not in names:
                    names.append(cu)
        except Exception:
            pass
    for r in crows:
        cu = (r["c"] or "").strip().upper()
        if project_slug == "Nasal_Polyp" and cu == "IMMUNE":
            cu = "STROMAL"
        if cu and cu not in names:
            names.append(cu)
    if not names:
        names = ["EPITHELIAL", "STROMAL", "ROI"]
    return [{"name": n, "color": _compartment_hex(n, i)} for i, n in enumerate(names)]


def _polygon_area_px2(polys: list[list[list[list[float]]]]) -> float:
    total = 0.0
    for poly in polys or []:
        for r_idx, ring in enumerate(poly or []):
            if len(ring) < 3:
                continue
            cross = 0.0
            n = len(ring)
            for i in range(n):
                x1, y1 = float(ring[i][0]), float(ring[i][1])
                x2, y2 = float(ring[(i + 1) % n][0]), float(ring[(i + 1) % n][1])
                cross += x1 * y2 - x2 * y1
            area = 0.5 * abs(cross)
            total += -area if r_idx > 0 else area
    return max(0.0, round(total, 1))


def _clean_roi_polys(raw_polys: Any, sx: float = 0.0, sy: float = 0.0, sign: float = 1.0) -> list[list[list[list[float]]]]:
    out: list[list[list[list[float]]]] = []
    for poly in raw_polys or []:
        if not isinstance(poly, list):
            continue
        rings: list[list[list[float]]] = []
        for ring in poly:
            if not isinstance(ring, list):
                continue
            pts = [
                [round(float(pt[0]) + sign * sx, 2), round(float(pt[1]) + sign * sy, 2)]
                for pt in ring
                if isinstance(pt, (list, tuple)) and len(pt) >= 2
            ]
            if len(pts) >= 3:
                if pts[0] != pts[-1]:
                    pts.append(list(pts[0]))
                if len(pts) >= 4:
                    rings.append(pts)
        if rings:
            out.append(rings)
    return out


def _annotation_path_for_slide(project_slug: str, rec: dict[str, Any]) -> Path | None:
    cfg = get_project_histo_config(project_slug)
    if not cfg["annotation_dir"]:
        return None
    ann_dir = Path(cfg["annotation_dir"])
    _assert_safe_histo_path(ann_dir, allow_missing_leaf=True)
    if rec.get("kind") == "lmd":
        return ann_dir / f"{rec['stem']}__{str(rec['slide_id'])[-6:]}.geojson"
    return ann_dir / f"{rec['stem']}.geojson"


def get_slide_annotations(project_slug: str, slide_id: str) -> dict[str, Any]:
    rec = _resolve_slide_record(project_slug, slide_id)
    src = _SOURCES.get(rec["path"])
    mpp_x = float(src.props["mpp_x"]) if src.props.get("mpp_x") else None
    mpp_y = float(src.props["mpp_y"]) if src.props.get("mpp_y") else mpp_x
    sx, sy = getattr(src, "offset", (0, 0))
    compartments = get_project_annotation_compartments(project_slug)
    comp_map = {c["name"].upper(): c["color"] for c in compartments}

    ann_path = _annotation_path_for_slide(project_slug, rec)
    if not ann_path or not ann_path.is_file():
        return {
            "slide_id": slide_id,
            "file": ann_path.name if ann_path else "",
            "exists": False,
            "mpp_x": mpp_x,
            "mpp_y": mpp_y,
            "compartments": compartments,
            "items": [],
        }

    doc = _loads_json(ann_path.read_bytes())
    feats = list(_iter_geojson_features(doc))
    items: list[dict[str, Any]] = []
    for idx, f in enumerate(feats, start=1):
        g = f.get("geometry")
        if not isinstance(g, dict):
            continue
        gt = g.get("type")
        if gt == "Polygon":
            raw_polys = [g.get("coordinates") or []]
        elif gt == "MultiPolygon":
            raw_polys = g.get("coordinates") or []
        else:
            continue
        polys = _clean_roi_polys(raw_polys, float(sx), float(sy), sign=-1.0)
        if not polys:
            continue
        p = f.get("properties") if isinstance(f.get("properties"), dict) else {}
        cls_name, rgb, _ = _describe_feature(p)
        comp = cls_name.strip() or compartments[0]["name"]
        if comp.upper() not in comp_map:
            col_hex = _rgb_to_hex(rgb) if rgb else _compartment_hex(comp, len(compartments))
            compartments.append({"name": comp, "color": col_hex})
            comp_map[comp.upper()] = col_hex
        color_hex = _rgb_to_hex(rgb) if rgb else comp_map[comp.upper()]
        raw_name = str(p.get("name") or "").strip()
        area_px2 = _polygon_area_px2(polys)
        area_um2 = round(area_px2 * mpp_x * mpp_y, 1) if (mpp_x and mpp_y) else None
        items.append(
            {
                "id": str(f.get("id") or uuid.uuid4()),
                "name": raw_name or f"{comp} #{idx}",
                "compartment": comp,
                "color": color_hex,
                "polys": polys,
                "area_px2": area_px2,
                "area_um2": area_um2,
            }
        )

    return {
        "slide_id": slide_id,
        "file": ann_path.name,
        "exists": True,
        "mpp_x": mpp_x,
        "mpp_y": mpp_y,
        "compartments": compartments,
        "items": items,
    }


_ANNOT_SAVE_LOCK = threading.Lock()
_BACKED_UP_FILES: set[str] = set()


def save_slide_annotations(project_slug: str, slide_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    rec = _resolve_slide_record(project_slug, slide_id)
    ann_path = _annotation_path_for_slide(project_slug, rec)
    if not ann_path:
        raise RuntimeError("No annotation directory configured for this project")

    src = _SOURCES.get(rec["path"])
    mpp_x = float(src.props["mpp_x"]) if src.props.get("mpp_x") else None
    mpp_y = float(src.props["mpp_y"]) if src.props.get("mpp_y") else mpp_x
    sx, sy = getattr(src, "offset", (0, 0))
    compartments = get_project_annotation_compartments(project_slug)
    comp_map = {c["name"].upper(): c["color"] for c in compartments}

    with _ANNOT_SAVE_LOCK:
        ann_path.parent.mkdir(parents=True, exist_ok=True)
        kept_non_poly: list[dict[str, Any]] = []
        prev_props_by_id: dict[str, dict[str, Any]] = {}
        if ann_path.is_file():
            try:
                old_doc = _loads_json(ann_path.read_bytes())
            except Exception as exc:
                raise ValueError(f"Existing annotation GeoJSON is unreadable and will not be overwritten: {exc}") from exc
            for f in _iter_geojson_features(old_doc):
                gt = (f.get("geometry") or {}).get("type")
                if gt not in ("Polygon", "MultiPolygon"):
                    kept_non_poly.append(f if "type" in f else {"type": "Feature", "properties": {}, **f})
                elif f.get("id") is not None and isinstance(f.get("properties"), dict):
                    prev_props_by_id[str(f.get("id"))] = dict(f["properties"])
            ap_str = str(ann_path)
            if ap_str not in _BACKED_UP_FILES:
                bak_dir = ann_path.parent / ".peek" / "backups"
                bak_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ann_path, bak_dir / f"{ann_path.name}.{int(time.time())}.bak")
                _BACKED_UP_FILES.add(ap_str)

        features: list[dict[str, Any]] = []
        for idx, it in enumerate(items or [], start=1):
            if not isinstance(it, dict):
                continue
            polys_local = _clean_roi_polys(it.get("polys") or [], 0.0, 0.0, sign=1.0)
            if not polys_local:
                continue
            area_px2 = _polygon_area_px2(polys_local)
            if area_px2 <= 0:
                continue
            polys_disk = _clean_roi_polys(polys_local, float(sx), float(sy), sign=1.0)
            comp = str(it.get("compartment") or compartments[0]["name"]).strip() or compartments[0]["name"]
            raw_col = str(it.get("color") or comp_map.get(comp.upper()) or _compartment_hex(comp, idx))
            rgb = _rgb_tuple(raw_col) or (59, 130, 246)
            roi_name = str(it.get("name") or "").strip() or f"{comp} #{idx}"
            area_um2 = round(area_px2 * mpp_x * mpp_y, 1) if (mpp_x and mpp_y) else None
            feat_id = str(it.get("id") or uuid.uuid4())

            geom = (
                {"type": "Polygon", "coordinates": polys_disk[0]}
                if len(polys_disk) == 1
                else {"type": "MultiPolygon", "coordinates": polys_disk}
            )
            props: dict[str, Any] = dict(prev_props_by_id.get(feat_id) or {})
            props["objectType"] = "annotation"
            props["name"] = roi_name
            props["classification"] = {
                "name": comp,
                "color": [int(rgb[0]), int(rgb[1]), int(rgb[2])],
            }
            prev_meas = props.get("measurements") if isinstance(props.get("measurements"), dict) else {}
            if area_um2 is not None:
                props["measurements"] = {**prev_meas, "area_um2": area_um2}
            elif prev_meas:
                props["measurements"] = prev_meas

            features.append(
                {
                    "type": "Feature",
                    "id": feat_id,
                    "geometry": geom,
                    "properties": props,
                }
            )

        features.extend(kept_non_poly)
        doc_out = {"type": "FeatureCollection", "features": features}
        tmp_path = ann_path.with_suffix(f".geojson.{os.getpid()}.tmp")
        tmp_path.write_text(json.dumps(doc_out, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, ann_path)

    rec["annotation_count"] = len(features)
    invalidate_index_cache(project_slug)
    return get_slide_annotations(project_slug, slide_id)


# ---------------------------------------------------------------------------
# Dedicated Dissection Workspace (WSI Registered Contours + Mapped LMD Captures)
# ---------------------------------------------------------------------------

_DISSECT_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_DISSECT_LOCK = threading.Lock()
_MAPPED_IMG_CACHE: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
_MAPPED_IMG_LOCK = threading.Lock()

PROJECT_CODE_ALIASES: dict[str, str] = {
    "NP": "Nasal_Polyp",
    "AP": "Nasal_Polyp",
    "NASAL_POLYP": "Nasal_Polyp",
    "NASAL POLYPS": "Nasal_Polyp",
    "IP": "Inverted_Papilloma",
    "INVERTED_PAPILLOMA": "Inverted_Papilloma",
    "HNSCCUP": "Unknown_Primary",
    "HNSCUP": "Unknown_Primary",
    "UNKNOWN_PRIMARY": "Unknown_Primary",
    "SNUC": "Sinonasal_Malignancies",
    "SNM": "Sinonasal_Malignancies",
    "SINONASAL_MALIGNANCIES": "Sinonasal_Malignancies",
}


def invalidate_dissection_cache() -> None:
    with _DISSECT_LOCK:
        _DISSECT_CACHE.clear()


def _default_dissection_workspace_config() -> dict[str, Any]:
    projects_dir = db.get_paths()["projects_dir"]
    candidates = [
        projects_dir.parent / "Dissection_Mapping",
        projects_dir / "Dissection_Mapping",
    ]
    root = next((c for c in candidates if c.is_dir()), candidates[0])
    try:
        _assert_safe_histo_path(root, allow_missing_leaf=True)
    except Exception:
        root = candidates[-1]

    master_xlsx = root / "Master_Dissection_Image_Mapping.xlsx"
    wsi_ann_root = root / "WSI_GeoJSON_Annotations"
    geojson_dir = wsi_ann_root / "geojson"
    backup_dir = wsi_ann_root / "geojson_pipeline_backup"
    qc_dir = wsi_ann_root / "qc_overlays"
    mapped_dir = root / "Mapped_Images"

    return {
        "root_dir": str(root),
        "master_xlsx": str(master_xlsx) if master_xlsx.is_file() else "",
        "geojson_dir": str(geojson_dir),
        "backup_geojson_dir": str(backup_dir) if backup_dir.is_dir() else "",
        "qc_overlays_dir": str(qc_dir) if qc_dir.is_dir() else "",
        "mapped_images_dir": str(mapped_dir) if mapped_dir.is_dir() else str(mapped_dir),
        "customized": False,
    }


def get_dissection_workspace_config() -> dict[str, Any]:
    defaults = _default_dissection_workspace_config()
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM user_kv WHERE key = 'dissection_workspace_config'").fetchone()
    if not row or not row["value"]:
        return defaults
    try:
        saved = json.loads(row["value"])
        if not isinstance(saved, dict):
            return defaults
    except Exception:
        return defaults

    root_s = str(saved.get("root_dir") or defaults["root_dir"]).strip()
    root = Path(root_s).expanduser()
    try:
        _assert_safe_histo_path(root, allow_missing_leaf=True)
    except Exception:
        return defaults

    def _pick(key: str, fallback: Path, is_file: bool = False) -> str:
        raw = str(saved.get(key) or "").strip()
        cand = Path(raw).expanduser() if raw else fallback
        try:
            _assert_safe_histo_path(cand, allow_missing_leaf=True)
        except Exception:
            return ""
        if is_file:
            return str(cand) if cand.is_file() else ""
        return str(cand)

    wsi_ann_root = root / "WSI_GeoJSON_Annotations"
    return {
        "root_dir": str(root),
        "master_xlsx": _pick("master_xlsx", root / "Master_Dissection_Image_Mapping.xlsx", is_file=True),
        "geojson_dir": _pick("geojson_dir", wsi_ann_root / "geojson"),
        "backup_geojson_dir": _pick("backup_geojson_dir", wsi_ann_root / "geojson_pipeline_backup"),
        "qc_overlays_dir": _pick("qc_overlays_dir", wsi_ann_root / "qc_overlays"),
        "mapped_images_dir": _pick("mapped_images_dir", root / "Mapped_Images"),
        "customized": True,
    }


def save_dissection_workspace_config(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("reset_defaults"):
        with db.connect() as conn:
            conn.execute("DELETE FROM user_kv WHERE key = 'dissection_workspace_config'")
        invalidate_dissection_cache()
        return get_dissection_workspace_config()

    clean: dict[str, str] = {}
    for key in ("root_dir", "master_xlsx", "geojson_dir", "qc_overlays_dir", "mapped_images_dir"):
        val = str(payload.get(key) or "").strip()
        if not val:
            continue
        p = Path(val).expanduser()
        _assert_safe_histo_path(p, allow_missing_leaf=(key == "geojson_dir"))
        clean[key] = str(p)

    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO user_kv (key, value, updated_at) VALUES ('dissection_workspace_config', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (json.dumps(clean), db.now_iso()),
        )
    invalidate_dissection_cache()
    return get_dissection_workspace_config()


def _normalize_dissection_compartment(raw_val: str, project_slug: str = "") -> str:
    s = re.sub(r"^LCM[_\-\s]+", "", str(raw_val or "").strip(), flags=re.IGNORECASE)
    s = re.sub(r"[_\-\s]+\d+$", "", s).strip().upper()
    if s in ("EPI", "EPITHELIUM", "EPITHELIAL"):
        return "EPITHELIAL"
    if s in ("SEROMUCOSAL", "SEROMUCOUS", "SEROMUCOGLAND", "SMG", "GLAND", "GLANDULAR"):
        return "SEROMUCOGLAND"
    if s in ("IMMUNE", "LYMPHOCYTE", "LYMPHOCYTES", "STROMA", "STROMAL"):
        return "STROMAL" if project_slug in ("Nasal_Polyp", "NP") or s in ("STROMA", "STROMAL") else "IMMUNE"
    if s in ("TUM", "TUMOUR", "TUMOR"):
        return "TUMOR"
    return s or "ROI"


def _strip_mapped_prefix(rel_path: str) -> str:
    s = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    if s.lower().startswith("mapped_images/"):
        s = s[len("mapped_images/") :]
    return s


def _resolve_project_code(raw_code: str, db_projects: dict[str, str]) -> tuple[str, str]:
    c = str(raw_code or "").strip()
    if not c:
        return "UNMAPPED", "Unmapped / Pending Prep"
    up = c.upper()
    if c in db_projects:
        return c, db_projects[c]
    mapped = PROJECT_CODE_ALIASES.get(up)
    if mapped and mapped in db_projects:
        return mapped, db_projects[mapped]
    for slug, pname in db_projects.items():
        if slug.upper() == up or pname.upper() == up:
            return slug, pname
    if mapped:
        return mapped, mapped.replace("_", " ")
    return c, c.replace("_", " ")


def _parse_geojson_summary_fast(fp: Path, project_slug: str) -> dict[str, Any]:
    try:
        doc = _loads_json(fp.read_bytes())
    except Exception:
        return {"polygon_count": 0, "review_count": 0, "block_id": "", "sample_ids": [], "compartments": []}
    poly_cnt = 0
    rev_cnt = 0
    block_id = ""
    sids: list[str] = []
    comps: list[str] = []
    for f in _iter_geojson_features(doc):
        gt = (f.get("geometry") or {}).get("type")
        if gt not in ("Polygon", "MultiPolygon"):
            continue
        poly_cnt += 1
        p = f.get("properties") if isinstance(f.get("properties"), dict) else {}
        meta = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        if not block_id and meta.get("block_id"):
            block_id = str(meta["block_id"]).strip()
        sid = str(meta.get("sample_id") or "").strip()
        if sid and sid not in sids:
            sids.append(sid)
        tier = str(meta.get("confidence_tier") or "").strip().upper()
        nm = str(p.get("name") or "")
        if tier == "REVIEW_PRIORITY" or "[REVIEW]" in nm.upper():
            rev_cnt += 1
        cls_name, _, _ = _describe_feature(p)
        comp = _normalize_dissection_compartment(cls_name or str(meta.get("resolved_compartment") or ""), project_slug)
        if comp and comp not in comps:
            comps.append(comp)
    return {
        "polygon_count": poly_cnt,
        "review_count": rev_cnt,
        "block_id": block_id,
        "sample_ids": sids,
        "compartments": comps,
    }


def build_dissection_workspace_index(force: bool = False) -> dict[str, Any]:
    from . import sync

    u = db.current_user()
    uname = u["username"] if u else "_anon"
    paths = db.get_paths()
    cfg = get_dissection_workspace_config()

    xlsx_path = Path(cfg["master_xlsx"]) if cfg["master_xlsx"] else None
    gdir_path = Path(cfg["geojson_dir"]) if cfg["geojson_dir"] else None
    xlsx_mtime = xlsx_path.stat().st_mtime_ns if (xlsx_path and xlsx_path.is_file()) else 0
    gdir_mtime = gdir_path.stat().st_mtime_ns if (gdir_path and gdir_path.is_dir()) else 0

    cache_key = (str(paths["projects_dir"]), str(paths["data_dir"]), uname, cfg["root_dir"], xlsx_mtime, gdir_mtime)
    now_t = time.monotonic()
    if not force:
        with _DISSECT_LOCK:
            hit = _DISSECT_CACHE.get(cache_key)
            if hit and (now_t - hit[0]) < 15.0:
                return hit[1]

    with db.connect() as conn:
        prows = conn.execute("SELECT slug, name FROM projects WHERE archived = 0 ORDER BY name").fetchall()
    db_projects = {r["slug"]: r["name"] for r in prows}

    # 1. Collect all physical WSI slides & reference overlays across all active projects' slide_dirs
    wsi_by_proj_and_tok: dict[tuple[str, str], dict[str, Any]] = {}
    wsi_by_tok_any: dict[str, tuple[str, dict[str, Any]]] = {}
    wsi_blocks_seed: dict[str, dict[str, Any]] = {}
    dissect_slides_by_id: dict[str, dict[str, Any]] = {}
    dissect_overlays_by_id: dict[str, dict[str, Any]] = {}
    seen_phys_wsi: set[str] = set()

    for pslug, pname in db_projects.items():
        try:
            pidx = build_project_histo_index(pslug)
        except Exception:
            continue
        for sid_k, srec in pidx["_slides_by_id"].items():
            if srec["kind"] == "wsi":
                dissect_slides_by_id[sid_k] = srec
                seen_phys_wsi.add(srec["path"])
                for ov in srec.get("overlays", []):
                    dissect_overlays_by_id[ov["id"]] = ov
        for bid, slist in pidx["_patient_slides"].items():
            wsi_slides = [s for s in slist if s["kind"] == "wsi"]
            if not wsi_slides:
                continue
            s0 = wsi_slides[0]
            bkey = f"{pslug}::{bid}"
            wsi_blocks_seed[bkey] = {
                "project_slug": pslug,
                "project_name": pname,
                "block_id": bid,
                "short_id": s0["stem"],
                "wsi_slide": s0,
            }
            for tok in [s0["stem"].lower(), *_block_tokens(bid)]:
                wsi_by_proj_and_tok.setdefault((pslug, tok), s0)
                wsi_by_tok_any.setdefault(tok, (pslug, s0))

        # Also index any physical WSI scan in this project's slide_dirs whose block lives in a sibling project (e.g. IP)
        pcfg = pidx.get("config") or {}
        ov_by_stem_local: dict[str, list[dict[str, Any]]] = {}
        for odir_s in [*pcfg.get("overlay_dirs", []), *pcfg.get("slide_dirs", [])]:
            odir = Path(odir_s)
            if not odir.is_dir():
                continue
            try:
                _assert_safe_histo_path(odir)
            except Exception:
                continue
            for fn in sorted(os.listdir(odir)):
                low = fn.lower()
                if not low.endswith(GEOJSON_EXTS):
                    continue
                fp = odir / fn
                if not fp.is_file():
                    continue
                fp_str = str(fp.resolve(strict=False))
                raw_stem = fn[:-8] if low.endswith(".geojson") else fn[:-9]
                ov_id = _make_overlay_id("dissect", fp_str)
                ov_kb = max(1, fp.stat().st_size // 1024)
                for m_sep in re.finditer(r"[_-]", raw_stem):
                    pfx = raw_stem[: m_sep.start()].lower()
                    sfx = raw_stem[m_sep.end() :].lstrip("_- ") or raw_stem
                    if pfx:
                        ov_obj = {"id": ov_id, "name": fn, "label": sfx, "path": fp_str, "size_kb": ov_kb}
                        ov_by_stem_local.setdefault(pfx, []).append(ov_obj)
                        dissect_overlays_by_id[ov_id] = ov_obj

        for sdir_s in pcfg.get("slide_dirs", []):
            sdir = Path(sdir_s)
            if not sdir.is_dir():
                continue
            try:
                _assert_safe_histo_path(sdir)
            except Exception:
                continue
            for fn in sorted(os.listdir(sdir)):
                ext = os.path.splitext(fn)[1].lower()
                if ext not in ALL_SLIDE_EXTS:
                    continue
                fp = sdir / fn
                if not fp.is_file():
                    continue
                fp_str = str(fp.resolve(strict=False))
                if fp_str in seen_phys_wsi:
                    continue
                seen_phys_wsi.add(fp_str)
                stem = _slide_stem(fn)
                stem_low = stem.lower()
                stem_compact = stem_low.replace("_", "").replace("-", "")
                sid_new = _make_slide_id("dissect", "wsi", fp_str)
                ovs = list({o["id"]: o for o in [*ov_by_stem_local.get(stem_low, []), *ov_by_stem_local.get(stem_compact, [])]}.values())
                srec_new = {
                    "slide_id": sid_new,
                    "kind": "wsi",
                    "stage": "H&E WSI",
                    "label": f"H&E · {fn}",
                    "short_label": stem,
                    "filename": fn,
                    "stem": stem,
                    "path": fp_str,
                    "size_mb": round(fp.stat().st_size / (1024 * 1024), 1),
                    "overlays": ovs,
                    "annotation_count": 0,
                    "block_ids": [],
                }
                dissect_slides_by_id[sid_new] = srec_new
                wsi_by_tok_any.setdefault(stem_low, (pslug, srec_new))
                wsi_by_tok_any.setdefault(stem_compact, (pslug, srec_new))

    # 2. Scan WSI_GeoJSON_Annotations/geojson/*.geojson
    geojson_by_stem: dict[str, Path] = {}
    if gdir_path and gdir_path.is_dir():
        try:
            _assert_safe_histo_path(gdir_path)
            for fn in sorted(os.listdir(gdir_path)):
                if fn.lower().endswith(".geojson") and not fn.startswith("."):
                    fp = gdir_path / fn
                    if fp.is_file():
                        geojson_by_stem[_slide_stem(fn).lower()] = fp
        except Exception:
            pass

    # 3. Parse Master_Dissection_Image_Mapping.xlsx (SubImage_Mapping + Region_Summary)
    captures_by_sample: dict[str, list[dict[str, Any]]] = {}
    tubes_by_block: dict[str, list[dict[str, Any]]] = {}
    blocks_meta: dict[str, dict[str, Any]] = {}
    tok_to_known_bkeys: dict[str, list[str]] = {}

    def _register_block_tokens(bkey: str, bid: str, short_id: str) -> None:
        for t in [short_id.lower(), *_block_tokens(bid)]:
            if t and bkey not in tok_to_known_bkeys.setdefault(t, []):
                tok_to_known_bkeys[t].append(bkey)

    def _ensure_block(pslug: str, pname: str, bid: str, short_hint: str = "") -> dict[str, Any]:
        bkey = f"{pslug}::{bid}"
        if bkey in blocks_meta:
            if short_hint and not blocks_meta[bkey]["short_id"]:
                blocks_meta[bkey]["short_id"] = short_hint
            return blocks_meta[bkey]
        seed = wsi_blocks_seed.get(bkey)
        wsi_s = seed["wsi_slide"] if seed else None
        cand_toks = ([short_hint.lower(), short_hint.lower().replace("_", "").replace("-", "")] if short_hint else []) + _block_tokens(bid)
        if not wsi_s:
            for tok in cand_toks:
                if not tok:
                    continue
                wsi_s = wsi_by_proj_and_tok.get((pslug, tok))
                if wsi_s:
                    break
        if not wsi_s:
            for tok in cand_toks:
                if not tok:
                    continue
                any_hit = wsi_by_tok_any.get(tok)
                if any_hit:
                    wsi_s = any_hit[1]
                    break
        short_id = wsi_s["stem"] if wsi_s else (short_hint or (_block_tokens(bid)[-1] if _block_tokens(bid) else bid))
        rec = {
            "block_key": bkey,
            "project_slug": pslug,
            "project_name": pname,
            "block_id": bid,
            "short_id": short_id,
            "wsi_slide": wsi_s,
            "geojson_path": None,
            "polygon_count": 0,
            "review_count": 0,
            "compartments": [],
            "sample_ids": [],
        }
        blocks_meta[bkey] = rec
        if pslug != "UNMAPPED":
            _register_block_tokens(bkey, bid, short_id)
        return rec

    for bkey, seed in wsi_blocks_seed.items():
        _ensure_block(seed["project_slug"], seed["project_name"], seed["block_id"], seed["short_id"])

    if xlsx_path and xlsx_path.is_file():
        try:
            _assert_safe_histo_path(xlsx_path)
            sheets = sync._xlsx_sheets_matrices(xlsx_path.read_bytes())
        except Exception:
            sheets = []

        if len(sheets) >= 1 and sheets[0]:
            sh0 = sheets[0]
            h0 = {str(col).strip(): idx for idx, col in enumerate(sh0[0])}
            g0 = lambda r, k: (str(r[h0[k]]).strip() if k in h0 and h0[k] < len(r) else "")
            role_order = {"before": 0, "after": 1, "cap": 2}
            for row in sh0[1:]:
                sid = g0(row, "Final_Sample_ID") or g0(row, "Original_Dissection_Sample_ID")
                rel_tif = _strip_mapped_prefix(g0(row, "Exported_TIFF_Path"))
                if not sid or not rel_tif:
                    continue
                role = (g0(row, "Image_Role") or "lmd").lower()
                captures_by_sample.setdefault(sid, []).append(
                    {
                        "role": role,
                        "role_rank": role_order.get(role, 3),
                        "rel_path": rel_tif,
                        "timestamp": g0(row, "Capture_Timestamp"),
                        "magnification": g0(row, "Magnification"),
                        "element_name": g0(row, "LIF_Element_Name"),
                    }
                )

        if len(sheets) >= 2 and sheets[1]:
            sh1 = sheets[1]
            h1 = {str(col).strip(): idx for idx, col in enumerate(sh1[0])}
            g1 = lambda r, k: (str(r[h1[k]]).strip() if k in h1 and h1[k] < len(r) else "")
            # Process project-mapped rows first so unprepped tubes from the same block merge onto the known block
            ordered_rows = sorted(sh1[1:], key=lambda r: 0 if g1(r, "Freedom_Project") else 1)
            for row in ordered_rows:
                sid = g1(row, "Final_Sample_ID") or g1(row, "Original_Dissection_Sample_ID")
                if not sid:
                    continue
                pcode = g1(row, "Freedom_Project")
                pslug, pname = _resolve_project_code(pcode, db_projects)
                bid = g1(row, "Freedom_Sample_Block") or g1(row, "Sample_Source") or "Unassigned"
                exp_folder = _strip_mapped_prefix(g1(row, "Exported_Folder_Path"))
                folder_short = exp_folder.split("/")[0] if "/" in exp_folder else ""

                brec = None
                if pslug == "UNMAPPED":
                    for tok in ([folder_short.lower(), folder_short.lower().replace("_", "").replace("-", "")] if folder_short else []) + _block_tokens(bid):
                        cands = tok_to_known_bkeys.get(tok, [])
                        if len(cands) == 1:
                            brec = blocks_meta[cands[0]]
                            pslug = brec["project_slug"]
                            break
                if brec is None:
                    brec = _ensure_block(pslug, pname, bid, folder_short)

                comp = _normalize_dissection_compartment(g1(row, "Target_Section"), pslug)
                if comp and comp not in brec["compartments"]:
                    brec["compartments"].append(comp)
                if sid not in brec["sample_ids"]:
                    brec["sample_ids"].append(sid)

                caps = sorted(captures_by_sample.get(sid, []), key=lambda c: (c["role_rank"], c["rel_path"]))
                try:
                    area_val = round(float(g1(row, "Total_Fragment_Area_um2")), 1)
                except Exception:
                    area_val = None

                strip_idx = g1(row, "Strip_Index")
                tube_ord = g1(row, "Tube_Order")
                tube_num = g1(row, "Tube_Number")
                strip_lbl = f"Strip {strip_idx} · {tube_ord}{tube_num}".strip(" ·") if (strip_idx or tube_ord or tube_num) else ""

                tubes_by_block.setdefault(brec["block_key"], []).append(
                    {
                        "sample_id": sid,
                        "original_sample_id": g1(row, "Original_Dissection_Sample_ID"),
                        "renamed_library_id": g1(row, "NP_AP_LCM_Renamed_ID") or g1(row, "CPB_Library_ID") or g1(row, "IP_Anonymized_Library_ID"),
                        "freedom_stt": g1(row, "Freedom_STT"),
                        "batch_date": g1(row, "Batch_Date"),
                        "prep_date": g1(row, "Freedom_Prep_Date"),
                        "compartment": comp,
                        "target_section": g1(row, "Target_Section"),
                        "strip_tube": strip_lbl,
                        "excel_area_um2": area_val,
                        "mapping_status": g1(row, "Freedom_Mapping_Status") or g1(row, "Mapping_Status"),
                        "exported_folder": exp_folder,
                        "remark": g1(row, "Excel_Remark"),
                        "captures": caps,
                    }
                )

    # 4. Bind GeoJSON files to matched blocks (or create blocks if GeoJSON-only)
    bound_stems: set[str] = set()
    for bkey, brec in list(blocks_meta.items()):
        cands = [str(brec["short_id"]).lower(), *_block_tokens(brec["block_id"])]
        gfp = next((geojson_by_stem[c] for c in cands if c in geojson_by_stem), None)
        if gfp is not None:
            stem_k = _slide_stem(gfp.name).lower()
            bound_stems.add(stem_k)
            brec["geojson_path"] = str(gfp)
            gsum = _parse_geojson_summary_fast(gfp, brec["project_slug"])
            brec["polygon_count"] = gsum["polygon_count"]
            brec["review_count"] = gsum["review_count"]
            for s in gsum["sample_ids"]:
                if s not in brec["sample_ids"]:
                    brec["sample_ids"].append(s)
            for c in gsum["compartments"]:
                if c not in brec["compartments"]:
                    brec["compartments"].append(c)

    for stem_k, gfp in geojson_by_stem.items():
        if stem_k in bound_stems:
            continue
        hit_any = wsi_by_tok_any.get(stem_k)
        pslug = hit_any[0] if hit_any else ("Nasal_Polyp" if "Nasal_Polyp" in db_projects else next(iter(db_projects), "UNMAPPED"))
        pname = db_projects.get(pslug, pslug.replace("_", " "))
        gsum = _parse_geojson_summary_fast(gfp, pslug)
        bid = gsum["block_id"] or stem_k.upper()
        brec = _ensure_block(pslug, pname, bid, stem_k)
        brec["geojson_path"] = str(gfp)
        brec["polygon_count"] = gsum["polygon_count"]
        brec["review_count"] = gsum["review_count"]
        for s in gsum["sample_ids"]:
            if s not in brec["sample_ids"]:
                brec["sample_ids"].append(s)
        for c in gsum["compartments"]:
            if c not in brec["compartments"]:
                brec["compartments"].append(c)

    qc_dir = Path(cfg["qc_overlays_dir"]) if cfg["qc_overlays_dir"] else None

    public_blocks: list[dict[str, Any]] = []
    project_counts_map: dict[str, dict[str, Any]] = {}
    total_tubes = 0
    total_polygons = 0
    total_images = 0
    wsi_overlaid_blocks = 0
    review_blocks = 0
    review_polygons = 0

    for bkey in sorted(blocks_meta.keys(), key=lambda k: (0 if blocks_meta[k]["project_slug"] != "UNMAPPED" else 1, blocks_meta[k]["project_name"], db.natural_sort_key(blocks_meta[k]["block_id"]))):
        brec = blocks_meta[bkey]
        btubes = tubes_by_block.get(bkey, [])
        img_cnt = sum(len(t["captures"]) for t in btubes)
        has_wsi = brec["wsi_slide"] is not None
        has_geo = bool(brec["geojson_path"] and brec["polygon_count"] > 0)
        if not has_wsi and not has_geo and not btubes:
            continue

        if has_wsi and has_geo:
            wsi_overlaid_blocks += 1
        if brec["review_count"] > 0:
            review_blocks += 1
            review_polygons += brec["review_count"]

        total_tubes += len(btubes)
        total_polygons += brec["polygon_count"]
        total_images += img_cnt

        ps = brec["project_slug"]
        pentry = project_counts_map.setdefault(
            ps,
            {"project_slug": ps, "project_name": brec["project_name"], "blocks": 0, "tubes": 0, "wsi_overlaid": 0},
        )
        pentry["blocks"] += 1
        pentry["tubes"] += len(btubes)
        if has_wsi and has_geo:
            pentry["wsi_overlaid"] += 1

        has_qc_ov = bool(qc_dir and (qc_dir / "slides" / f"{brec['short_id']}_overview.jpg").is_file())
        public_blocks.append(
            {
                "block_key": bkey,
                "project_slug": ps,
                "project_name": brec["project_name"],
                "block_id": brec["block_id"],
                "short_id": brec["short_id"],
                "has_wsi": has_wsi,
                "wsi_slide_id": brec["wsi_slide"]["slide_id"] if has_wsi else "",
                "has_geojson": has_geo,
                "polygon_count": brec["polygon_count"],
                "review_count": brec["review_count"],
                "tube_count": len(btubes),
                "image_count": img_cnt,
                "has_qc_overview": has_qc_ov,
                "compartments": brec["compartments"],
                "sample_ids": brec["sample_ids"],
            }
        )

    out = {
        "engine": get_engine_status(),
        "config": cfg,
        "summary": {
            "total_blocks": len(public_blocks),
            "wsi_overlaid_blocks": wsi_overlaid_blocks,
            "total_tubes": total_tubes,
            "total_polygons": total_polygons,
            "total_mapped_images": total_images,
            "review_blocks": review_blocks,
            "review_polygons": review_polygons,
        },
        "projects": list(project_counts_map.values()),
        "blocks": public_blocks,
        "_blocks_meta": blocks_meta,
        "_tubes_by_block": tubes_by_block,
        "_wsi_slides_by_id": dissect_slides_by_id,
        "_wsi_overlays_by_id": dissect_overlays_by_id,
    }
    with _DISSECT_LOCK:
        _DISSECT_CACHE[cache_key] = (now_t, out)
    return out


def get_dissection_overview(refresh: bool = False) -> dict[str, Any]:
    if refresh:
        invalidate_dissection_cache()
    idx = build_dissection_workspace_index(force=refresh)
    return {k: v for k, v in idx.items() if not k.startswith("_")}


def _dissection_geojson_path_for_block(cfg: dict[str, Any], brec: dict[str, Any]) -> Path:
    if brec.get("geojson_path"):
        gp = Path(brec["geojson_path"])
        _assert_safe_histo_path(gp, allow_missing_leaf=True)
        return gp
    gdir = Path(cfg["geojson_dir"])
    _assert_safe_histo_path(gdir, allow_missing_leaf=True)
    stem = str(brec.get("short_id") or brec["block_id"]).strip()
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem) or "slide"
    return gdir / f"{safe_stem}.geojson"


def get_dissection_block_detail(block_key: str) -> dict[str, Any]:
    idx = build_dissection_workspace_index()
    brec = idx["_blocks_meta"].get(block_key)
    if not brec:
        idx = build_dissection_workspace_index(force=True)
        brec = idx["_blocks_meta"].get(block_key)
    if not brec:
        raise KeyError(f"Dissection block not found: {block_key}")

    cfg = idx["config"]
    pslug = brec["project_slug"]
    short_id = str(brec["short_id"])
    wsi_slide = brec["wsi_slide"]
    wsi_info = get_slide_info("__DISSECT__", wsi_slide["slide_id"]) if wsi_slide else None
    mpp_x = float(wsi_info["mpp_x"]) if (wsi_info and wsi_info.get("mpp_x")) else None
    mpp_y = float(wsi_info["mpp_y"]) if (wsi_info and wsi_info.get("mpp_y")) else mpp_x
    sx, sy = 0.0, 0.0
    if wsi_slide:
        try:
            src_obj = _SOURCES.get(wsi_slide["path"])
            sx, sy = [float(v) for v in getattr(src_obj, "offset", (0, 0))]
        except Exception:
            sx, sy = 0.0, 0.0

    compartments = (
        get_project_annotation_compartments(pslug)
        if pslug != "UNMAPPED"
        else [{"name": "EPITHELIAL", "color": "#3b82f6"}, {"name": "STROMAL", "color": "#10b981"}, {"name": "ROI", "color": "#eab308"}]
    )
    comp_map = {c["name"].upper(): c["color"] for c in compartments}

    qc_dir = Path(cfg["qc_overlays_dir"]) if cfg["qc_overlays_dir"] else None
    mapped_root = Path(cfg["mapped_images_dir"]) if cfg["mapped_images_dir"] else None
    backup_dir = Path(cfg["backup_geojson_dir"]) if cfg["backup_geojson_dir"] else None

    qc_overview_url = ""
    if qc_dir and (qc_dir / "slides" / f"{short_id}_overview.jpg").is_file():
        qc_overview_url = f"/api/dissection/media/qc/slides/{short_id}_overview.jpg"

    ann_path = _dissection_geojson_path_for_block(cfg, brec)
    has_pipeline_backup = bool(backup_dir and (backup_dir / ann_path.name).is_file())

    annotations: list[dict[str, Any]] = []
    if ann_path.is_file():
        doc = _loads_json(ann_path.read_bytes())
        for i_f, f in enumerate(_iter_geojson_features(doc), start=1):
            g = f.get("geometry")
            if not isinstance(g, dict):
                continue
            gt = g.get("type")
            if gt == "Polygon":
                raw_polys = [g.get("coordinates") or []]
            elif gt == "MultiPolygon":
                raw_polys = g.get("coordinates") or []
            else:
                continue
            polys = _clean_roi_polys(raw_polys, sx, sy, sign=-1.0)
            if not polys:
                continue
            p = f.get("properties") if isinstance(f.get("properties"), dict) else {}
            meta = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
            meas = p.get("measurements") if isinstance(p.get("measurements"), dict) else {}
            cls_name, rgb, _ = _describe_feature(p)
            comp = _normalize_dissection_compartment(cls_name or str(meta.get("resolved_compartment") or ""), pslug)
            if comp.upper() not in comp_map:
                c_hex = _rgb_to_hex(rgb) if rgb else _compartment_hex(comp, len(compartments))
                compartments.append({"name": comp, "color": c_hex})
                comp_map[comp.upper()] = c_hex
            color_hex = comp_map[comp.upper()]

            feat_id = str(f.get("id") or f"roi-{i_f}")
            sample_id = str(meta.get("sample_id") or (feat_id.split("__")[0] if "__" in feat_id else "")).strip()
            raw_name = str(p.get("name") or "").strip() or sample_id or f"{comp} #{i_f}"
            tier = str(meta.get("confidence_tier") or ("REVIEW_PRIORITY" if "[REVIEW]" in raw_name.upper() else "MANUAL")).strip().upper()
            rflags = meta.get("review_flags") if isinstance(meta.get("review_flags"), list) else []

            area_px2 = _polygon_area_px2(polys)
            if mpp_x and mpp_y:
                area_um2 = round(area_px2 * mpp_x * mpp_y, 1)
            elif meas.get("area_wsi_um2") is not None:
                area_um2 = round(float(meas["area_wsi_um2"]), 1)
            elif meas.get("area_um2") is not None:
                area_um2 = round(float(meas["area_um2"]), 1)
            else:
                area_um2 = None

            area_lmd = meas.get("area_lmd_um2") or meta.get("excel_total_area_um2")
            area_lmd_um2 = round(float(area_lmd), 1) if area_lmd is not None else None

            qc_det = ""
            if qc_dir and sample_id and (qc_dir / "regions" / f"{short_id}__{sample_id}_detail.jpg").is_file():
                qc_det = f"/api/dissection/media/qc/regions/{short_id}__{sample_id}_detail.jpg"

            annotations.append(
                {
                    "id": feat_id,
                    "name": raw_name,
                    "compartment": comp,
                    "color": color_hex,
                    "polys": polys,
                    "area_px2": area_px2,
                    "area_um2": area_um2,
                    "area_lmd_um2": area_lmd_um2,
                    "sample_id": sample_id,
                    "freedom_stt": str(meta.get("freedom_stt") or ""),
                    "batch_date": str(meta.get("batch_date") or ""),
                    "confidence_tier": tier,
                    "review_flags": [str(x) for x in rflags if x],
                    "qc_detail_url": qc_det,
                }
            )

    # Build enriched tubes list with resolved browser JPEG URLs for Before / After / Cap .tiffs
    raw_tubes = idx["_tubes_by_block"].get(block_key, [])
    tubes_out: list[dict[str, Any]] = []
    seen_tube_sids: set[str] = set()

    def _build_capture_entries(caps_raw: list[dict[str, Any]], exp_folder: str, sid: str) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        seen_rels: set[str] = set()
        role_counts: dict[str, int] = {}
        role_titles = {"before": "Before", "after": "After", "cap": "Cap"}

        for c in caps_raw:
            rel = _strip_mapped_prefix(c["rel_path"])
            if not rel or rel in seen_rels:
                continue
            seen_rels.add(rel)
            role = c.get("role") or "lmd"
            role_counts[role] = role_counts.get(role, 0) + 1
            enc_rel = "/".join(re.sub(r"^/+", "", pt) for pt in rel.split("/"))
            entries.append(
                {
                    "role": role,
                    "label": f"{role_titles.get(role, role.upper())}" + (f" #{role_counts[role]}" if role_counts[role] > 1 else ""),
                    "rel_path": rel,
                    "url": f"/api/dissection/media/mapped/{enc_rel}?max_dim=1400",
                    "full_url": f"/api/dissection/media/mapped/{enc_rel}?max_dim=3000",
                    "timestamp": c.get("timestamp", ""),
                    "magnification": c.get("magnification", ""),
                }
            )

        # Fallback directory check if Mapped_Images/<short_id>/<sample_id> has files on disk not listed in sheet
        if not entries and mapped_root and mapped_root.is_dir():
            cand_dirs = []
            if exp_folder:
                cand_dirs.append(mapped_root / exp_folder)
            if sid:
                cand_dirs.append(mapped_root / short_id / sid)
            for cdir in cand_dirs:
                if cdir.is_dir():
                    for fn in sorted(os.listdir(cdir)):
                        if os.path.splitext(fn)[1].lower() not in FLAT_IMG_EXTS:
                            continue
                        rel = (cdir / fn).relative_to(mapped_root).as_posix()
                        if rel in seen_rels:
                            continue
                        seen_rels.add(rel)
                        low = fn.lower()
                        role = "before" if "before" in low or "_pre" in low else ("after" if "after" in low or "_cut" in low else ("cap" if "cap" in low or "wol" in low else "lmd"))
                        role_counts[role] = role_counts.get(role, 0) + 1
                        entries.append(
                            {
                                "role": role,
                                "label": f"{role_titles.get(role, 'LMD')}" + (f" #{role_counts[role]}" if role_counts[role] > 1 else ""),
                                "rel_path": rel,
                                "url": f"/api/dissection/media/mapped/{rel}?max_dim=1400",
                                "full_url": f"/api/dissection/media/mapped/{rel}?max_dim=3000",
                                "timestamp": "",
                                "magnification": "",
                            }
                        )
                    break
        return entries

    for t in raw_tubes:
        sid = t["sample_id"]
        seen_tube_sids.add(sid)
        qc_det = ""
        if qc_dir and (qc_dir / "regions" / f"{short_id}__{sid}_detail.jpg").is_file():
            qc_det = f"/api/dissection/media/qc/regions/{short_id}__{sid}_detail.jpg"
        caps_out = _build_capture_entries(t["captures"], t.get("exported_folder", ""), sid)
        linked_anns = [a for a in annotations if a["sample_id"] == sid]
        tier = linked_anns[0]["confidence_tier"] if linked_anns else ("MAPPED" if caps_out else "UNMAPPED")
        tubes_out.append(
            {
                **{k: v for k, v in t.items() if k != "captures"},
                "polygon_count": len(linked_anns),
                "confidence_tier": tier,
                "qc_detail_url": qc_det,
                "captures": caps_out,
            }
        )

    # Also surface any sample_id present in GeoJSON annotations that wasn't in Region_Summary
    for a in annotations:
        sid = a["sample_id"]
        if not sid or sid in seen_tube_sids:
            continue
        seen_tube_sids.add(sid)
        caps_out = _build_capture_entries([], "", sid)
        tubes_out.append(
            {
                "sample_id": sid,
                "original_sample_id": sid,
                "renamed_library_id": "",
                "freedom_stt": a["freedom_stt"],
                "batch_date": a["batch_date"],
                "prep_date": "",
                "compartment": a["compartment"],
                "target_section": a["compartment"],
                "strip_tube": "",
                "excel_area_um2": a["area_lmd_um2"],
                "mapping_status": "GEOJSON_REGISTERED",
                "exported_folder": "",
                "remark": "",
                "polygon_count": sum(1 for x in annotations if x["sample_id"] == sid),
                "confidence_tier": a["confidence_tier"],
                "qc_detail_url": a["qc_detail_url"],
                "captures": caps_out,
            }
        )

    public_block = next((b for b in idx["blocks"] if b["block_key"] == block_key), None) or {
        "block_key": block_key,
        "project_slug": pslug,
        "project_name": brec["project_name"],
        "block_id": brec["block_id"],
        "short_id": short_id,
        "has_wsi": bool(wsi_slide),
        "wsi_slide_id": wsi_slide["slide_id"] if wsi_slide else "",
    }

    return {
        "block": public_block,
        "wsi_info": wsi_info,
        "qc_overview_url": qc_overview_url,
        "has_pipeline_backup": has_pipeline_backup,
        "geojson_file": ann_path.name,
        "compartments": compartments,
        "annotations": annotations,
        "tubes": tubes_out,
    }


def save_dissection_block_annotations(
    block_key: str,
    items: list[dict[str, Any]] | None = None,
    action: str = "",
) -> dict[str, Any]:
    idx = build_dissection_workspace_index()
    brec = idx["_blocks_meta"].get(block_key)
    if not brec:
        idx = build_dissection_workspace_index(force=True)
        brec = idx["_blocks_meta"].get(block_key)
    if not brec:
        raise KeyError(f"Dissection block not found: {block_key}")

    cfg = idx["config"]
    ann_path = _dissection_geojson_path_for_block(cfg, brec)
    backup_dir = Path(cfg["backup_geojson_dir"]) if cfg["backup_geojson_dir"] else None

    if action == "restore_pipeline_backup":
        if not backup_dir or not (backup_dir / ann_path.name).is_file():
            raise FileNotFoundError(f"No pipeline backup found for {ann_path.name}")
        src_bak = backup_dir / ann_path.name
        _assert_safe_histo_path(src_bak)
        with _ANNOT_SAVE_LOCK:
            ann_path.parent.mkdir(parents=True, exist_ok=True)
            if ann_path.is_file():
                bak_dir = ann_path.parent / ".peek" / "backups"
                bak_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ann_path, bak_dir / f"{ann_path.name}.{int(time.time())}.pre-restore.bak")
            shutil.copy2(src_bak, ann_path)
        invalidate_dissection_cache()
        return get_dissection_block_detail(block_key)

    if not isinstance(items, list):
        raise ValueError("Payload must include an 'items' list")

    pslug = brec["project_slug"]
    wsi_slide = brec["wsi_slide"]
    mpp_x = None
    mpp_y = None
    sx, sy = 0.0, 0.0
    if wsi_slide:
        try:
            src_obj = _SOURCES.get(wsi_slide["path"])
            mpp_x = float(src_obj.props["mpp_x"]) if src_obj.props.get("mpp_x") else None
            mpp_y = float(src_obj.props["mpp_y"]) if src_obj.props.get("mpp_y") else mpp_x
            sx, sy = [float(v) for v in getattr(src_obj, "offset", (0, 0))]
        except Exception:
            pass

    compartments = (
        get_project_annotation_compartments(pslug)
        if pslug != "UNMAPPED"
        else [{"name": "EPITHELIAL", "color": "#3b82f6"}, {"name": "STROMAL", "color": "#10b981"}, {"name": "ROI", "color": "#eab308"}]
    )
    comp_map = {c["name"].upper(): c["color"] for c in compartments}

    with _ANNOT_SAVE_LOCK:
        ann_path.parent.mkdir(parents=True, exist_ok=True)
        kept_non_poly: list[dict[str, Any]] = []
        prev_props_by_id: dict[str, dict[str, Any]] = {}
        if ann_path.is_file():
            try:
                old_doc = _loads_json(ann_path.read_bytes())
            except Exception as exc:
                raise ValueError(f"Existing dissection GeoJSON is unreadable: {exc}") from exc
            for f in _iter_geojson_features(old_doc):
                gt = (f.get("geometry") or {}).get("type")
                if gt not in ("Polygon", "MultiPolygon"):
                    kept_non_poly.append(f if "type" in f else {"type": "Feature", "properties": {}, **f})
                elif f.get("id") is not None and isinstance(f.get("properties"), dict):
                    prev_props_by_id[str(f.get("id"))] = dict(f["properties"])
            ap_str = str(ann_path)
            if ap_str not in _BACKED_UP_FILES:
                bak_dir = ann_path.parent / ".peek" / "backups"
                bak_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ann_path, bak_dir / f"{ann_path.name}.{int(time.time())}.bak")
                _BACKED_UP_FILES.add(ap_str)

        features: list[dict[str, Any]] = []
        for idx_i, it in enumerate(items, start=1):
            if not isinstance(it, dict):
                continue
            polys_local = _clean_roi_polys(it.get("polys") or [], 0.0, 0.0, sign=1.0)
            if not polys_local:
                continue
            area_px2 = _polygon_area_px2(polys_local)
            if area_px2 <= 0:
                continue
            polys_disk = _clean_roi_polys(polys_local, sx, sy, sign=1.0)
            comp = _normalize_dissection_compartment(str(it.get("compartment") or compartments[0]["name"]), pslug)
            raw_col = str(it.get("color") or comp_map.get(comp.upper()) or _compartment_hex(comp, idx_i))
            rgb = _rgb_tuple(raw_col) or (59, 130, 246)
            feat_id = str(it.get("id") or uuid.uuid4())
            sample_id = str(it.get("sample_id") or "").strip()
            tier = str(it.get("confidence_tier") or "MANUAL").strip().upper()
            roi_name = str(it.get("name") or "").strip() or sample_id or f"{comp} #{idx_i}"
            if tier == "VERIFIED":
                roi_name = re.sub(r"\s*\[REVIEW\]\s*", " ", roi_name, flags=re.IGNORECASE).strip()

            area_um2 = round(area_px2 * mpp_x * mpp_y, 1) if (mpp_x and mpp_y) else None
            geom = (
                {"type": "Polygon", "coordinates": polys_disk[0]}
                if len(polys_disk) == 1
                else {"type": "MultiPolygon", "coordinates": polys_disk}
            )

            props: dict[str, Any] = dict(prev_props_by_id.get(feat_id) or {})
            props["objectType"] = "annotation"
            props["name"] = roi_name
            props["classification"] = {
                "name": comp,
                "color": [int(rgb[0]), int(rgb[1]), int(rgb[2])],
            }
            prev_meas = dict(props.get("measurements")) if isinstance(props.get("measurements"), dict) else {}
            if area_um2 is not None:
                prev_meas["area_wsi_um2"] = area_um2
                prev_meas["area_um2"] = area_um2
            if prev_meas:
                props["measurements"] = prev_meas

            prev_meta = dict(props.get("metadata")) if isinstance(props.get("metadata"), dict) else {}
            prev_meta["block_id"] = brec["block_id"]
            if sample_id:
                prev_meta["sample_id"] = sample_id
            prev_meta["resolved_compartment"] = comp
            prev_meta["confidence_tier"] = tier
            if tier in ("VERIFIED", "MANUAL"):
                prev_meta["review_flags"] = []
            props["metadata"] = prev_meta

            features.append(
                {
                    "type": "Feature",
                    "id": feat_id,
                    "geometry": geom,
                    "properties": props,
                }
            )

        features.extend(kept_non_poly)
        doc_out = {"type": "FeatureCollection", "features": features}
        tmp_path = ann_path.with_suffix(f".geojson.{os.getpid()}.tmp")
        tmp_path.write_text(json.dumps(doc_out, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, ann_path)

    brec["geojson_path"] = str(ann_path)
    invalidate_dissection_cache()
    return get_dissection_block_detail(block_key)


def _resolve_subpath_strict(base_dir_str: str, rel_path: str) -> Path:
    if not base_dir_str:
        raise FileNotFoundError("Media folder is not configured")
    base = _assert_safe_histo_path(Path(base_dir_str))
    clean_rel = _strip_mapped_prefix(rel_path)
    target = (base / clean_rel).resolve(strict=False)
    if target != base and base not in target.parents:
        raise PermissionError("Path escapes configured media directory")
    _assert_safe_histo_path(target)
    if not target.is_file():
        raise FileNotFoundError(f"Image not found: {clean_rel}")
    return target


def render_dissection_mapped_image_jpeg(rel_path: str, max_dim: int = 1500) -> bytes:
    if Image is None:
        raise RuntimeError("Pillow is required to decode LMD capture images")
    cfg = get_dissection_workspace_config()
    target = _resolve_subpath_strict(cfg["mapped_images_dir"], rel_path)
    md = max(256, min(3600, int(max_dim or 1500)))
    st = target.stat()
    ck = (str(target), st.st_mtime_ns, md)
    with _MAPPED_IMG_LOCK:
        if ck in _MAPPED_IMG_CACHE:
            _MAPPED_IMG_CACHE.move_to_end(ck)
            return _MAPPED_IMG_CACHE[ck]

    with Image.open(target) as im:
        rgb = im.convert("RGB")
        if max(rgb.width, rgb.height) > md:
            rgb.thumbnail((md, md), Image.BILINEAR)
        jpg = encode_jpeg(rgb, quality=85)

    with _MAPPED_IMG_LOCK:
        _MAPPED_IMG_CACHE[ck] = jpg
        while len(_MAPPED_IMG_CACHE) > 192:
            _MAPPED_IMG_CACHE.popitem(last=False)
    return jpg


def read_dissection_qc_image_bytes(rel_path: str) -> bytes:
    cfg = get_dissection_workspace_config()
    target = _resolve_subpath_strict(cfg["qc_overlays_dir"], rel_path)
    return target.read_bytes()
