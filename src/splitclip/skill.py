"""The guide that teaches a coding agent to use splitclip."""

from __future__ import annotations

from pathlib import Path


def skill_text() -> str:
    here = Path(__file__).resolve()
    packaged = here.with_name("SKILL.md")  # in an installed wheel
    source = here.parents[2] / "skills" / "splitclip" / "SKILL.md"  # in a git checkout
    return (packaged if packaged.is_file() else source).read_text(encoding="utf-8")


def install_skill(text: str, home: Path | None = None) -> list[Path]:
    """Write the guide where Claude Code, and agents that share ~/.agents, look for it."""
    home = home or Path.home()
    paths = [home / folder / "skills" / "splitclip" / "SKILL.md" for folder in (".claude", ".agents")]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return paths
