"""The asset ledger of one video: what must have a row, writing the rows, and refusing to go on without them.

`needs()` is the single list of everything that ends up in a frame or a sample. Mastering registers it;
the provenance check, the renderer and pre-flight only verify it, so a row removed later stops the video.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from contentos.db import ROOT
from contentos.media.models import SceneManifest
from contentos.media.remotion_cli import REMOTION_DIR
from contentos.media.produce import sfx_cues, source_path
from contentos.pipeline import gazetteer, manifest, thumbnails
from contentos.pipeline.machine import ProvenanceError

MAP_DATA = REMOTION_DIR / "src" / "mapdata"
FONTS = ROOT / "policies" / "fonts.yaml"
FALLBACK_FONT = "Inter"


@dataclass(frozen=True)
class Need:
    role: str
    scene_id: str | None
    title: str
    sha256: str
    object_key: str
    fields: dict = field(default_factory=dict)  # the rest of the asset_provenance row
    content: bytes | None = None  # written to object_key when registered


def file_sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def media_dir(video_id) -> Path:
    return thumbnails.object_dir() / "media" / str(video_id)


def key_of(path: Path) -> str:
    return path.relative_to(thumbnails.object_dir()).as_posix()


@lru_cache(maxsize=1)
def renderer_version() -> str:
    """Changes whenever the drawing code does, so old renders and ledger rows are not reused."""
    digest = hashlib.sha256()
    for path in sorted((REMOTION_DIR / "src").rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(REMOTION_DIR).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


def style_of(bible: dict) -> str:
    """Mirrors styleOf in packages/remotion/src/style.ts."""
    template = bible["visual_template"]
    if template.get("style"):
        return template["style"]
    weights = template.get("composition_weights", {})
    blueprint, atlas = weights.get("AnnotatedIllustration", 0), weights.get("RouteTrace", 0)
    return "plain" if blueprint == atlas else "blueprint" if blueprint > atlas else "atlas"


def _font_file_fc_match(name: str) -> tuple[str, Path] | None:
    """Resolve `name` via fontconfig, matching CSS Regular."""
    found = subprocess.run(["fc-match", "-f", "%{family}\n%{file}", f"{name}:style=Regular"],
                           capture_output=True, text=True, check=True).stdout.split("\n")
    if name.lower() in (f.lower() for f in found[0].split(",")):
        return name, Path(found[1])
    return None


def _windows_font_path(filename: str, fonts_dir: Path) -> Path:
    path = Path(filename)
    return path if path.is_absolute() else fonts_dir / filename


def _windows_registry_font_candidates(
    fam_low: str, hkey, reg_path: str, fonts_dir: Path
) -> tuple[Path | None, Path | None]:
    import winreg

    regular: Path | None = None
    plain: Path | None = None
    try:
        with winreg.OpenKey(hkey, reg_path) as key:
            for i in range(winreg.QueryInfoKey(key)[1]):
                label, filename, _ = winreg.EnumValue(key, i)
                for suffix in (" (TrueType)", " (OpenType)"):
                    if label.endswith(suffix):
                        label = label[: -len(suffix)]
                        break
                low = label.lower()
                path = _windows_font_path(filename, fonts_dir)
                if low == f"{fam_low} regular":
                    regular = path
                elif low == fam_low:
                    plain = path
    except OSError:
        pass
    return regular, plain


def _windows_user_fonts_dir_scan(name: str, user_fonts: Path) -> Path | None:
    if not user_fonts.is_dir():
        return None
    fam_low = name.lower()
    exts = {".ttf", ".otf", ".ttc"}
    plain: Path | None = None
    other_regular: Path | None = None
    for entry in user_fonts.iterdir():
        if not entry.is_file() or entry.suffix.lower() not in exts:
            continue
        stem = entry.stem.lower()
        if stem == f"{fam_low}-regular":
            return entry
        if stem == fam_low:
            plain = entry
        elif stem.startswith(f"{fam_low}-") and "regular" in stem:
            other_regular = entry
    return plain or other_regular


def _font_file_windows(name: str) -> tuple[str, Path] | None:
    """Resolve `name` via HKLM then per-user HKCU / %LOCALAPPDATA%\\Fonts (no fontconfig)."""
    import winreg

    reg_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
    system_fonts = Path(os.environ.get("SystemRoot", os.environ.get("WINDIR", r"C:\Windows"))) / "Fonts"
    user_fonts = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"
    fam_low = name.lower()
    for hkey, fonts_dir in (
        (winreg.HKEY_LOCAL_MACHINE, system_fonts),
        (winreg.HKEY_CURRENT_USER, user_fonts),
    ):
        regular, plain = _windows_registry_font_candidates(fam_low, hkey, reg_path, fonts_dir)
        for path in (regular, plain):
            if path is not None and path.is_file():
                return name, path
    if scanned := _windows_user_fonts_dir_scan(name, user_fonts):
        return name, scanned
    return None


def _font_file(family: str) -> tuple[str, Path]:
    """The installed font the renderer draws `family` with: itself, or the CSS fallback."""
    lookup = _font_file_windows if sys.platform == "win32" else _font_file_fc_match
    for name in (family, FALLBACK_FONT):
        if found := lookup(name):
            return found
    raise ProvenanceError(f"neither {family} nor the fallback font {FALLBACK_FONT} is installed")


def _licensed(licence: dict) -> dict:
    """Bundled third-party files count as verified only with a licence URL and a copy of the licence."""
    receipt = Path(licence["receipt"]) if licence.get("receipt") else None
    if receipt is None or not (ROOT / receipt).is_file():
        return {}
    if receipt.is_absolute():
        copy = thumbnails.object_dir() / "receipts" / f"{file_sha(receipt)}.txt"
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(receipt, copy)
        key = key_of(copy)
    else:
        key = receipt.as_posix()
    return {"license_url": licence["license_url"], "receipt_object_key": key}


def _font_need(family: str) -> Need:
    name, path = _font_file(family)
    licences = yaml.safe_load(FONTS.read_text())
    licence = next((v for prefix, v in licences.items() if name.startswith(prefix)), {})
    return Need("font", None, f"Font: {name} ({path.name})", file_sha(path), str(path),
                {"source_type": "commercial_licensed", "attribution_text": licence.get("attribution", name),
                 **_licensed(licence)})


def map_record() -> dict:
    """packages/remotion/src/mapdata/world.provenance.json as a ledger row, checked against the file."""
    record = json.loads((MAP_DATA / "world.provenance.json").read_text())
    intact = file_sha(MAP_DATA / "world.json") == record["sha256"] and (ROOT / record["receipt_object_key"]).is_file()
    record.pop("source_files", None)
    record["status"] = "verified" if intact else "pending"
    return record


def _map_need(scene_id: str, title: str) -> Need:
    record = map_record()
    fields = {k: record[k] for k in ("source_type", "license_url", "receipt_object_key", "attribution_text")}
    return Need("visual", scene_id, f"{record['title']} ({title})", file_sha(MAP_DATA / "world.json"),
                record["object_key"], fields)


def _gazetteer_need(scene_id: str, title: str) -> Need:
    record = gazetteer.record()
    fields = {k: record[k] for k in ("source_type", "license_url", "receipt_object_key", "attribution_text")}
    return Need("visual", scene_id, f"{record['title']} ({title})", file_sha(gazetteer.PLACES),
                record["object_key"], fields)


def _file_need(role: str, scene_id, title: str, path: Path, fields: dict) -> Need:
    if not path.is_file():
        raise ProvenanceError(f"the file behind '{title}' is missing")
    return Need(role, scene_id, title, file_sha(path), key_of(path), fields)


def _ours(generator_ref: str, **extra) -> dict:
    return {"source_type": "code_rendered", "generator_ref": generator_ref,
            "attribution_text": "Made by ContentOS", **extra}


def voice_fields(audio: Path) -> dict:
    """What made this file, as recorded beside it when it was voiced. Never taken from the current settings,
    which may have changed since. A file of unknown origin cannot be verified.
    """
    record = source_path(audio)
    if not record.is_file():
        return {"source_type": "original_ai_generated", "attribution_text": "Narration of unknown origin"}
    fields = json.loads(record.read_text())
    receipt = fields.get("receipt_object_key")
    if receipt and not (thumbnails.object_dir() / receipt).is_file():
        del fields["receipt_object_key"]
    return fields


def needs(conn, video_id) -> list[Need]:
    cut = manifest.load(conn, video_id)
    bible = conn.execute(
        "SELECT c.bible FROM videos v JOIN show_bible_versions c ON c.id = v.show_bible_version_id "
        "WHERE v.id = %s", (video_id,)).fetchone()["bible"]
    ids = {r["scene_no"]: str(r["id"]) for r in conn.execute(
        "SELECT id, scene_no FROM scenes WHERE video_id = %s AND revision = %s", (video_id, cut["revision"]))}
    style, out = style_of(bible), []
    for scene in cut["scenes"]:
        scene_id, label = ids[scene["scene_no"]], f"scene {scene['scene_no']} {scene['composition_id']}"
        if not scene.get("voice"):
            raise ProvenanceError(f"{label} has no narration")
        audio = thumbnails.object_dir() / scene["voice"]["audio_path"]
        out.append(_file_need("voice", scene_id, f"Narration, {label}", audio, voice_fields(audio)))
        recipe = json.dumps({"composition": scene["composition_id"], "props": scene["props"], "style": style,
                             "renderer": renderer_version()}, sort_keys=True).encode()
        sha = hashlib.sha256(recipe).hexdigest()
        out.append(Need("visual", scene_id, f"Picture, {label}", sha, f"recipes/{sha}.json",
                        _ours(f"packages/remotion@{renderer_version()}:{scene['composition_id']}"), recipe))
        if style == "atlas" or scene["composition_id"] == "RouteTrace":
            out.append(_map_need(scene_id, label))
        if scene["composition_id"] == "RouteTrace":
            out.append(_gazetteer_need(scene_id, label))
    work = media_dir(video_id) / "work"
    synth = "workers/contentos/media/synth.py"
    out.append(_file_need("music", None, "Music bed", work / "bed.wav", _ours(f"{synth}:music_bed")))
    for name in sorted({n for n, _ in sfx_cues(SceneManifest.from_dict(cut))}):
        out.append(_file_need("sfx", None, f"Sound effect: {name}", work / f"{name}.wav", _ours(f"{synth}:sfx")))
    fonts = {bible["typography"]["headline_family"], bible["typography"]["body_family"], "DejaVu Sans"}
    out += {n.sha256: n for n in map(_font_need, sorted(fonts))}.values()
    thumbnail = conn.execute(
        "SELECT a.title, a.sha256, a.object_key FROM packaging_variants p JOIN asset_provenance a "
        "ON a.id = p.thumbnail_asset_id WHERE p.video_id = %s AND p.is_selected", (video_id,)).fetchone()
    if not thumbnail:
        raise ProvenanceError("no thumbnail is selected")
    out.append(Need("thumbnail", None, thumbnail["title"], thumbnail["sha256"], thumbnail["object_key"],
                    _ours(thumbnails.GENERATOR_REF)))
    return out


def _verifiable(fields: dict) -> bool:
    required = {"code_rendered": ("generator_ref",), "cc0_verified": ("license_url", "receipt_object_key"),
                "commercial_licensed": ("license_url", "receipt_object_key"),
                "original_ai_generated": ("ai_provider", "ai_model", "license_url")}
    return all(fields.get(name) for name in required.get(fields["source_type"], ("license_url",)))


def register(conn, video_id, items: list[Need], verified_by: str = "pipeline") -> None:
    """Write missing rows and links. An existing row is never changed: only a person may re-verify one."""
    with conn.transaction():
        for need in items:
            if need.content is not None:
                path = thumbnails.object_dir() / need.object_key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(need.content)
            columns = {**{k: v for k, v in need.fields.items() if v is not None}, "title": need.title,
                       "object_key": need.object_key, "sha256": need.sha256}
            if _verifiable(columns):
                columns |= {"status": "verified", "verified_by": verified_by}
            names = ", ".join(columns)
            conn.execute(
                f"INSERT INTO asset_provenance ({names}{', verified_at' if 'status' in columns else ''}) "
                f"VALUES ({', '.join(['%s'] * len(columns))}{', now()' if 'status' in columns else ''}) "
                "ON CONFLICT (sha256) DO NOTHING", list(columns.values()))
            conn.execute(
                "INSERT INTO video_assets (video_id, asset_id, scene_id, role) "
                "SELECT %s, id, %s, %s FROM asset_provenance WHERE sha256 = %s ON CONFLICT DO NOTHING",
                (video_id, need.scene_id, need.role, need.sha256))


def verify(conn, video_id) -> None:
    faults = []
    for need in needs(conn, video_id):
        row = conn.execute(
            "SELECT a.status = 'verified' AND (a.license_expires_at IS NULL OR a.license_expires_at > now()) AS ok, "
            "a.receipt_object_key FROM video_assets va JOIN asset_provenance a ON a.id = va.asset_id "
            "WHERE va.video_id = %s AND va.role = %s AND va.scene_id IS NOT DISTINCT FROM %s AND a.sha256 = %s",
            (video_id, need.role, need.scene_id, need.sha256)).fetchone()
        receipt = row and row["receipt_object_key"]
        if not row:
            faults.append(f"no ledger row for {need.title}")
        elif not row["ok"]:
            faults.append(f"not verified: {need.title}")
        elif receipt and not ((ROOT / receipt).is_file() or (thumbnails.object_dir() / receipt).is_file()):
            faults.append(f"licence copy missing for {need.title}")
    if faults:
        raise ProvenanceError("; ".join(faults[:5]))
    conn.execute("SELECT assert_provenance(%s)", (video_id,))
