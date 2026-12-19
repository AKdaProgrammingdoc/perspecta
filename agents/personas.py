"""Persona definitions. Prompts live in agents/prompts/*.txt so they can be tuned without code changes."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"

MAX_STEPS = 20  # hard cap per persona run (team rule)
PERSONA_NAMES: tuple[str, ...] = ("blind", "low_vision", "elderly_tamil")


@dataclass(frozen=True)
class Persona:
    name: str
    label: str  # shown on the dashboard
    gets_a11y_tree: bool
    gets_screenshot: bool
    prompt_file: str


PERSONAS: dict[str, Persona] = {
    "blind": Persona("blind", "Meena · blind, NVDA screen reader", True, False, "blind.txt"),
    "low_vision": Persona("low_vision", "Rajan · glaucoma, 200% zoom", False, True, "low_vision.txt"),
    "elderly_tamil": Persona("elderly_tamil", "Lakshmi · 68, Tamil-first", False, True, "elderly_tamil.txt"),
}


@lru_cache(maxsize=None)
def load_prompt(filename: str) -> str:
    return (PROMPT_DIR / filename).read_text(encoding="utf-8").strip()


def get_persona(name: str) -> Persona:
    if name not in PERSONAS:
        raise ValueError(f"Unknown persona '{name}'. Choose from: {', '.join(PERSONAS)}")
    return PERSONAS[name]


def system_prompt(name: str) -> str:
    persona = get_persona(name)
    return load_prompt("base_system.txt") + "\n\n" + load_prompt(persona.prompt_file)
