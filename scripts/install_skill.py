"""Install the `roadmap` agent skill for Claude Code and Codex from this repository's skill/ folder.

    python scripts/install_skill.py            # copy skill/ into ~/.claude/skills/roadmap/ and ~/.agents/skills/roadmap/
    python scripts/install_skill.py --check    # report whether the installed copies match; exit 1 when they do not

The repository is the source of truth: edit skill/ here, then rerun this. Claude Code reads only SKILL.md; Codex also
reads agents/openai.yaml. A replaced copy is moved to the target's .trash/ folder first, never deleted.

Codex reads personal skills from ~/.agents/skills; ~/.codex/skills is its deprecated location, still scanned, so a copy
left there would list the skill twice.

Machine-specific practice (how the owner answers, where their own tasks live) stays out of this repository: put it in
~/.agent-shared/roadmaps/skill-local.md, beside the catalog, or name another file in ROADMAP_SKILL_LOCAL. When that file
exists, the installed SKILL.md is the repository's SKILL.md followed by it.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "skill"
TARGETS = {
    "claude": (Path.home() / ".claude" / "skills" / "roadmap", ("SKILL.md",)),
    "codex": (Path.home() / ".agents" / "skills" / "roadmap", ("SKILL.md", "agents/openai.yaml")),
}
LOCAL_ENV = "ROADMAP_SKILL_LOCAL"
LOCAL_DEFAULT = Path.home() / ".agent-shared" / "roadmaps" / "skill-local.md"


def local_addendum() -> tuple[Path | None, str]:
    """The machine's own addendum to SKILL.md: (its path, its text), or (None, "") when there is none."""
    configured = os.environ.get(LOCAL_ENV)
    path = Path(configured).expanduser() if configured else LOCAL_DEFAULT
    if not path.is_file():
        if configured:
            raise SystemExit(f"{LOCAL_ENV} names {path}, which is not a file")
        return None, ""
    return path, path.read_text(encoding="utf-8")


def wanted(rel: str, addendum: str) -> bytes:
    """The bytes an installed file should hold: the repository's copy, and for SKILL.md the addendum after it."""
    data = (SOURCE / rel).read_bytes()
    if rel != "SKILL.md" or not addendum.strip():
        return data
    text = data.decode("utf-8").rstrip("\n") + "\n\n" + addendum.strip("\n") + "\n"
    return text.encode("utf-8")


def differs(target: Path, files: tuple[str, ...], addendum: str) -> list[str]:
    return [f for f in files if not (target / f).is_file() or (target / f).read_bytes() != wanted(f, addendum)]


def install(target: Path, files: tuple[str, ...], addendum: str) -> list[str]:
    changed = differs(target, files, addendum)
    if not changed:
        return []
    stamp = time.strftime("%Y%m%dT%H%M%S")
    for rel in changed:
        dest = target / rel
        if dest.exists():
            trash = target.parent / ".trash" / f"roadmap-{stamp}" / rel
            trash.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dest), str(trash))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(wanted(rel, addendum))
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report only; exit 1 when an installed copy differs")
    args = parser.parse_args()
    local_path, addendum = local_addendum()
    print(f"local addendum: {local_path.as_posix() if local_path else 'none'}")
    stale = False
    for name, (target, files) in TARGETS.items():
        if args.check:
            changed = differs(target, files, addendum)
            stale |= bool(changed)
            print(f"{name}: {'up to date' if not changed else 'differs: ' + ', '.join(changed)} ({target.as_posix()})")
        else:
            changed = install(target, files, addendum)
            print(f"{name}: {'up to date' if not changed else 'installed ' + ', '.join(changed)} ({target.as_posix()})")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
