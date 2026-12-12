"""Chat : interroger la base de connaissances d'un jeu en terminal."""

import json
import sys
from pathlib import Path

import anthropic
from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown

from .backends import BackendError, ClaudeChat, OpenAIChat, get_backend
from .config import BETAS, FALLBACKS, GAMES_DIR, META_FILE, MODEL
from .kb import GameNotFoundError, build_system, list_games, load_game

console = Console()


def _chat_session(meta: dict, session, label: str) -> None:
    """Boucle de chat sans streaming, pour les backends claude et openai."""
    console.print(
        f"[bold]Arbitre de règles — {meta['name']}[/bold] [dim]({label})[/dim]"
    )
    console.print("[dim]/reset efface la conversation, /quit quitte.[/dim]\n")
    while True:
        try:
            question = console.input("[bold cyan]❯ [/bold cyan]").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            continue
        if question in ("/quit", "/exit"):
            break
        if question == "/reset":
            session.reset()
            console.print("[dim]Conversation réinitialisée.[/dim]")
            continue
        try:
            with console.status("[dim]l'arbitre réfléchit…[/dim]"):
                answer, usage = session.send(question)
        except BackendError as exc:
            console.print(f"[red]Erreur : {exc}[/red]")
            continue
        console.print(Markdown(answer))
        cost = usage.get("cost_usd")
        console.print(
            f"\n[dim]tokens : {usage['input']:,} entrée "
            f"(+{usage['cache_read']:,} en cache) / {usage['output']:,} sortie"
            + (f" · ≈ {cost:.3f} $ couverts par l'abonnement" if cost else "")
            + "[/dim]\n"
        )


def _ensure_file_id(client: anthropic.Anthropic, meta: dict, meta_path: Path) -> str:
    """Vérifie que le PDF est toujours sur l'API, le re-téléverse sinon."""
    file_id = meta.get("file_id")
    if file_id:
        try:
            client.files.retrieve_metadata(file_id)
            return file_id
        except anthropic.NotFoundError:
            pass
    pdf = Path(meta["pdf"])
    if not pdf.is_file():
        console.print(
            f"[red]Le PDF d'origine est introuvable ({pdf}), "
            "impossible d'activer le mode --pdf.[/red]"
        )
        sys.exit(1)
    console.print("Re-téléversement du PDF…")
    uploaded = client.files.upload(file=pdf)
    meta["file_id"] = uploaded.id
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return uploaded.id


def chat(slug: str, include_pdf: bool = False, backend_name: str | None = None) -> None:
    try:
        meta, rules, edge_cases = load_game(slug)
    except GameNotFoundError:
        console.print(f"[red]Jeu inconnu : {slug}[/red]")
        available = [g["slug"] for g in list_games()]
        if available:
            console.print("Jeux disponibles : " + ", ".join(available))
        else:
            console.print("Aucun jeu ingéré. Commence par : uv run rulebook ingest <pdf>")
        sys.exit(1)

    system = build_system(meta, rules, edge_cases)

    backend = get_backend(backend_name)
    if backend.name != "api":
        if include_pdf:
            console.print(
                f"[red]Le mode --pdf n'est pas supporté avec le backend {backend.name}.[/red]"
            )
            sys.exit(1)
        if backend.name == "claude":
            _chat_session(meta, ClaudeChat(system), "abonnement Claude Code")
        else:
            _chat_session(meta, OpenAIChat(system), "OpenAI API")
        return

    client = anthropic.Anthropic()

    messages: list = []
    if include_pdf:
        meta_path = GAMES_DIR / slug / META_FILE
        file_id = _ensure_file_id(client, meta, meta_path)
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "document",
                        "source": {"type": "file", "file_id": file_id},
                        "title": meta["name"],
                    },
                    {
                        "type": "text",
                        "text": "Voici le livret de règles original en PDF. "
                        "Utilise-le pour vérifier tes réponses quand la "
                        "référence écrite ne suffit pas.",
                    },
                ],
            },
            {"role": "assistant", "content": "Bien reçu, je m'appuierai dessus."},
        ]

    base_len = len(messages)
    console.print(
        f"[bold]Arbitre de règles — {meta['name']}[/bold]"
        + (" [dim](PDF original en contexte)[/dim]" if include_pdf else "")
    )
    console.print("[dim]/reset efface la conversation, /quit quitte.[/dim]\n")

    while True:
        try:
            question = console.input("[bold cyan]❯ [/bold cyan]").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            continue
        if question in ("/quit", "/exit"):
            break
        if question == "/reset":
            messages = messages[:base_len]
            console.print("[dim]Conversation réinitialisée.[/dim]")
            continue

        messages.append({"role": "user", "content": question})
        try:
            parts: list[str] = []
            with client.beta.messages.stream(
                model=MODEL,
                max_tokens=16000,
                betas=BETAS,
                fallbacks=FALLBACKS,
                output_config={"effort": "high"},
                cache_control={"type": "ephemeral"},
                system=system,
                messages=messages,
            ) as stream:
                with Live(
                    console=console,
                    refresh_per_second=8,
                    vertical_overflow="visible",
                ) as live:
                    for text in stream.text_stream:
                        parts.append(text)
                        live.update(Markdown("".join(parts)))
                message = stream.get_final_message()
            console.print()
        except anthropic.AuthenticationError:
            console.print(
                "[red]Authentification impossible : définis ANTHROPIC_API_KEY "
                "ou connecte-toi avec `ant auth login`.[/red]"
            )
            sys.exit(1)
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as exc:
            messages.pop()
            console.print(f"\n[red]Erreur API : {exc}[/red] (question non envoyée)")
            continue

        if message.stop_reason == "refusal":
            messages.pop()
            console.print("[yellow]La requête a été refusée par l'API.[/yellow]")
            continue

        # On conserve les blocs complets (y compris thinking) pour les tours suivants.
        messages.append({"role": "assistant", "content": message.content})

        cached = message.usage.cache_read_input_tokens or 0
        console.print(
            f"[dim]tokens : {message.usage.input_tokens:,} entrée "
            f"(+{cached:,} en cache) / {message.usage.output_tokens:,} sortie[/dim]\n"
        )
