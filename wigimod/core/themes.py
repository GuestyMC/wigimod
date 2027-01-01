"""Data-only community themes: validation, storage, import/export, apply.

A theme is a folder or .zip containing ``theme.json`` plus optional PNG/JPG/
SVG assets.  It is strictly data: scripts, QML, Python and unknown file types
are rejected, as are symlinks, path traversal, remote URLs inside SVGs,
oversized files/images and malformed manifests.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
FORMAT_VERSION = 1

MAX_ENTRIES = 64
MAX_JSON_BYTES = 64 * 1024
MAX_ASSET_BYTES = 1536 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_SVG_BYTES = 256 * 1024
MAX_IMAGE_DIM = 2048
MAX_IMAGE_PIXELS = 2_500_000
MAX_DEPTH = 4

ALLOWED_ASSET_EXTS = {".png", ".jpg", ".jpeg", ".svg"}
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_VERSION_RE = re.compile(r"^\d+\.\d+(\.\d+)?([-+][0-9A-Za-z.-]+)?$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

_ALLOWED_TOP = {
    "format", "name", "author", "version", "accent", "tile_colors",
    "background_color", "background", "wallpaper", "tile_opacity",
    "header_size", "font_weight", "glyphs", "description",
}
_FONT_WEIGHTS = ("light", "semilight", "regular")


class ThemeError(ValueError):
    """Clear validation / import / apply error for the control panel."""


@dataclass
class Theme:
    id: str
    name: str
    author: str
    version: str
    format: int
    accent: str
    tile_colors: dict[str, str] = field(default_factory=dict)
    background_color: str = "#000000"
    wallpaper: str | None = None
    tile_opacity: float = 1.0
    header_size: int = 78
    font_weight: str = "light"
    glyphs: dict[str, str] = field(default_factory=dict)
    description: str = ""
    builtin: bool = False
    path: str = ""

    def to_dict(self) -> dict:
        d = {
            "format": self.format,
            "name": self.name,
            "author": self.author,
            "version": self.version,
            "accent": self.accent,
            "tile_colors": dict(self.tile_colors),
            "background_color": self.background_color,
            "tile_opacity": self.tile_opacity,
            "header_size": self.header_size,
            "font_weight": self.font_weight,
            "glyphs": dict(self.glyphs),
        }
        if self.description:
            d["description"] = self.description
        if self.wallpaper:
            d["wallpaper"] = self.wallpaper
        return d


def _err(msg: str) -> ThemeError:
    return ThemeError(msg)


def _safe_relpath(name: str, what: str = "path") -> str:
    if not isinstance(name, str) or not name.strip():
        raise _err(f"{what} is empty")
    if "\\" in name or "\x00" in name:
        raise _err(f"{what} contains invalid characters: {name!r}")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise _err(f"{what} must be relative: {name!r}")
    parts = PurePosixPath(name).parts
    if not parts or len(parts) > MAX_DEPTH:
        raise _err(f"{what} is too deep: {name!r}")
    for part in parts:
        if part in ("", ".", ".."):
            raise _err(f"{what} contains path traversal: {name!r}")
        if not _PART_RE.match(part):
            raise _err(f"{what} contains an unsafe name: {name!r}")
    return "/".join(parts)


def _validate_svg(data: bytes, where: str) -> None:
    if len(data) > MAX_SVG_BYTES:
        raise _err(f"{where}: SVG is too large (max {MAX_SVG_BYTES // 1024} KB)")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _err(f"{where}: SVG is not valid UTF-8") from None
    low = text.lower()
    for bad in ("<!doctype", "<!entity", "<script", "javascript:", "<?xml-stylesheet"):
        if bad in low:
            raise _err(f"{where}: SVG contains forbidden content ({bad})")
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except Exception as exc:
        raise _err(f"{where}: invalid SVG XML ({exc})") from None
    if not str(root.tag).lower().endswith("svg"):
        raise _err(f"{where}: root element is not <svg>")
    allowed_ns = {
        "http://www.w3.org/2000/svg",
        "http://www.w3.org/1999/xlink",
        "http://www.w3.org/XML/1998/namespace",
    }
    bad_tags = {"script", "foreignobject", "iframe", "object", "embed", "image", "audio", "video"}
    for el in root.iter():
        tag = str(el.tag)
        local = tag.split("}", 1)[-1].lower()
        if local in bad_tags:
            raise _err(f"{where}: SVG contains forbidden element <{local}>")
        for k, v in el.attrib.items():
            key = str(k)
            klocal = key.split("}", 1)[-1].lower()
            val = str(v)
            vlow = val.lower()
            if klocal.startswith("on"):
                raise _err(f"{where}: SVG contains event handler attribute {key}")
            if klocal in ("href", "src"):
                if not val.startswith("#"):
                    raise _err(f"{where}: SVG references an external resource ({val[:48]})")
            if key == "xmlns" or key.startswith("xmlns:"):
                if val not in allowed_ns:
                    raise _err(f"{where}: SVG has a disallowed namespace {val}")
                continue
            if re.search(r"(?i)(https?:)?//", val) or "javascript:" in vlow or "data:" in vlow:
                raise _err(f"{where}: SVG contains a remote URL reference")
            if "url(" in vlow:
                if not re.fullmatch(r"\s*url\(\s*#[A-Za-z0-9_.:-]+\s*\)\s*", val, re.I):
                    raise _err(f"{where}: SVG contains an external url() reference")
            if "@import" in vlow:
                raise _err(f"{where}: SVG contains @import")
        if el.text and re.search(r"(?i)https?://", el.text):
            raise _err(f"{where}: SVG text contains a remote URL")


def _validate_image(data: bytes, ext: str, where: str) -> None:
    if len(data) > MAX_ASSET_BYTES:
        raise _err(f"{where}: file is too large (max {MAX_ASSET_BYTES // 1024} KB)")
    if ext == ".svg":
        _validate_svg(data, where)
        return
    try:
        from PIL import Image
    except Exception:
        raise _err(f"{where}: Pillow is required to validate images") from None
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = (im.format or "").upper()
            expected = "PNG" if ext == ".png" else "JPEG"
            if fmt != expected:
                raise _err(f"{where}: content does not match .{ext[1:]} ({fmt or 'unknown'} data)")
            w, h = im.size
            if w <= 0 or h <= 0 or w > MAX_IMAGE_DIM or h > MAX_IMAGE_DIM:
                raise _err(f"{where}: image dimensions {w}x{h} exceed the {MAX_IMAGE_DIM}px limit")
            if w * h > MAX_IMAGE_PIXELS:
                raise _err(f"{where}: image has too many pixels ({w*h:,})")
            im.verify()
    except ThemeError:
        raise
    except Exception as exc:
        raise _err(f"{where}: invalid image ({exc})") from None


def _read_source(path: str | Path) -> tuple[dict, dict[str, bytes], Path]:
    """Return (manifest_raw, files, root) for a folder or .zip; validate paths/sizes."""
    p = Path(path).expanduser()
    if not p.exists():
        raise _err(f"theme source not found: {p}")
    files: dict[str, bytes] = {}
    if p.is_dir():
        if p.is_symlink():
            raise _err("theme folder must not be a symlink")
        entries = 0
        total = 0
        for root, dirs, names in os.walk(p, followlinks=False):
            rootp = Path(root)
            for dname in list(dirs):
                dp = rootp / dname
                if dp.is_symlink():
                    raise _err(f"symlinks are not allowed in themes: {dp.relative_to(p)}")
            for name in names:
                fp = rootp / name
                if fp.is_symlink():
                    raise _err(f"symlinks are not allowed in themes: {fp.relative_to(p)}")
                rel = fp.relative_to(p).as_posix()
                rel = _safe_relpath(rel, "theme file path")
                entries += 1
                if entries > MAX_ENTRIES:
                    raise _err(f"theme has too many files (max {MAX_ENTRIES})")
                if rel != "theme.json":
                    ext = PurePosixPath(rel).suffix.lower()
                    if ext not in ALLOWED_ASSET_EXTS:
                        raise _err(f"unknown file type in theme: {rel}")
                size = fp.stat().st_size
                limit = MAX_JSON_BYTES if rel == "theme.json" else MAX_ASSET_BYTES
                if size > limit:
                    raise _err(f"{rel}: file is too large ({size} bytes; max {limit})")
                total += size
                if total > MAX_TOTAL_BYTES:
                    raise _err(f"theme is too large (max {MAX_TOTAL_BYTES // 1024} KB)")
                data = fp.read_bytes()
                files[rel] = data
        return _parse_manifest_bytes(files, p), files, p
    if p.suffix.lower() != ".zip":
        raise _err("theme must be a folder or a .zip archive")
    total = 0
    entries = 0
    try:
        zf = zipfile.ZipFile(p, "r")
    except Exception as exc:
        raise _err(f"cannot open zip archive: {exc}") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise _err(f"zip has too many entries (max {MAX_ENTRIES})")
        for info in infos:
            if info.is_dir():
                # unsafe directory names still rejected
                _safe_relpath(info.filename.rstrip("/"), "zip entry")
                continue
            if info.flag_bits & 0x1:
                raise _err("encrypted zip entries are not supported")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise _err(f"symlinks are not allowed in themes: {info.filename}")
            rel = _safe_relpath(info.filename, "zip entry")
            entries += 1
            if entries > MAX_ENTRIES:
                raise _err(f"zip has too many files (max {MAX_ENTRIES})")
            limit = MAX_JSON_BYTES if rel == "theme.json" else MAX_ASSET_BYTES
            if info.file_size > limit:
                raise _err(f"{rel}: file is too large ({info.file_size} bytes; max {limit})")
            if info.compress_size and info.file_size > 1024 * 1024 and info.compress_size * 100 < info.file_size:
                raise _err(f"{rel}: suspicious compression ratio")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise _err(f"theme is too large (max {MAX_TOTAL_BYTES // 1024} KB)")
            if rel != "theme.json":
                ext = PurePosixPath(rel).suffix.lower()
                if ext not in ALLOWED_ASSET_EXTS:
                    raise _err(f"unknown file type in theme: {rel}")
            try:
                data = zf.read(info)
            except Exception as exc:
                raise _err(f"cannot read {rel} from zip: {exc}") from None
            files[rel] = data
    return _parse_manifest_bytes(files, p), files, p


def _parse_manifest_bytes(files: dict[str, bytes], root: Path) -> dict:
    raw = files.get("theme.json")
    if raw is None:
        raise _err("theme.json is missing at the archive root")
    if len(raw) > MAX_JSON_BYTES:
        raise _err(f"theme.json is too large (max {MAX_JSON_BYTES // 1024} KB)")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise _err(f"theme.json is not valid JSON ({exc})") from None
    if not isinstance(data, dict):
        raise _err("theme.json must contain a JSON object")
    return data


def _validate_manifest(manifest: dict, files: dict[str, bytes]) -> dict:
    unknown = set(manifest) - _ALLOWED_TOP
    if unknown:
        raise _err(f"unknown field(s) in theme.json: {', '.join(sorted(unknown))}")

    fmt = manifest.get("format")
    if isinstance(fmt, bool) or not isinstance(fmt, int):
        raise _err("theme.json format must be an integer (format version 1)")
    if fmt != FORMAT_VERSION:
        raise _err(f"unsupported theme format version {fmt}; expected {FORMAT_VERSION}")

    def _text(key: str, required: bool = True, maxlen: int = 64) -> str:
        v = manifest.get(key)
        if v is None:
            if required:
                raise _err(f"theme.json is missing required field '{key}'")
            return ""
        if not isinstance(v, str) or not v.strip():
            raise _err(f"theme.json field '{key}' must be a non-empty string")
        if len(v.strip()) > maxlen or "\x00" in v:
            raise _err(f"theme.json field '{key}' is too long")
        return v.strip()

    name = _text("name")
    author = _text("author")
    version = _text("version", maxlen=24)
    if not _VERSION_RE.match(version):
        raise _err("theme.json field 'version' must look like 1.0 or 1.0.0")
    description = ""
    if "description" in manifest:
        if not isinstance(manifest["description"], str):
            raise _err("theme.json field 'description' must be a string")
        description = manifest["description"].strip()[:240]

    accent = manifest.get("accent")
    if not isinstance(accent, str) or not _HEX_RE.match(accent):
        raise _err("theme.json field 'accent' must be a #RRGGBB colour")
    accent = accent.upper()

    bg = manifest.get("background_color", manifest.get("background", "#000000"))
    if not isinstance(bg, str) or not _HEX_RE.match(bg):
        raise _err("theme.json field 'background_color' must be a #RRGGBB colour")
    bg = bg.upper()

    tc_raw = manifest.get("tile_colors", {})
    if not isinstance(tc_raw, dict):
        raise _err("theme.json field 'tile_colors' must be an object")
    if len(tc_raw) > 64:
        raise _err("theme.json has too many tile_colors entries (max 64)")
    tile_colors: dict[str, str] = {}
    for k, v in tc_raw.items():
        if not isinstance(k, str) or not re.match(r"^[a-z0-9][a-z0-9_-]{0,63}$", k):
            raise _err(f"invalid tile_colors key: {k!r}")
        if not isinstance(v, str) or not _HEX_RE.match(v):
            raise _err(f"tile_colors['{k}'] must be a #RRGGBB colour")
        tile_colors[k] = v.upper()

    opacity = manifest.get("tile_opacity", 1.0)
    if isinstance(opacity, bool) or not isinstance(opacity, (int, float)):
        raise _err("theme.json field 'tile_opacity' must be a number")
    opacity = float(opacity)
    if not 0.4 <= opacity <= 1.0:
        raise _err("theme.json field 'tile_opacity' must be between 0.4 and 1.0")

    header = manifest.get("header_size", 78)
    if isinstance(header, bool) or not isinstance(header, int):
        raise _err("theme.json field 'header_size' must be an integer")
    if not 48 <= header <= 120:
        raise _err("theme.json field 'header_size' must be between 48 and 120")

    weight = manifest.get("font_weight", "light")
    if not isinstance(weight, str) or weight.lower() not in _FONT_WEIGHTS:
        raise _err("theme.json field 'font_weight' must be light, semilight or regular")
    weight = weight.lower()

    glyphs_raw = manifest.get("glyphs", {})
    if not isinstance(glyphs_raw, dict):
        raise _err("theme.json field 'glyphs' must be an object")
    if len(glyphs_raw) > 32:
        raise _err("theme.json has too many glyphs (max 32)")
    refs: dict[str, str] = {}
    glyphs: dict[str, str] = {}
    for k, v in glyphs_raw.items():
        if not isinstance(k, str) or not re.match(r"^[a-z0-9][a-z0-9_-]{0,63}$", k):
            raise _err(f"invalid glyph key: {k!r}")
        rel = _safe_relpath(v, f"glyph '{k}' path")
        if PurePosixPath(rel).suffix.lower() not in ALLOWED_ASSET_EXTS:
            raise _err(f"glyph '{k}' must be a PNG, JPG or SVG")
        glyphs[k] = rel
        refs[rel] = f"glyph '{k}'"

    wallpaper = None
    if "wallpaper" in manifest and manifest["wallpaper"] not in (None, ""):
        wallpaper = _safe_relpath(manifest["wallpaper"], "wallpaper path")
        if PurePosixPath(wallpaper).suffix.lower() not in ALLOWED_ASSET_EXTS:
            raise _err("wallpaper must be a PNG, JPG or SVG")
        refs[wallpaper] = "wallpaper"

    # Every referenced asset must exist and be valid; every asset must be referenced.
    for rel, label in refs.items():
        if rel not in files:
            raise _err(f"{label}: missing asset file '{rel}'")
    allowed_assets = {r for r in refs}
    for rel in files:
        if rel == "theme.json":
            continue
        if rel not in allowed_assets:
            raise _err(f"unreferenced or unknown file in theme: {rel}")
        _validate_image(files[rel], PurePosixPath(rel).suffix.lower(), rel)

    return {
        "format": fmt,
        "name": name,
        "author": author,
        "version": version,
        "accent": accent,
        "tile_colors": tile_colors,
        "background_color": bg,
        "wallpaper": wallpaper,
        "tile_opacity": opacity,
        "header_size": header,
        "font_weight": weight,
        "glyphs": glyphs,
        "description": description,
    }


def validate_theme(path: str | Path) -> Theme:
    """Validate a theme folder or zip and return its Theme manifest."""
    manifest, files, root = _read_source(path)
    data = _validate_manifest(manifest, files)
    theme_id = Path(path).stem if Path(path).is_file() else Path(path).name
    return Theme(id=theme_id, builtin=False, path=str(root), **data)


def _files_from_source(path: str | Path) -> tuple[Theme, dict[str, bytes]]:
    manifest, files, root = _read_source(path)
    data = _validate_manifest(manifest, files)
    theme_id = Path(path).stem if Path(path).is_file() else Path(path).name
    return Theme(id=theme_id, builtin=False, path=str(root), **data), files


class ThemeManager:
    def __init__(self, builtin_dir: str | Path | None = None, user_dir: str | Path | None = None) -> None:
        if builtin_dir is None:
            cand = ROOT / "themes"
            if not cand.is_dir():
                cand = Path("/usr/lib/wigimod/themes")
            builtin_dir = cand
        self.builtin_dir = Path(builtin_dir).expanduser()
        if user_dir is None:
            from .paths import themes_dir
            user_dir = themes_dir()
        self.user_dir = Path(user_dir).expanduser()

    # -- listing/loading ---------------------------------------------------
    def _user_dirs(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        try:
            if not self.user_dir.is_dir():
                return out
            for child in sorted(self.user_dir.iterdir()):
                if child.is_dir() and not child.is_symlink() and _SLUG_RE.match(child.name):
                    out[child.name] = child
        except Exception:
            pass
        return out

    def _builtin_dirs(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        try:
            if self.builtin_dir.is_dir():
                for child in sorted(self.builtin_dir.iterdir()):
                    if child.is_dir() and not child.is_symlink() and _SLUG_RE.match(child.name):
                        out[child.name] = child
        except Exception:
            pass
        return out

    def _find_dir(self, theme_id: str) -> tuple[Path | None, bool]:
        if theme_id in self._builtin_dirs():
            return self._builtin_dirs()[theme_id], True
        if theme_id in self._user_dirs():
            return self._user_dirs()[theme_id], False
        return None, False

    def load(self, theme_id: str) -> Theme:
        path, builtin = self._find_dir(theme_id)
        if path is None:
            raise ThemeError(f"theme not found: {theme_id}")
        manifest, files, root = _read_source(path)
        data = _validate_manifest(manifest, files)
        return Theme(id=path.name, builtin=builtin, path=str(root), **data)

    def list_themes(self) -> list[Theme]:
        out: list[Theme] = []
        for tid in sorted(self._builtin_dirs()):
            try:
                out.append(self.load(tid))
            except Exception:
                pass
        for tid in sorted(self._user_dirs()):
            try:
                out.append(self.load(tid))
            except Exception:
                pass
        return out

    def validation_errors(self) -> list[str]:
        errs: list[str] = []
        for tid in sorted(self._user_dirs()):
            try:
                self.load(tid)
            except Exception as exc:
                errs.append(f"{tid}: {exc}")
        return errs

    # -- import / export / duplicate / delete -----------------------------
    def _unique_user_id(self, base: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", str(base or "theme").lower()).strip("-") or "theme"
        slug = slug[:48]
        used = set(self._builtin_dirs()) | set(self._user_dirs())
        if slug not in used:
            return slug
        n = 2
        while f"{slug}-{n}" in used:
            n += 1
        return f"{slug}-{n}"

    def import_theme(self, source: str | Path) -> Theme:
        theme, files = _files_from_source(source)
        existing = {t.name.lower(): t.id for t in self.list_themes()}
        if theme.name.lower() in existing:
            raise ThemeError(f"a theme named '{theme.name}' already exists; delete it or rename this theme")
        tid = self._unique_user_id(theme.name)
        dest = self.user_dir / tid
        self.user_dir.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".import-", dir=str(self.user_dir)))
        try:
            (tmp / "theme.json").write_bytes(files["theme.json"])
            for rel, data in files.items():
                if rel == "theme.json":
                    continue
                target = tmp.joinpath(*PurePosixPath(rel).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            if dest.exists():
                shutil.rmtree(dest)
            tmp.replace(dest)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return self.load(tid)

    def export_theme(self, theme_id: str, dest_zip: str | Path) -> Path:
        path, _builtin = self._find_dir(theme_id)
        if path is None:
            raise ThemeError(f"theme not found: {theme_id}")
        manifest, files, root = _read_source(path)
        data = _validate_manifest(manifest, files)
        dest = Path(dest_zip).expanduser()
        if dest.suffix.lower() != ".zip":
            dest = dest.with_suffix(dest.suffix + ".zip") if dest.suffix else dest.with_suffix(".zip")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("theme.json", json.dumps(data, indent=2) + "\n")
                for rel, blob in files.items():
                    if rel == "theme.json":
                        continue
                    zf.writestr(rel, blob)
            tmp.replace(dest)
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        return dest

    def duplicate_theme(self, theme_id: str, new_name: str | None = None) -> Theme:
        path, _builtin = self._find_dir(theme_id)
        if path is None:
            raise ThemeError(f"theme not found: {theme_id}")
        manifest, files, root = _read_source(path)
        data = _validate_manifest(manifest, files)
        if new_name is None:
            new_name = f"{data['name']} copy"
        new_name = str(new_name).strip()
        if not new_name or len(new_name) > 64:
            raise ThemeError("new theme name must be 1..64 characters")
        if any(t.name.lower() == new_name.lower() for t in self.list_themes()):
            raise ThemeError(f"a theme named '{new_name}' already exists")
        data["name"] = new_name
        tid = self._unique_user_id(new_name)
        dest = self.user_dir / tid
        self.user_dir.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".dup-", dir=str(self.user_dir)))
        try:
            (tmp / "theme.json").write_text(json.dumps(data, indent=2) + "\n")
            for rel, blob in files.items():
                if rel == "theme.json":
                    continue
                target = tmp.joinpath(*PurePosixPath(rel).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blob)
            if dest.exists():
                shutil.rmtree(dest)
            tmp.replace(dest)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return self.load(tid)

    def delete_theme(self, theme_id: str) -> None:
        path, builtin = self._find_dir(theme_id)
        if path is None:
            raise ThemeError(f"theme not found: {theme_id}")
        if builtin:
            raise ThemeError("built-in themes cannot be deleted (duplicate it instead)")
        resolved = path.resolve()
        root = self.user_dir.resolve()
        if root not in resolved.parents:
            raise ThemeError("refusing to delete outside the user themes folder")
        if path.is_symlink():
            raise ThemeError("refusing to delete a symlink")
        shutil.rmtree(path)

    # -- apply to dashboard.json ------------------------------------------
    def apply_theme(self, theme_id: str, config_path: str | Path) -> dict:
        theme = self.load(theme_id)
        path, _builtin = self._find_dir(theme_id)
        assert path is not None
        cfg_path = Path(config_path).expanduser()
        try:
            cfg = json.loads(cfg_path.read_text())
        except Exception as exc:
            raise ThemeError(f"cannot read dashboard.json: {exc}") from None
        old_theme = cfg.get("theme") if isinstance(cfg.get("theme"), dict) else {}
        block = {
            "preset": theme.id,
            "background": theme.background_color,
            "accent": theme.accent,
            "tiles": "colorful" if theme.tile_colors else "accent",
            "tile_colors": dict(theme.tile_colors),
            "tile_opacity": theme.tile_opacity,
            "header_size": theme.header_size,
            "font_weight": theme.font_weight,
        }
        # Preserve independent choices unrelated to the theme file if present.
        if old_theme.get("mode") in ("light", "dark"):
            block["mode"] = old_theme["mode"]
        if theme.wallpaper:
            wp = path.joinpath(*PurePosixPath(theme.wallpaper).parts)
            block["wallpaper"] = str(wp.resolve())
        if theme.glyphs:
            block["glyphs"] = {
                k: str(path.joinpath(*PurePosixPath(rel).parts).resolve())
                for k, rel in theme.glyphs.items()
            }
        cfg["theme"] = block
        tmp = cfg_path.with_suffix(cfg_path.suffix + ".tmp")
        tmp.write_text(json.dumps(cfg, indent=2) + "\n")
        try:
            from .geometry import load_config
            load_config(tmp)
        except Exception as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise ThemeError(f"theme could not be applied: {exc}") from None
        os.replace(tmp, cfg_path)
        return cfg
