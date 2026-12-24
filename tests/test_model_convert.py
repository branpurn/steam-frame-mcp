import struct
from pathlib import Path

from steam_frame_mcp.model_convert import (
    STOCK_SOURCES,
    build_glb,
    encode_png_rgb,
    resolve_model_source,
    write_tga,
)


def _triangle_glb(with_texture: bool) -> bytes:
    positions = [
        -0.5,
        0.0,
        0.0,
        0.5,
        0.0,
        0.0,
        0.0,
        0.5,
        0.0,
    ]
    uvs = [0.0, 0.0, 1.0, 0.0, 0.5, 1.0]
    indices = [0, 1, 2]
    pos_bytes = struct.pack("<9f", *positions)
    uv_bytes = struct.pack("<6f", *uvs)
    idx_bytes = struct.pack("<3H", *indices)
    blob = pos_bytes + uv_bytes + idx_bytes
    png = b""
    png_off = 0
    if with_texture:
        png = encode_png_rgb(2, 2, bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255]))
        png_off = len(blob)
        blob += png
    accessors = [
        {
            "bufferView": 0,
            "componentType": 5126,
            "count": 3,
            "type": "VEC3",
            "min": [-0.5, 0.0, 0.0],
            "max": [0.5, 0.5, 0.0],
        },
        {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
        {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"},
    ]
    views = [
        {"buffer": 0, "byteOffset": 0, "byteLength": 36},
        {"buffer": 0, "byteOffset": 36, "byteLength": 24},
        {"buffer": 0, "byteOffset": 60, "byteLength": 6},
    ]
    images = []
    textures = []
    material = {
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.2, 0.6, 1.0, 1.0],
        }
    }
    if with_texture:
        views.append({"buffer": 0, "byteOffset": png_off, "byteLength": len(png)})
        images = [{"bufferView": 3, "mimeType": "image/png"}]
        textures = [{"source": 0}]
        material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "materials": [material],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    if images:
        doc["images"] = images
        doc["textures"] = textures
    return build_glb(doc, blob)


def test_write_tga_header(tmp_path: Path) -> None:
    path = tmp_path / "solid.tga"
    pixels = bytes([10, 20, 30, 255, 40, 50, 60, 255, 70, 80, 90, 255, 1, 2, 3, 255])
    write_tga(path, 2, 2, pixels, 4)
    data = path.read_bytes()
    assert data[2] == 2
    assert data[12] == 2 and data[13] == 0
    assert data[14] == 2 and data[15] == 0
    assert data[16] == 32
    # BGRA: first pixel (10,20,30,255) -> B=30,G=20,R=10,A=255
    assert data[18:22] == bytes([30, 20, 10, 255])


def test_resolve_stock_passthrough() -> None:
    for name in STOCK_SOURCES:
        result = resolve_model_source(name)
        assert result["ok"] is True
        assert result["source"] == name
        assert result["converted"] is False


def test_missing_obj_path(tmp_path: Path) -> None:
    missing = tmp_path / "nope.obj"
    result = resolve_model_source(str(missing))
    assert result["ok"] is False
    assert "does not exist" in result["error"]


def test_existing_obj_passthrough(tmp_path: Path) -> None:
    obj = tmp_path / "mesh.obj"
    obj.write_text("v 0 0 0\n", encoding="utf-8")
    result = resolve_model_source(str(obj))
    assert result["ok"] is True
    assert result["converted"] is False
    assert result["source"] == str(obj.resolve())


def test_convert_glb_triangle(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    glb_path = tmp_path / "tri.glb"
    glb_path.write_bytes(_triangle_glb(with_texture=False))
    result = resolve_model_source(str(glb_path))
    assert result["ok"] is True
    assert result["converted"] is True
    obj = Path(result["source"])
    assert obj.name == "model.obj"
    mtl = obj.with_suffix(".mtl")
    tga = obj.with_name("model.tga")
    assert obj.is_file()
    assert mtl.is_file()
    assert tga.is_file()
    obj_text = obj.read_text(encoding="utf-8")
    assert "v " in obj_text
    assert "f " in obj_text
    assert "mtllib model.mtl" in obj_text
    mtl_text = mtl.read_text(encoding="utf-8")
    assert "newmtl" in mtl_text
    assert "Kd " in mtl_text
    assert "map_Kd model.tga" in mtl_text
    tga_bytes = tga.read_bytes()
    assert tga_bytes[2] == 2
    assert tga_bytes[16] in (24, 32)


def test_convert_glb_with_png_texture(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    glb_path = tmp_path / "tex.glb"
    glb_path.write_bytes(_triangle_glb(with_texture=True))
    result = resolve_model_source(str(glb_path))
    assert result["ok"] is True
    tga = Path(result["source"]).with_name("model.tga")
    data = tga.read_bytes()
    assert data[12] == 2  # width
    assert data[14] == 2  # height
    # first pixel of the synthetic PNG is red (255,0,0) stored BGR
    assert data[18] == 0
    assert data[19] == 0
    assert data[20] == 255
