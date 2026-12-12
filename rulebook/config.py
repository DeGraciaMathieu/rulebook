"""Configuration partagée."""

import re
import unicodedata
from pathlib import Path

MODEL = "claude-opus-5-5"
JUDGE_MODEL = "claude-sonnet-5-5"

# Équivalents utilisés par le backend openai.
OPENAI_MODEL = "gpt-6.2-astra"
OPENAI_JUDGE_MODEL = "gpt-6.2-sol"

# Fallback serveur en cas de refus d'un classifieur de sûreté : la requête est
# rejouée automatiquement sur un modèle de repli dans le même appel.
BETAS = ["server-side-fallback-2026-07-01"]
FALLBACKS = "default"

# Les bases de connaissances extraites vivent à côté du code.
GAMES_DIR = Path(__file__).resolve().parent.parent / "games"

RULES_FILE = "rules.md"
EDGE_CASES_FILE = "edge-cases.md"
META_FILE = "meta.json"
GOLDEN_FILE = "golden.yaml"


def slugify(name: str) -> str:
    """"Les Ruines Perdues de Narak" -> "les-ruines-perdues-de-narak"."""
    normalized = unicodedata.normalize("NFKD", name)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only.lower()).strip("-")
    if not slug:
        raise ValueError(f"Impossible de dériver un identifiant depuis {name!r}")
    return slug
