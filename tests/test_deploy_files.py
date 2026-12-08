from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_compose_project_name_fixed_so_volume_survives_folder_rename():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert text.splitlines()[0].strip() == "name: commute-mate"
