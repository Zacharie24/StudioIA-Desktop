from pathlib import Path
from io import BytesIO

from PIL import Image, ImageDraw

from modules.thumbnail.ai_assets import (
    _remove_magenta,
    composite_elements,
    copy_assets_to_package,
    generate_thumbnail_assets,
    prompt_for_element,
)
from modules.thumbnail.photocraft import create_project
from modules.thumbnail.unified_thumbnail import creer_thumbnail


def test_magenta_matte_becomes_transparent_and_keeps_subject():
    image = Image.new("RGB", (100, 100), (255, 0, 255))
    ImageDraw.Draw(image).ellipse((30, 25, 70, 75), fill=(210, 140, 55))
    result = _remove_magenta(image)
    assert result.mode == "RGBA"
    assert result.getchannel("A").getextrema()[0] == 0
    assert result.getchannel("A").getextrema()[1] == 255
    assert result.size[0] < 100 and result.size[1] < 100


def test_prompt_elements_are_distinct_and_tagged():
    first, first_tags = prompt_for_element("Prière du soir", "", "priere", 1)
    second, second_tags = prompt_for_element("Prière du soir", "", "priere", 2)
    assert first != second
    assert "no text" in first
    assert "prayer" in first_tags and "quiet" in second_tags


def test_photo_craft_package_contains_editable_png_layers(tmp_path: Path):
    ai_dir = tmp_path / "assets"
    ai_dir.mkdir()
    layer_paths = []
    for index, color in enumerate(((220, 140, 50, 220), (80, 130, 200, 190)), 1):
        source = ai_dir / f"part_{index}.png"
        Image.new("RGBA", (40, 50), color).save(source)
        layer_paths.append({"cutout": str(source), "keywords": [f"detail-{index}"]})

    package = tmp_path / "thumbnail" / "photocraft"
    copied = copy_assets_to_package(layer_paths, package)
    preview = tmp_path / "thumbnail" / "thumbnail.png"
    Image.new("RGB", (1280, 720), (20, 20, 30)).save(preview)
    result = create_project(
        tmp_path, width=1280, height=720, title="Prière du soir", subtitle="Paix",
        cta="Écouter", channel="Prière", template_key="prayer_candle_editorial",
        background=None, preview=preview, metadata={}, image_layers=copied,
    )
    svg = Path(result["svg"]).read_text(encoding="utf-8")
    manifest = Path(result["manifest"]).read_text(encoding="utf-8")
    assert "AI_VISUAL_1" in svg and "AI_VISUAL_2" in svg
    assert '"AI_VISUAL_1"' in manifest and '"AI_VISUAL_2"' in manifest
    assert (package / "visual_01.png").is_file()
    assert (package / "visual_02.png").is_file()


def test_composite_keeps_canvas_dimensions(tmp_path: Path):
    overlay = tmp_path / "overlay.png"
    Image.new("RGBA", (100, 100), (230, 160, 70, 190)).save(overlay)
    result = composite_elements(Image.new("RGBA", (400, 240), (10, 12, 18, 255)),
                               [{"cutout": str(overlay)}], "long_video")
    assert result.size == (400, 240)
    assert result.getpixel((0, 0)) == (10, 12, 18, 255)


def test_public_hf_assets_are_cached_and_keyword_indexed(tmp_path: Path, monkeypatch):
    import core.paths
    import modules.hf_direct

    source = Image.new("RGB", (96, 96), (255, 0, 255))
    ImageDraw.Draw(source).ellipse((26, 20, 72, 78), fill=(210, 150, 80))
    buffer = BytesIO()
    source.save(buffer, format="PNG")

    class FakeHF:
        api_key = ""
        calls = 0

        def generate_image(self, prompt, **kwargs):
            self.calls += 1
            return buffer.getvalue()

    fake = FakeHF()
    monkeypatch.setattr(core.paths, "lire_config", lambda: {
        "huggingface": {"image_route": "public", "public_image_space_url": "https://public.example"}
    })
    monkeypatch.setattr(modules.hf_direct, "get_hf_api", lambda: fake)
    assets = generate_thumbnail_assets(tmp_path, subject="Prière du soir", context="Paix",
                                       content_type="priere", language="fr", max_assets=2)
    assert len(assets) == 2
    assert fake.calls == 2
    assert all(Path(asset["cutout"]).is_file() for asset in assets)
    manifest = (tmp_path / "thumbnail" / "ai_assets" / "manifest.json").read_text(encoding="utf-8")
    assert "prayer" in manifest and "Prière du soir" in manifest


def test_thumbnail_pipeline_completes_when_hf_image_model_is_unconfigured(tmp_path: Path, monkeypatch):
    import core.paths
    monkeypatch.setattr(core.paths, "lire_config", lambda: {"huggingface": {"image_model": ""}})
    result = creer_thumbnail(tmp_path, {
        "sujet": "Prière pour dormir en paix",
        "titre_video": "Prière pour dormir en paix",
        "langue": "fr",
        "type_contenu": "priere",
        "thumbnail_text": {"titre": "Prière pour dormir en paix", "verset": "Psaume 4:9", "cta": "Écouter maintenant"},
    }, content_type="long_video", style_key="14")
    assert Path(result["png"]).is_file()
    assert Path(result["meta_json"]).is_file()
    assert result["ai_assets"] == []

