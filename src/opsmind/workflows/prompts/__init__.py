"""Prompt files. Changing one needs a new version number in its name."""

import hashlib
from dataclasses import dataclass
from importlib.resources import files

VERSIONS = {"plan": 2, "analyse": 3, "review": 2, "advise": 1, "single": 2}


@dataclass(frozen=True)
class PromptText:
    text: str
    version: str  # name, number and content hash, stored with every call


def load(name: str) -> PromptText:
    text = (files(__package__) / f"{name}.v{VERSIONS[name]}.md").read_text(encoding="utf-8")
    digest = hashlib.sha256(text.encode()).hexdigest()[:8]
    return PromptText(text, f"{name}.v{VERSIONS[name]}-{digest}")
