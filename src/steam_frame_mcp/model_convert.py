"""Convert glTF/GLB meshes to Valve SceneGraph .obj + .mtl + .tga.

Uses only the Python standard library, plus Pillow when installed for JPEG
(and as a PNG fallback). Uncompressed 24/32-bit TGA is always written with a
pure-Python encoder.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import zlib
from pathlib import Path
from typing import Any

try:
    from PIL import Image as PILImage
except ImportError:  # pragma: no cover - optional
    PILImage = None

STOCK_SOURCES = frozenset(
    {
        "unit_cube",
        "unit_sphere",
        "unit_cylinder",
        "unit_disk",
        "unit_square",
        "arrow",
        "dock_indicator",
    }
)

GLB_MAGIC = b"glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

COMPONENT_BYTES = {
    5120: 1,  # BYTE
    5121: 1,  # UNSIGNED_BYTE
    5122: 2,  # SHORT
    5123: 2,  # UNSIGNED_SHORT
    5125: 4,  # UNSIGNED_INT
    5126: 4,  # FLOAT
}
COMPONENT_UNPACK = {
    5120: "b",
    5121: "B",
    5122: "h",
    5123: "H",
    5125: "I",
    5126: "f",
}
TYPE_COMPONENTS = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}


class ModelConvertError(ValueError):
    pass


def cache_root() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "steam-frame-mcp" / "models"
    return Path.home() / ".cache" / "steam-frame-mcp" / "models"


def write_tga(path: Path, width: int, height: int, pixels: bytes, channels: int = 4) -> None:
    """Write an uncompressed true-color TGA (24-bit BGR or 32-bit BGRA)."""
    if width < 1 or height < 1:
        raise ModelConvertError("TGA dimensions must be positive")
    if channels not in (3, 4):
        raise ModelConvertError("TGA channels must be 3 or 4")
    expected = width * height * channels
    if len(pixels) < expected:
        raise ModelConvertError("TGA pixel buffer is too small")
    header = bytearray(18)
    header[2] = 2  # uncompressed true-color
    header[12] = width & 0xFF
    header[13] = (width >> 8) & 0xFF
    header[14] = height & 0xFF
    header[15] = (height >> 8) & 0xFF
    header[16] = 8 * channels
    header[17] = 0x20  # origin at top-left
    body = bytearray(width * height * channels)
    src = pixels
    for i in range(width * height):
        o = i * channels
        body[o] = src[o + 2]
        body[o + 1] = src[o + 1]
        body[o + 2] = src[o]
        if channels == 4:
            body[o + 3] = src[o + 3]
    path.write_bytes(bytes(header) + bytes(body))


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data: bytes) -> tuple[int, int, bytes, int]:
    """Decode an 8-bit PNG into packed RGB or RGBA bytes. Returns (w, h, pixels, channels)."""
    if PILImage is not None:
        try:
            image = PILImage.open(__import__("io").BytesIO(data))
            image = image.convert("RGBA")
            return image.width, image.height, image.tobytes(), 4
        except Exception:
            pass
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ModelConvertError("not a PNG image")
    pos = 8
    width = height = 0
    bit_depth = 8
    color_type = 2
    interlace = 0
    idat = bytearray()
    palette: bytes | None = None
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filter, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
        elif tag == b"PLTE":
            palette = chunk
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    if width < 1 or height < 1 or bit_depth != 8 or interlace != 0:
        raise ModelConvertError("unsupported PNG (need 8-bit non-interlaced)")
    raw = zlib.decompress(bytes(idat))
    if color_type == 0:
        ch = 1
    elif color_type == 2:
        ch = 3
    elif color_type == 3:
        ch = 1
    elif color_type == 4:
        ch = 2
    elif color_type == 6:
        ch = 4
    else:
        raise ModelConvertError(f"unsupported PNG color type {color_type}")
    stride = width * ch
    rows: list[bytearray] = []
    offset = 0
    for y in range(height):
        if offset + 1 + stride > len(raw):
            raise ModelConvertError("truncated PNG IDAT")
        ftype = raw[offset]
        scan = bytearray(raw[offset + 1 : offset + 1 + stride])
        offset += 1 + stride
        prev = rows[y - 1] if y else bytearray(stride)
        if ftype == 1:
            for i in range(stride):
                left = scan[i - ch] if i >= ch else 0
                scan[i] = (scan[i] + left) & 255
        elif ftype == 2:
            for i in range(stride):
                scan[i] = (scan[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = scan[i - ch] if i >= ch else 0
                scan[i] = (scan[i] + ((left + prev[i]) // 2)) & 255
        elif ftype == 4:
            for i in range(stride):
                left = scan[i - ch] if i >= ch else 0
                up = prev[i]
                ul = prev[i - ch] if i >= ch else 0
                scan[i] = (scan[i] + _paeth(left, up, ul)) & 255
        elif ftype != 0:
            raise ModelConvertError(f"unsupported PNG filter {ftype}")
        rows.append(scan)
    rgba = bytearray(width * height * 4)
    for y, row in enumerate(rows):
        for x in range(width):
            o = (y * width + x) * 4
            if color_type == 2:
                i = x * 3
                rgba[o : o + 4] = bytes([row[i], row[i + 1], row[i + 2], 255])
            elif color_type == 6:
                i = x * 4
                rgba[o : o + 4] = row[i : i + 4]
            elif color_type == 0:
                g = row[x]
                rgba[o : o + 4] = bytes([g, g, g, 255])
            elif color_type == 4:
                g, a = row[x * 2], row[x * 2 + 1]
                rgba[o : o + 4] = bytes([g, g, g, a])
            elif color_type == 3:
                idx = row[x]
                if not palette or idx * 3 + 2 >= len(palette):
                    rgba[o : o + 4] = bytes([0, 0, 0, 255])
                else:
                    p = idx * 3
                    rgba[o : o + 4] = bytes([palette[p], palette[p + 1], palette[p + 2], 255])
    return width, height, bytes(rgba), 4


def decode_image(data: bytes, mime: str | None = None) -> tuple[int, int, bytes, int]:
    mime = (mime or "").lower()
    if mime in ("image/jpeg", "image/jpg") or data[:2] == b"\xff\xd8":
        if PILImage is None:
            raise ModelConvertError("JPEG textures require Pillow")
        image = PILImage.open(__import__("io").BytesIO(data))
        image = image.convert("RGBA")
        return image.width, image.height, image.tobytes(), 4
    return decode_png(data)


def encode_png_rgb(width: int, height: int, rgb: bytes) -> bytes:
    """Tiny RGB PNG encoder used by tests to build synthetic glTF images."""

    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    raw = b""
    row = width * 3
    for y in range(height):
        raw += b"\x00" + rgb[y * row : (y + 1) * row]
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _pad4(data: bytes, pad: bytes = b" ") -> bytes:
    extra = (4 - (len(data) % 4)) % 4
    return data + pad * extra


def build_glb(doc: dict[str, Any], bin_blob: bytes = b"") -> bytes:
    json_bytes = _pad4(json.dumps(doc, separators=(",", ":")).encode("utf-8"), b" ")
    chunks = struct.pack("<II", len(json_bytes), CHUNK_JSON) + json_bytes
    if bin_blob:
        bin_padded = _pad4(bin_blob, b"\x00")
        chunks += struct.pack("<II", len(bin_padded), CHUNK_BIN) + bin_padded
    header = struct.pack("<4sII", GLB_MAGIC, 2, 12 + len(chunks))
    return header + chunks


def _load_gltf(path: Path) -> tuple[dict[str, Any], bytes]:
    data = path.read_bytes()
    if data[:4] == GLB_MAGIC:
        return _parse_glb(data)
    doc = json.loads(data.decode("utf-8"))
    blob = b""
    buffers = doc.get("buffers") or []
    if buffers:
        uri = str(buffers[0].get("uri") or "")
        if uri.startswith("data:"):
            import base64

            _, b64 = uri.split(",", 1)
            blob = base64.b64decode(b64)
        elif uri:
            blob = (path.parent / uri).read_bytes()
    return doc, blob


def _parse_glb(data: bytes) -> tuple[dict[str, Any], bytes]:
    if len(data) < 12:
        raise ModelConvertError("truncated GLB")
    magic, version, length = struct.unpack("<4sII", data[:12])
    if magic != GLB_MAGIC or version != 2:
        raise ModelConvertError("unsupported GLB header")
    if length > len(data):
        raise ModelConvertError("truncated GLB")
    pos = 12
    json_doc: dict[str, Any] | None = None
    blob = b""
    while pos + 8 <= length:
        chunk_len, chunk_type = struct.unpack("<II", data[pos : pos + 8])
        pos += 8
        chunk = data[pos : pos + chunk_len]
        pos += chunk_len
        if chunk_type == CHUNK_JSON:
            json_doc = json.loads(chunk.decode("utf-8"))
        elif chunk_type == CHUNK_BIN:
            blob = chunk
    if not isinstance(json_doc, dict):
        raise ModelConvertError("GLB missing JSON chunk")
    return json_doc, blob


def _read_accessor(doc: dict[str, Any], blob: bytes, index: int | None) -> list[list[float]]:
    if index is None:
        return []
    accessors = doc.get("accessors") or []
    views = doc.get("bufferViews") or []
    if index < 0 or index >= len(accessors):
        raise ModelConvertError("invalid accessor index")
    acc = accessors[index]
    view_index = acc.get("bufferView")
    if view_index is None:
        return []
    view = views[view_index]
    comp_type = int(acc.get("componentType", 5126))
    type_name = str(acc.get("type", "SCALAR"))
    count = int(acc.get("count", 0))
    ncomp = TYPE_COMPONENTS.get(type_name, 1)
    elem_size = COMPONENT_BYTES[comp_type] * ncomp
    stride = int(view.get("byteStride") or elem_size)
    offset = int(view.get("byteOffset") or 0) + int(acc.get("byteOffset") or 0)
    fmt = "<" + COMPONENT_UNPACK[comp_type] * ncomp
    out: list[list[float]] = []
    for i in range(count):
        start = offset + i * stride
        values = struct.unpack(fmt, blob[start : start + elem_size])
        if comp_type == 5126:
            out.append([float(v) for v in values])
        elif comp_type in (5120, 5122):
            denom = 127.0 if comp_type == 5120 else 32767.0
            out.append([float(v) / denom for v in values])
        else:
            out.append([float(v) for v in values])
    return out


def _read_indices(doc: dict[str, Any], blob: bytes, index: int | None, fallback_count: int) -> list[int]:
    if index is None:
        return list(range(fallback_count))
    values = _read_accessor(doc, blob, index)
    return [int(v[0]) for v in values]


def _triangles(indices: list[int], mode: int) -> list[tuple[int, int, int]]:
    if mode == 4 or mode == 0:  # TRIANGLES
        tris = []
        for i in range(0, len(indices) - 2, 3):
            tris.append((indices[i], indices[i + 1], indices[i + 2]))
        return tris
    if mode == 5:  # TRIANGLE_STRIP
        tris = []
        for i in range(len(indices) - 2):
            a, b, c = indices[i], indices[i + 1], indices[i + 2]
            if i % 2:
                tris.append((b, a, c))
            else:
                tris.append((a, b, c))
        return tris
    if mode == 6:  # TRIANGLE_FAN
        tris = []
        origin = indices[0]
        for i in range(1, len(indices) - 1):
            tris.append((origin, indices[i], indices[i + 1]))
        return tris
    raise ModelConvertError(f"unsupported glTF primitive mode {mode}")


def _cross(a: list[float], b: list[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def _norm(v: list[float]) -> list[float]:
    length = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) ** 0.5
    if length < 1e-12:
        return [0.0, 0.0, 1.0]
    return [v[0] / length, v[1] / length, v[2] / length]


def _base_color(material: dict[str, Any] | None) -> tuple[float, float, float, float]:
    if not material:
        return (0.8, 0.8, 0.8, 1.0)
    pbr = material.get("pbrMetallicRoughness") or {}
    factor = pbr.get("baseColorFactor") or [1, 1, 1, 1]
    while len(factor) < 4:
        factor.append(1.0)
    return (float(factor[0]), float(factor[1]), float(factor[2]), float(factor[3]))


def _load_texture(
    doc: dict[str, Any], blob: bytes, material: dict[str, Any] | None, src_dir: Path
) -> tuple[int, int, bytes, int] | None:
    if not material:
        return None
    pbr = material.get("pbrMetallicRoughness") or {}
    tex = pbr.get("baseColorTexture") or material.get("emissiveTexture")
    if not tex:
        return None
    tex_index = tex.get("index")
    textures = doc.get("textures") or []
    images = doc.get("images") or []
    if tex_index is None or tex_index >= len(textures):
        return None
    image_index = textures[tex_index].get("source")
    if image_index is None or image_index >= len(images):
        return None
    image = images[image_index]
    mime = image.get("mimeType")
    if "bufferView" in image:
        view = (doc.get("bufferViews") or [])[int(image["bufferView"])]
        start = int(view.get("byteOffset") or 0)
        end = start + int(view.get("byteLength") or 0)
        data = blob[start:end]
        return decode_image(data, mime)
    uri = str(image.get("uri") or "")
    if uri.startswith("data:"):
        import base64

        header, b64 = uri.split(",", 1)
        data = base64.b64decode(b64)
        if "image/jpeg" in header:
            mime = "image/jpeg"
        return decode_image(data, mime)
    if uri:
        return decode_image((src_dir / uri).read_bytes(), mime)
    return None


def convert_gltf(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    doc, blob = _load_gltf(src)
    meshes = doc.get("meshes") or []
    materials = doc.get("materials") or []
    if not meshes:
        raise ModelConvertError("glTF has no meshes")

    obj_lines = ["# steam-frame-mcp glTF conversion", "mtllib model.mtl", ""]
    mtl_lines = ["# steam-frame-mcp glTF conversion", ""]
    wrote_tga = False
    v_off = 0
    vt_off = 0
    vn_off = 0
    mat_i = 0

    for mesh in meshes:
        name = str(mesh.get("name") or "mesh")
        obj_lines.append(f"o {name.replace(' ', '_')}")
        for prim in mesh.get("primitives") or []:
            attrs = prim.get("attributes") or {}
            if "POSITION" not in attrs:
                continue
            positions = _read_accessor(doc, blob, attrs.get("POSITION"))
            normals = _read_accessor(doc, blob, attrs.get("NORMAL")) if "NORMAL" in attrs else []
            uvs = _read_accessor(doc, blob, attrs.get("TEXCOORD_0")) if "TEXCOORD_0" in attrs else []
            indices = _read_indices(doc, blob, prim.get("indices"), len(positions))
            tris = _triangles(indices, int(prim.get("mode", 4)))
            mat_index = prim.get("material")
            material = materials[mat_index] if isinstance(mat_index, int) and mat_index < len(materials) else None
            color = _base_color(material)
            tex = _load_texture(doc, blob, material, src.parent)
            mat_name = f"mat{mat_i}"
            mat_i += 1
            mtl_lines.append(f"newmtl {mat_name}")
            mtl_lines.append(f"Kd {color[0]:.6f} {color[1]:.6f} {color[2]:.6f}")
            mtl_lines.append(f"d {color[3]:.6f}")
            mtl_lines.append("illum 1")
            if tex is None:
                px = bytes(
                    [
                        max(0, min(255, int(color[0] * 255))),
                        max(0, min(255, int(color[1] * 255))),
                        max(0, min(255, int(color[2] * 255))),
                        max(0, min(255, int(color[3] * 255))),
                    ]
                )
                tex = (2, 2, px * 4, 4)
            if not wrote_tga:
                write_tga(dest_dir / "model.tga", tex[0], tex[1], tex[2], tex[3])
                wrote_tga = True
            mtl_lines.append("map_Kd model.tga")
            mtl_lines.append("")

            if not normals:
                normals = [[0.0, 0.0, 1.0] for _ in positions]
                for a, b, c in tris:
                    pa, pb, pc = positions[a], positions[b], positions[c]
                    n = _norm(_cross([pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]],
                                    [pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]]))
                    for idx in (a, b, c):
                        normals[idx] = n
            if not uvs:
                uvs = [[0.0, 0.0] for _ in positions]

            for p in positions:
                obj_lines.append(f"v {p[0]:.8f} {p[1]:.8f} {p[2]:.8f}")
            for n in normals:
                nn = n if len(n) >= 3 else [0.0, 0.0, 1.0]
                obj_lines.append(f"vn {nn[0]:.8f} {nn[1]:.8f} {nn[2]:.8f}")
            for t in uvs:
                u = t[0] if t else 0.0
                v = 1.0 - (t[1] if len(t) > 1 else 0.0)
                obj_lines.append(f"vt {u:.8f} {v:.8f}")
            obj_lines.append(f"usemtl {mat_name}")
            for a, b, c in tris:
                ia, ib, ic = a + 1 + v_off, b + 1 + v_off, c + 1 + v_off
                ta, tb, tc = a + 1 + vt_off, b + 1 + vt_off, c + 1 + vt_off
                na, nb, nc = a + 1 + vn_off, b + 1 + vn_off, c + 1 + vn_off
                obj_lines.append(f"f {ia}/{ta}/{na} {ib}/{tb}/{nb} {ic}/{tc}/{nc}")
            v_off += len(positions)
            vt_off += len(uvs)
            vn_off += len(normals)
            obj_lines.append("")

    if not wrote_tga:
        write_tga(dest_dir / "model.tga", 2, 2, bytes([204, 204, 204, 255]) * 4, 4)

    obj_path = dest_dir / "model.obj"
    obj_path.write_text("\n".join(obj_lines) + "\n", encoding="utf-8")
    (dest_dir / "model.mtl").write_text("\n".join(mtl_lines) + "\n", encoding="utf-8")
    return obj_path


def _looks_like_path(source: str) -> bool:
    s = source.strip()
    if s.startswith(("/", "~", ".")):
        return True
    lower = s.lower()
    return lower.endswith((".glb", ".gltf", ".obj")) or "/" in s or "\\" in s


def resolve_model_source(source: str, cache_dir: Path | None = None) -> dict[str, Any]:
    """Return {ok, source, converted, error?} with an absolute .obj path or stock name."""
    raw = (source or "").strip()
    if not raw:
        return {"ok": False, "error": "source is required", "source": "", "converted": False}
    if raw in STOCK_SOURCES or not _looks_like_path(raw):
        return {"ok": True, "source": raw, "converted": False, "stock": True}

    path = Path(os.path.expanduser(raw)).expanduser()
    if path.exists():
        path = path.resolve()
    suffix = path.suffix.lower()
    if raw.startswith("/") or raw.startswith("~"):
        if not path.is_file():
            return {
                "ok": False,
                "error": f"model path does not exist: {path}",
                "source": str(path),
                "converted": False,
            }

    if suffix == ".obj":
        if not path.is_file():
            return {
                "ok": False,
                "error": f"model path does not exist: {path}",
                "source": str(path),
                "converted": False,
            }
        return {"ok": True, "source": str(path), "converted": False, "path": str(path)}

    if suffix not in {".glb", ".gltf"}:
        return {
            "ok": False,
            "error": f"unsupported model source: {raw}",
            "source": raw,
            "converted": False,
        }
    if not path.is_file():
        return {
            "ok": False,
            "error": f"model path does not exist: {path}",
            "source": str(path),
            "converted": False,
        }

    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    dest = (cache_dir or cache_root()) / digest
    obj_path = dest / "model.obj"
    if not obj_path.is_file():
        try:
            obj_path = convert_gltf(path, dest)
        except Exception as exc:
            return {
                "ok": False,
                "error": f"glTF conversion failed: {exc}",
                "source": str(path),
                "converted": False,
            }
    return {
        "ok": True,
        "source": str(obj_path),
        "converted": True,
        "path": str(obj_path),
        "cache_dir": str(dest),
    }
