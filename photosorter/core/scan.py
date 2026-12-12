"""Scanning: turn a folder of photos and videos into FileRecords plus previews.

Originals are only ever read. Every per-file failure is stored on the record
and the scan carries on; one bad file must never abort a 100,000 file run.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import imagehash
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from photosorter import platform as plat
from photosorter.config import Paths, read_json, write_json
from photosorter.core.apply import check_destination  # apply imports no scanning, so this cannot cycle
from photosorter.core.peek import PREVIEW_BYTES_PER_FILE
from photosorter.models import IMAGE_EXTS, VIDEO_EXTS, FileRecord, ProgressFn

register_heif_opener()  # HEIC is required, never optional: it must preview or show an error

_THUMB_PX, _MINI_PX = 256, 72
_SORTED_SUFFIX = " (sorted)"
_SUPPLEMENTAL = "supplemental-metadata"
_NUMBERED = re.compile(r"^(.*)\((\d+)\)(\.[^.]*)$")
_BAD_FILE = "This file could not be opened. It may be damaged or in a format we do not support."
_BEIGE, _GREY = (222, 205, 175), (160, 160, 160)


#: True whichever folder sits inside the other, which is why it names neither as the one at fault.
ROOT_AND_SOURCE_OVERLAP = (
    "Your photos folder and the app's own folder must be separate, and neither can sit inside the other, "
    "so the previews the app writes are never read back as photos. Please point --root at a folder "
    "somewhere else."
)


def check_source(source: Path, paths: Paths) -> None:
    """Refuse a folder that cannot be scanned, before anything is written. Both messages are the user's.

    The overlap check is not optional politeness: the previews a scan writes under the app's own root
    would be walked as photos by the next scan.
    """
    if not source.is_dir():
        raise ValueError(f'"{source}" is not a folder we can open. Please choose a folder that exists.')
    try:
        check_destination(source, paths.root)
    except ValueError:
        raise ValueError(ROOT_AND_SOURCE_OVERLAP) from None


def read_inventory(paths: Paths) -> list[FileRecord]:
    """The records the last scan wrote. Raises when there has not been one."""
    data = read_json(paths.inventory_file)
    if not isinstance(data, list):
        raise ValueError(
            'Nothing has been scanned yet. Run the scan first: python -m photosorter scan "<your photos folder>"'
        )
    return [FileRecord.from_dict(d) for d in data]


def scanned_source(paths: Paths) -> Path:
    """The folder the user actually scanned. The destination is checked against this, never a subfolder."""
    saved = read_json(paths.source_file)
    if not isinstance(saved, dict) or not saved.get("path"):
        raise ValueError(
            "We do not know which folder was scanned. Run the scan first: "
            'python -m photosorter scan "<your photos folder>"'
        )
    return Path(saved["path"])


def scan_is_current(paths: Paths, source: Path, limit: int) -> bool:
    """True when the inventory on disk already answers this request, so the scan can be skipped.

    `limit` is part of the question: a different limit is a different random sample, so a different
    inventory. One rule, so the CLI's `sort` and the dashboard's never disagree about what needs rescanning.
    """
    saved = read_json(paths.source_file)
    return (
        isinstance(saved, dict)
        and saved.get("path") == str(source)
        and saved.get("limit", 0) == limit
        and paths.inventory_file.exists()
    )


def scan_skipped_summary(records: list[FileRecord]) -> str:
    """What to say when `scan_is_current` let the scan be skipped and the inventory was read instead."""
    return f"{len(records)} files were already looked at, so that step is skipped."


def scan_summary(records: list[FileRecord]) -> list[str]:
    """What a finished scan has to say, one sentence per line, for stdout or for the job log."""
    photos = sum(1 for r in records if r.kind == "photo")
    lines = [f"{len(records)} files: {photos} photos and {len(records) - photos} videos."]
    unreadable = sum(1 for r in records if r.error)
    if unreadable:
        lines.append(f"{unreadable} of them could not be opened. They are kept and put aside for you to look at.")
    return lines


def find_files(source: Path, limit: int = 0) -> list[Path]:
    """Photos and videos under `source`, sorted. `limit` takes a reproducible random sample."""
    found: list[Path] = []
    for root, dirs, names in os.walk(source):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not d.endswith(_SORTED_SUFFIX)]
        for n in names:
            if not n.startswith("._") and Path(n).suffix.lower() in IMAGE_EXTS | VIDEO_EXTS:
                found.append(Path(root) / n)
    found.sort()
    if limit and limit < len(found):
        found = sorted(random.Random(0).sample(found, limit))
    return found


def find_sidecar(path: Path) -> Path | None:
    """Google Takeout metadata: NAME.json, or NAME.supplemental-metadata.json (often truncated).

    A numbered copy IMG_1(1).JPG pairs only with a sidecar carrying the same (1).
    """
    tries = [(path.name, "")]
    m = _NUMBERED.match(path.name)
    if m:
        tries.insert(0, (m.group(1) + m.group(3), f"({m.group(2)})"))
    for base, num in tries:
        for cut in range(len(_SUPPLEMENTAL), -1, -1):
            mid = "." + _SUPPLEMENTAL[:cut] if cut else ""
            cand = path.with_name(f"{base}{mid}{num}.json")
            if cand.is_file():
                return cand
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(plat.long_path(path), "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _save_previews(im: Image.Image, paths: Paths, rec_id: int) -> Image.Image:
    thumb = ImageOps.fit(im.convert("RGB"), (_THUMB_PX, _THUMB_PX))
    thumb.save(paths.thumbs / f"{rec_id}.jpg", quality=80)
    thumb.resize((_MINI_PX, _MINI_PX)).save(paths.mini / f"{rec_id}.jpg", quality=72)
    return thumb


def _placeholder(paths: Paths, rec_id: int, colour: tuple[int, int, int]) -> None:
    _save_previews(Image.new("RGB", (_THUMB_PX, _THUMB_PX), colour), paths, rec_id)


def _probe_video(path: Path, paths: Paths, rec: FileRecord) -> Image.Image | None:
    """Fill dimensions, duration and a preview from ffmpeg. Returns the preview, or None for a grey placeholder."""
    ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
    if not (ffprobe and ffmpeg):
        _placeholder(paths, rec.id, _GREY)
        return None
    out = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, check=True, timeout=60,
    ).stdout
    info = json.loads(out)
    stream = next(s for s in info["streams"] if s.get("codec_type") == "video")
    rec.w, rec.h = int(stream["width"]), int(stream["height"])
    rec.duration = float(info.get("format", {}).get("duration") or stream.get("duration") or 0)
    rotate = int(stream.get("tags", {}).get("rotate", 0) or 0)
    for side in stream.get("side_data_list", []):
        rotate = int(side.get("rotation", rotate))
    if abs(rotate) % 180 == 90:
        rec.w, rec.h = rec.h, rec.w
    at = "1" if rec.duration >= 2 else "0"
    frame = subprocess.run(
        [ffmpeg, "-v", "error", "-ss", at, "-i", str(path), "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
        capture_output=True, check=True, timeout=60,
    ).stdout
    with Image.open(io.BytesIO(frame)) as im:  # ffmpeg autorotates, so no manual turn is needed
        return _save_previews(im, paths, rec.id)


def _read_sidecar(path: Path, rec: FileRecord) -> None:
    """Takeout taken-time and GPS; a missing or malformed sidecar is simply ignored."""
    try:
        side = find_sidecar(path)
        if side is None:
            return
        with open(plat.long_path(side), encoding="utf-8") as f:
            data = json.load(f)
        rec.taken = int(data["photoTakenTime"]["timestamp"])
        geo = data.get("geoData") or {}
        lat, lon = float(geo["latitude"]), float(geo["longitude"])
        if lat or lon:  # Takeout writes 0,0 for "no location"
            rec.geo = (lat, lon)
    except Exception:  # noqa: BLE001
        pass


def _process(rec_id: int, path: Path, paths: Paths, cancel: threading.Event | None) -> FileRecord | None:
    if cancel is not None and cancel.is_set():
        return None
    ext = path.suffix.lower()
    # sha256 stays "" (unknown, which dedupe handles) unless we really hashed the file.
    rec = FileRecord(id=rec_id, path=path, name=path.name, ext=ext,
                     kind="video" if ext in VIDEO_EXTS else "photo", bytes=0, sha256="")
    try:
        rec.bytes = plat.long_path(path).stat().st_size
        rec.sha256 = _sha256(path)
        if rec.kind == "video":
            thumb = _probe_video(plat.long_path(path), paths, rec)
            if thumb is not None:  # a placeholder would hash identically for every video
                rec.phash = str(imagehash.phash(thumb))
        else:
            with Image.open(plat.long_path(path)) as im:
                # full size from the header: draft() below makes the decoded image smaller
                rec.w, rec.h = im.size
                if im.getexif().get(0x0112) in (5, 6, 7, 8):
                    rec.w, rec.h = rec.h, rec.w
                im.draft("RGB", (512, 512))  # JPEG only: decode at 1/2..1/8 scale; a no-op for other formats
                im = ImageOps.exif_transpose(im)
                thumb = _save_previews(im, paths, rec_id)
            rec.phash = str(imagehash.phash(thumb))  # default hash_size=8: exactly 16 hex chars
    except Exception:  # noqa: BLE001 - recorded on the record, never re-raised
        rec.error = _BAD_FILE
        rec.phash = None
        try:
            _placeholder(paths, rec_id, _BEIGE)
        except Exception:  # noqa: BLE001 - even a failed placeholder (disk full) must not abort the scan
            pass
    else:
        _read_sidecar(path, rec)
    return rec


def _rekey_targets(paths: Paths) -> dict[str, Path]:
    return {"overrides": paths.overrides_file, "jev": paths.jev_file}


def remember_ids(paths: Paths) -> None:
    """Before a rescan, note which photo each old id was, so hand moves and Jev answers can follow it.

    `pending` names the files still on old ids, so a re-key that stops half-way never re-applies the map.
    """
    if paths.rekey_file.exists():  # an earlier scan was stopped before re-keying; its map is still the right one
        return
    pending = [name for name, f in _rekey_targets(paths).items() if f.exists()]
    if not pending:
        return
    old = read_json(paths.inventory_file)
    if not isinstance(old, list):
        return
    write_json(paths.rekey_file, {"map": {str(d["id"]): d["sha256"] for d in old if d.get("sha256")},
                                  "pending": pending})


def rekey_by_sha(paths: Paths, new_records: list[FileRecord]) -> None:
    """Move overrides.json and jev.json from old ids to new ids by file content. Unmatched entries are dropped.

    A file that could not be read (locked) or written stays in `pending` for the next scan, and the first such
    error is re-raised once the other files are done, so the scan stops before anything uses the old ids.
    """
    if not paths.rekey_file.exists():
        return
    saved = read_json(paths.rekey_file)
    if isinstance(saved, dict) and "map" not in saved:  # flat {id: sha} from an earlier commit of this branch
        saved = {"map": saved, "pending": ["overrides", "jev"]}
    if not isinstance(saved, dict) or not isinstance(saved.get("map"), dict):
        paths.rekey_file.unlink(missing_ok=True)  # damaged: drop it so the next scan can write a fresh one
        return
    old_sha, targets = saved["map"], _rekey_targets(paths)
    pending = [n for n in saved.get("pending", []) if n in targets]
    new_ids: dict[str, list[int]] = {}
    for r in new_records:
        if r.sha256:
            new_ids.setdefault(r.sha256, []).append(r.id)
    error: OSError | None = None
    for name in list(pending):
        f = targets[name]
        try:
            old = read_json(f, strict=True)
        except OSError as e:  # locked for now: stays pending, and the scan stops so apply never reads old ids
            error = error or e
            continue
        except ValueError:
            old = None  # a damaged file is left exactly as it is
        if isinstance(old, dict):
            try:
                write_json(f, {str(i): v for k, v in old.items() for i in new_ids.get(old_sha.get(k, ""), [])})
            except OSError as e:
                error = error or e
                continue
        pending.remove(name)
        if pending:  # recorded at once, so a failure on the next file cannot re-apply the map to this one
            write_json(paths.rekey_file, {"map": old_sha, "pending": pending})
    if not pending:
        paths.rekey_file.unlink(missing_ok=True)
    if error is not None:
        raise error


def _remove(path: Path) -> None:
    """Delete `path`, waiting out a reader: Windows refuses while the dashboard or an antivirus has it open."""
    for _ in range(50):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(0.1)
    path.unlink(missing_ok=True)


def scan_folder(
    source: Path,
    paths: Paths,
    limit: int = 0,
    on_progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
) -> list[FileRecord]:
    """Scan `source` and write inventory, slim index and source.json (not on cancel, which returns the partial list)."""
    remember_ids(paths)
    files = find_files(source, limit)
    paths.data.mkdir(parents=True, exist_ok=True)
    needed = len(files) * PREVIEW_BYTES_PER_FILE
    free = plat.free_space_bytes(paths.data)
    if free < needed:
        raise ValueError(
            f"There is not enough free space for the previews: about {needed // 1_000_000} MB is needed "
            f"but only {free // 1_000_000} MB is free. Please free up some space and try again."
        )
    # The previews are about to go, so the old inventory must go first: if this scan dies half-way, the next
    # run must not take a stale inventory for a finished one and label files whose previews are gone.
    for stale in (paths.inventory_file, paths.slim_file, paths.source_file):
        _remove(stale)
    for d in (paths.thumbs, paths.mini):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)

    total, done, last_t, last_n = len(files), 0, 0.0, 0
    records: list[FileRecord] = []
    with ThreadPoolExecutor(8) as pool:
        futures = [pool.submit(_process, i, p, paths, cancel) for i, p in enumerate(files)]
        for fut in as_completed(futures):
            rec = fut.result()
            if rec is not None:
                records.append(rec)
            done += 1
            now = time.monotonic()
            if on_progress and (done == total or (now - last_t >= 0.1 and done - last_n >= total * 0.005)):
                on_progress(done, total)
                last_t, last_n = now, done
    if not files and on_progress:
        on_progress(0, 0)
    records.sort(key=lambda r: r.id)
    if cancel is not None and cancel.is_set():
        return records  # the old inventory was already removed above, with the previews it described
    write_json(paths.inventory_file, [r.to_dict() for r in records])
    write_json(paths.slim_file, [r.slim() for r in records])
    rekey_by_sha(paths, records)
    # `limit` is stored so a later run can tell whether this inventory covers the request.
    write_json(paths.source_file, {"path": str(source), "count": len(records), "limit": limit})
    return records
