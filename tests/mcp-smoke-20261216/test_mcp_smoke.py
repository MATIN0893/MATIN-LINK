from pathlib import Path


def test_smoke_project_readme_exists():
    readme = Path(__file__).with_name("README.md")
    assert readme.read_text(encoding="utf-8") == "# mcp-smoke-20261216\n"
