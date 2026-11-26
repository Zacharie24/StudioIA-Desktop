import json

from services.media.credits import append_credits_to_description, write_project_credits


def test_project_credits_are_written_and_added_to_description(tmp_path):
    (tmp_path / "project.json").write_text(json.dumps({
        "media_credits": [{
            "provider": "pixabay",
            "credit": "Video by Ana on Pixabay",
            "source_page": "https://pixabay.example/item",
        }],
        "images_data": {"backgrounds": [{
            "provenance": {
                "provider": "pexels", "credit": "Photo by Leo on Pexels",
                "source_page": "https://pexels.example/item",
            }
        }]},
    }), encoding="utf-8")

    path = write_project_credits(tmp_path)
    assert path and path.is_file()
    content = path.read_text(encoding="utf-8")
    assert "Video by Ana on Pixabay" in content
    description = append_credits_to_description("Description de la vidéo", tmp_path)
    assert "Sources et crédits visuels" in description
    assert "Photo by Leo on Pexels" in description
    assert append_credits_to_description(description, tmp_path) == description

