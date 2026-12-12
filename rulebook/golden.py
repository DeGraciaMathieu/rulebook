"""Génération : brouillon de golden dataset d'un jeu, à relire contre le livret."""

import re
import sys
from collections import Counter

import yaml
from rich.console import Console

from .backends import get_backend
from .config import GAMES_DIR, GOLDEN_FILE, MODEL
from .kb import GameNotFoundError, load_game

console = Console()

GOLDEN_SYSTEM = """\
Tu construis le golden dataset d'un benchmark : des questions de règles de jeu
de société, avec pour chacune les points clés que toute bonne réponse doit
contenir et les pages du livret qui font référence. Ce dataset servira à noter
un assistant arbitre ; un point clé faux rendrait le benchmark mensonger, donc
chaque point clé doit être textuellement vérifiable dans la référence fournie.

Format de sortie : UNIQUEMENT une liste YAML, sans clôture de code, sans
commentaire, sans texte autour. Chaque entrée a exactement cette forme :

- id: identifiant-court-en-kebab-case
  category: base
  question: "La question, formulée comme un joueur la poserait à table."
  key_points:
    - "Une affirmation factuelle courte, avec les valeurs exactes."
  expected_pages: [10]

Contraintes :
- Les ids sont uniques et décrivent la question.
- category vaut : "base" (règle courante), "piege" (l'intuition se trompe),
  "cas-limite" (interaction ou timing épineux), "icone" (icônes et symboles),
  "hors-livret" (la réponse n'est pas dans le livret), ou une catégorie propre
  au jeu si elle s'impose (par exemple un type d'adversaire central).
- Chaque key_point est une assertion autonome et vérifiable dans la référence,
  jamais une paraphrase vague. Reprends les nombres exacts (coûts, limites,
  portées).
- expected_pages liste les pages où la règle est énoncée, d'après les marqueurs
  [p. X] de la référence. Uniquement pour "hors-livret" : expected_pages: []
  et un key_point du type "Dit explicitement que le livret n'indique pas…".
- Les questions couvrent tout le jeu (mise en place, tour de jeu, combat ou
  mécanisme central, fin de partie), pas un seul chapitre.
- Ne recopie pas les formulations du document de cas limites : reformule en
  question de joueur, sinon le benchmark mesurerait de la mémorisation.
- Tout est en français.
"""

PROMPT_TEMPLATE = """\
Voici la référence des règles du jeu « {name} » (la source de vérité pour les
key_points et les pages) :

<regles>
{rules}
</regles>

Et le document de cas limites qui l'accompagne (source d'inspiration pour les
catégories piege et cas-limite, sans en recopier les formulations) :

<cas_limites>
{edge_cases}
</cas_limites>

Produis {count} entrées : environ un tiers de "base", le reste réparti entre
"piege", "cas-limite", "icone" et 1 ou 2 "hors-livret".
"""

HEADER_TEMPLATE = """\
# Golden dataset — {name}.
#
# Brouillon généré par `rulebook golden {slug}` (modèle : {model}).
# Chaque entrée : une question de joueur, les points clés que la réponse doit
# contenir (À VÉRIFIER contre le livret physique avant de servir de référence),
# et les pages attendues dans la citation [p. X].
# `expected_pages: []` signifie qu'aucune citation n'est exigée (question hors
# livret). Ne jamais recopier ces questions dans edge-cases.md : on mesurerait
# de la mémorisation, pas de la compréhension.

"""

REQUIRED_KEYS = {"id", "category", "question", "key_points", "expected_pages"}


def _parse_entries(text: str) -> tuple[list[dict], str]:
    """(entrées validées, YAML nettoyé), ou ValueError."""
    payload = re.sub(r"^```(?:yaml)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    entries = yaml.safe_load(payload)
    if not isinstance(entries, list) or not entries:
        raise ValueError("la sortie du modèle n'est pas une liste YAML")
    seen: set[str] = set()
    for i, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"entrée {i} : ce n'est pas un objet YAML")
        missing = REQUIRED_KEYS - set(entry)
        if missing:
            raise ValueError(f"entrée {i} ({entry.get('id', '?')}) : "
                             f"champs manquants {sorted(missing)}")
        if entry["id"] in seen:
            raise ValueError(f"entrée {i} : id en double {entry['id']!r}")
        seen.add(entry["id"])
    return entries, payload


def generate_golden(
    slug: str,
    count: int = 15,
    backend_name: str | None = None,
    force: bool = False,
) -> None:
    try:
        meta, rules, edge_cases = load_game(slug)
    except GameNotFoundError:
        console.print(f"[red]Jeu inconnu : {slug}[/red]")
        sys.exit(1)

    path = GAMES_DIR / slug / GOLDEN_FILE
    if path.is_file() and not force:
        console.print(
            f"[red]{path} existe déjà.[/red] Relance avec --force pour l'écraser."
        )
        sys.exit(1)

    backend = get_backend(backend_name)
    model = backend.resolve_model(MODEL)
    console.print(
        f"[bold cyan]Golden dataset — {meta['name']}[/bold cyan] : "
        f"{count} questions, modèle {model}, backend {backend.name}"
    )

    prompt = PROMPT_TEMPLATE.format(
        name=meta["name"], rules=rules, edge_cases=edge_cases, count=count
    )
    text, usage = backend.ask(GOLDEN_SYSTEM, prompt, model=MODEL, effort="high")
    console.print(
        f"  [dim]tokens : {usage['input']:,} entrée / {usage['output']:,} sortie[/dim]"
    )

    try:
        entries, payload = _parse_entries(text)
    except (ValueError, yaml.YAMLError) as exc:
        rejected = GAMES_DIR / slug / "golden-rejected.txt"
        rejected.write_text(text, encoding="utf-8")
        console.print(f"[red]Sortie du modèle invalide : {exc}[/red]")
        console.print(f"Sortie brute conservée dans {rejected}")
        sys.exit(1)

    header = HEADER_TEMPLATE.format(name=meta["name"], slug=slug, model=model)
    path.write_text(header + payload + "\n", encoding="utf-8")

    categories = Counter(e["category"] for e in entries)
    breakdown = " · ".join(f"{cat} {n}" for cat, n in categories.most_common())
    console.print(
        f"\n[green]Brouillon généré[/green] : {path} ({len(entries)} questions — {breakdown})"
    )
    console.print(
        "Relis chaque point clé et chaque page contre le livret physique, "
        f"puis lance : [bold]uv run rulebook eval {slug}[/bold]"
    )
