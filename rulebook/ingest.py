"""Ingestion : PDF de règles -> base de connaissances markdown en deux passes."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from rich.console import Console

from .backends import BackendError, get_backend
from .config import (
    BETAS,
    EDGE_CASES_FILE,
    FALLBACKS,
    GAMES_DIR,
    META_FILE,
    MODEL,
    RULES_FILE,
    slugify,
)

console = Console()

EXTRACTION_PROMPT = """\
Tu es un expert en jeux de société chargé de constituer la référence écrite \
complète des règles du jeu contenu dans ce PDF. Cette référence servira ensuite \
à répondre à des questions de règles sans ré-ouvrir le PDF : elle doit donc être \
EXHAUSTIVE. Ne résume pas, n'omets rien, recopie chaque règle avec sa valeur \
exacte (coûts, limites, nombres, exceptions).

Examine chaque page, y compris les encarts, les exemples illustrés, les notes de \
bas de page, les aides de jeu et la dernière page. Les règles sont souvent \
portées par les ILLUSTRATIONS et les ICÔNES : lis les images aussi \
attentivement que le texte. Un exemple illustré contient souvent une précision \
de règle qui n'est écrite nulle part ailleurs — extrais-la.

Produis un document markdown en français avec cette structure :

# <Nom du jeu>

## Aperçu
But du jeu, nombre de joueurs, durée, idée générale.

## Matériel
Liste complète avec les quantités.

## Mise en place
Étapes numérotées, y compris les variantes selon le nombre de joueurs.

## Déroulement d'une partie
Structure d'un tour/d'une manche, ordre du tour, phases.

## Actions et règles détaillées
Chaque action ou mécanisme dans sa propre sous-section, avec TOUTES les \
conditions, coûts, limites et exceptions.

## Icônes et symboles
Un tableau : pour CHAQUE icône du jeu, une description visuelle précise \
(forme, couleur) pour qu'on la reconnaisse sans le PDF, sa signification \
exacte, et où elle apparaît. C'est une section critique : sois exhaustif.

## Fin de partie et décompte
Déclencheur de fin, décompte des points étape par étape, départage des égalités.

## Variantes et modes
Solo, équipes, variantes avancées, modules optionnels s'il y en a.

## Précisions et exemples du livret
Tous les encarts « important », « attention », « exemple », clarifications et \
FAQ présents dans le livret, chacun restitué fidèlement.

Pour chaque règle, indique la page source entre crochets, par exemple [p. 7]. \
Si un passage du PDF est illisible ou ambigu, signale-le explicitement dans une \
section « Points non résolus » à la fin plutôt que d'inventer.
"""

EDGE_CASES_PROMPT = """\
Voici une extraction des règles du jeu contenu dans ce PDF :

<extraction>
{rules}
</extraction>

Relis maintenant le PDF page par page, en examinant particulièrement les \
illustrations, les icônes et les exemples visuels, et agis comme un arbitre \
pointilleux qui prépare les litiges de table. Produis un document markdown en \
français intitulé « # Cas limites et clarifications » avec :

## Corrections de l'extraction
Toute règle que l'extraction ci-dessus rapporte mal, de façon incomplète ou \
ambiguë par rapport au PDF. Cite la règle corrigée et la page. Si l'extraction \
est fidèle, dis-le.

## Règles portées uniquement par les images
Les précisions visibles seulement dans les exemples illustrés, schémas de mise \
en place ou aides de jeu, absentes du texte courant.

## Cas limites et interactions
Les situations épineuses qu'un joueur rencontrera : interactions entre deux \
règles, timing, effets simultanés, ressources insuffisantes, limites de \
composants, « que se passe-t-il si… ». Pour chacune : la situation, la réponse \
d'après le livret avec la page, ou la mention « non couvert par le livret » \
suivie de l'interprétation la plus cohérente avec l'esprit des règles, \
clairement signalée comme interprétation.

## Erreurs fréquentes probables
Les règles que les joueurs ratent ou jouent mal typiquement, au vu de la façon \
dont le livret les présente.

