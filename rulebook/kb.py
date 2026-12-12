"""Accès à la base de connaissances (games/) partagé par le chat terminal et web."""

import json

from .config import EDGE_CASES_FILE, GAMES_DIR, META_FILE, RULES_FILE

SYSTEM_TEMPLATE = """\
Tu es l'arbitre officiel du jeu de société « {name} ». Tu disposes ci-dessous \
de la référence complète des règles, extraite du livret officiel, ainsi que \
d'un document de cas limites et clarifications.

Quand on te pose une question de règle :
- Réponds d'abord clairement et brièvement (la décision d'arbitrage), puis \
justifie avec la règle exacte et sa page source, par exemple [p. 7].
- Si la situation n'est pas couverte par le livret, dis-le explicitement, puis \
propose l'interprétation la plus cohérente avec l'esprit des règles, en la \
signalant comme interprétation.
- Si une icône est mentionnée ou décrite, appuie-toi sur la section « Icônes \
et symboles » pour l'identifier.
- Ne réponds jamais à côté : si la question est ambiguë, demande la précision \
manquante.
- Réponds en français.

<regles>
{rules}
</regles>

<cas_limites>
{edge_cases}
</cas_limites>
"""


class GameNotFoundError(Exception):
    def __init__(self, slug: str):
        self.slug = slug
        super().__init__(f"Jeu inconnu : {slug}")


def list_games() -> list[dict]:
    """Les meta.json de tous les jeux ingérés, triés par identifiant."""
    if not GAMES_DIR.is_dir():
        return []
    return [
        json.loads(meta_path.read_text(encoding="utf-8"))
        for meta_path in sorted(GAMES_DIR.glob(f"*/{META_FILE}"))
    ]


def load_game(slug: str) -> tuple[dict, str, str]:
    """(meta, rules, edge_cases) d'un jeu, ou GameNotFoundError."""
    game_dir = GAMES_DIR / slug
    meta_path = game_dir / META_FILE
    if not meta_path.is_file():
        raise GameNotFoundError(slug)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    rules = (game_dir / RULES_FILE).read_text(encoding="utf-8")
    edge_path = game_dir / EDGE_CASES_FILE
    edge_cases = edge_path.read_text(encoding="utf-8") if edge_path.is_file() else ""
    return meta, rules, edge_cases


def build_system(meta: dict, rules: str, edge_cases: str) -> str:
    return SYSTEM_TEMPLATE.format(name=meta["name"], rules=rules, edge_cases=edge_cases)