Indique la page source entre crochets pour tout ce qui vient du PDF.
"""


def _stream_pass(client: anthropic.Anthropic, content: list, label: str) -> str:
    """Lance une passe en streaming, affiche la progression, renvoie le texte."""
    console.print(f"[bold cyan]{label}[/bold cyan] (modèle : {MODEL})")
    parts: list[str] = []
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=64000,
        betas=BETAS,
        fallbacks=FALLBACKS,
        output_config={"effort": "high"},
        messages=[{"role": "user", "content": content}],
    ) as stream:
        for text in stream.text_stream:
            parts.append(text)
            total = sum(len(p) for p in parts)
            print(f"\r  {total:,} caractères extraits…", end="", flush=True)
        message = stream.get_final_message()
    print()

    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        explanation = getattr(details, "explanation", None) or "aucun détail"
        raise RuntimeError(f"Requête refusée par l'API : {explanation}")
    if message.stop_reason == "max_tokens":
        console.print(
            "[yellow]Attention : la réponse a été tronquée (max_tokens atteint). "
            "Le document extrait est incomplet.[/yellow]"
        )
    for block in message.content:
        if block.type == "fallback":
            console.print(
                f"[yellow]Note : {block.from_.model} a décliné, "
                f"{block.to.model} a pris le relais.[/yellow]"
            )

    usage = message.usage
    console.print(
        f"  [dim]tokens : {usage.input_tokens:,} entrée / "
        f"{usage.output_tokens:,} sortie[/dim]"
    )
    return "".join(parts)


def _openai_stream_pass(backend, file_id: str, prompt: str, label: str) -> str:
    """Une passe sur l'OpenAI API en streaming, même affichage que _stream_pass."""
    import openai

    model = backend.resolve_model(MODEL)
    console.print(f"[bold cyan]{label}[/bold cyan] (modèle : {model})")
    parts: list[str] = []
    usage = None
    finish_reason = None
    try:
        stream = backend._client.chat.completions.create(
            model=model,
            stream=True,
            stream_options={"include_usage": True},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "file", "file": {"file_id": file_id}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        )
        for chunk in stream:
            if chunk.usage:
                usage = chunk.usage
            if chunk.choices:
                choice = chunk.choices[0]
                if choice.delta and choice.delta.content:
                    parts.append(choice.delta.content)
                    total = sum(len(p) for p in parts)
                    print(f"\r  {total:,} caractères extraits…", end="", flush=True)
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
    except openai.OpenAIError as exc:
        raise BackendError(str(exc)) from exc
    print()

    if finish_reason == "content_filter":
        raise BackendError("Requête refusée par l'API OpenAI (content_filter).")
    if finish_reason == "length":
        console.print(
            "[yellow]Attention : la réponse a été tronquée (limite de tokens "
            "atteinte). Le document extrait est incomplet.[/yellow]"
        )
    if usage:
        console.print(
            f"  [dim]tokens : {usage.prompt_tokens:,} entrée / "
            f"{usage.completion_tokens:,} sortie[/dim]"
        )
    return "".join(parts)


def ingest(
    pdf_path: str, name: str | None = None, backend_name: str | None = None
) -> None:
    pdf = Path(pdf_path).expanduser().resolve()
    if not pdf.is_file():
        console.print(f"[red]Fichier introuvable : {pdf}[/red]")
        sys.exit(1)

    backend = get_backend(backend_name)
    if backend.name == "claude":
        raise BackendError(
            "L'ingestion n'est pas disponible sur le backend claude : elle "
            "envoie le PDF au modèle via une API de fichiers, ce que "
            "`claude -p` ne permet pas. Utilise --backend api ou openai."
        )

    game_name = name or pdf.stem.replace("_", " ").replace("-", " ").strip()
    slug = slugify(game_name)
    game_dir = GAMES_DIR / slug
    game_dir.mkdir(parents=True, exist_ok=True)

    console.print(f"Jeu : [bold]{game_name}[/bold] (identifiant : {slug})")
    console.print(f"Envoi du PDF ({pdf.stat().st_size / 1_048_576:.1f} Mo)…")

    if backend.name == "openai":
        import openai

        try:
            with pdf.open("rb") as fh:
                uploaded = backend._client.files.create(file=fh, purpose="user_data")
        except openai.OpenAIError as exc:
            raise BackendError(str(exc)) from exc
        console.print(f"  [dim]file_id : {uploaded.id}[/dim]")

        def run_pass(prompt: str, label: str) -> str:
            return _openai_stream_pass(backend, uploaded.id, prompt, label)

        # file_id réservé aux fichiers Anthropic : chat --pdf re-téléversera.
        meta_file_id = None
    else:
        client = backend._client
        uploaded = client.files.upload(file=pdf)
        console.print(f"  [dim]file_id : {uploaded.id}[/dim]")
        document_block = {
            "type": "document",
            "source": {"type": "file", "file_id": uploaded.id},
            "title": game_name,
        }

        def run_pass(prompt: str, label: str) -> str:
            return _stream_pass(
                client, [document_block, {"type": "text", "text": prompt}], label
            )

        meta_file_id = uploaded.id

    rules = run_pass(EXTRACTION_PROMPT, "Passe 1/2 — extraction complète des règles")
    (game_dir / RULES_FILE).write_text(rules, encoding="utf-8")

    edge_cases = run_pass(
        EDGE_CASES_PROMPT.format(rules=rules),
        "Passe 2/2 — vérification, icônes et cas limites",
    )
    (game_dir / EDGE_CASES_FILE).write_text(edge_cases, encoding="utf-8")

    meta = {
        "name": game_name,
        "slug": slug,
        "pdf": str(pdf),
        "file_id": meta_file_id,
        "backend": backend.name,
        "model": backend.resolve_model(MODEL),
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }
    (game_dir / META_FILE).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    console.print()
    console.print(f"[green]Terminé.[/green] Base de connaissances : {game_dir}")
    console.print(f"Lance le chat avec : [bold]uv run rulebook chat {slug}[/bold]")
