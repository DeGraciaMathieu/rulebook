"""Point d'entrée : rulebook ingest | chat | serve | list | golden | eval."""

import argparse
import json
import sys

from .config import GAMES_DIR, META_FILE


def _list_games() -> None:
    games = []
    if GAMES_DIR.is_dir():
        for meta_path in sorted(GAMES_DIR.glob(f"*/{META_FILE}")):
            games.append(json.loads(meta_path.read_text(encoding="utf-8")))
    if not games:
        print("Aucun jeu ingéré. Commence par : uv run rulebook ingest <pdf>")
        return
    for meta in games:
        print(f"{meta['slug']:<30} {meta['name']}  (ingéré le {meta['ingested_at'][:10]})")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="rulebook",
        description="Extrait les règles d'un PDF de jeu de société et permet "
        "de les interroger en chat.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser(
        "ingest", help="Extraire les règles d'un PDF (deux passes d'analyse)"
    )
    p_ingest.add_argument("pdf", help="Chemin vers le PDF de règles")
    p_ingest.add_argument(
        "--name", help="Nom du jeu (par défaut : déduit du nom du fichier)"
    )
    p_ingest.add_argument(
        "--backend",
        choices=["api", "openai"],
        help="api : crédits API Anthropic (défaut) ; openai : OpenAI API "
        "(ou RULEBOOK_BACKEND ; claude non supporté : pas d'envoi de PDF "
        "en headless)",
    )

    p_chat = sub.add_parser("chat", help="Poser des questions de règles sur un jeu")
    p_chat.add_argument("game", help="Identifiant du jeu (voir `rulebook list`)")
    p_chat.add_argument(
        "--pdf",
        action="store_true",
        help="Inclure le PDF original en contexte pour vérification "
        "(plus précis, plus cher au premier tour puis mis en cache)",
    )
    p_chat.add_argument(
        "--backend",
        choices=["api", "claude", "openai"],
        help="api : crédits API Anthropic (défaut) ; claude : abonnement via "
        "Claude Code ; openai : OpenAI API (ou RULEBOOK_BACKEND)",
    )

    p_serve = sub.add_parser("serve", help="Lancer le chat web local")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8321)

    sub.add_parser("list", help="Lister les jeux ingérés")

    p_golden = sub.add_parser(
        "golden",
        help="Générer un brouillon de golden dataset pour un jeu (à relire)",
    )
    p_golden.add_argument("game", help="Identifiant du jeu (voir `rulebook list`)")
    p_golden.add_argument(
        "--count", type=int, default=15, help="Nombre de questions (défaut : 15)"
    )
    p_golden.add_argument(
        "--force", action="store_true", help="Écraser un golden.yaml existant"
    )
    p_golden.add_argument(
        "--backend",
        choices=["api", "claude", "openai"],
        help="api : crédits API Anthropic (défaut) ; claude : abonnement via "
        "Claude Code ; openai : OpenAI API (ou RULEBOOK_BACKEND)",
    )

    p_eval = sub.add_parser(
        "eval", help="Évaluer l'arbitre contre le golden dataset d'un jeu"
    )
    p_eval.add_argument("game", nargs="?", help="Identifiant du jeu (voir `rulebook list`)")
    p_eval.add_argument(
        "--limit", type=int, help="Ne jouer que les N premières questions (test rapide)"
    )
    p_eval.add_argument(
        "--backend",
        choices=["api", "claude", "openai"],
        help="api : crédits API Anthropic (défaut) ; claude : abonnement via "
        "Claude Code ; openai : OpenAI API (ou RULEBOOK_BACKEND)",
    )
    p_eval.add_argument(
        "--compare",
        nargs=2,
        metavar=("RUN_A", "RUN_B"),
        help="Comparer deux fichiers de résultats (evals/runs/*.json)",
    )

    args = parser.parse_args()

    if args.command == "list":
        _list_games()
        return

    import anthropic

    from .backends import BackendError

    try:
        if args.command == "ingest":
            from .ingest import ingest

            ingest(args.pdf, args.name, backend_name=args.backend)
        elif args.command == "chat":
            from .chat import chat

            chat(args.game, include_pdf=args.pdf, backend_name=args.backend)
        elif args.command == "golden":
            from .golden import generate_golden

            generate_golden(
                args.game,
                count=args.count,
                backend_name=args.backend,
                force=args.force,
            )
        elif args.command == "eval":
            from .eval import compare, run_eval

            if args.compare:
                compare(*args.compare)
            elif args.game:
                run_eval(args.game, limit=args.limit, backend_name=args.backend)
            else:
                parser.error("eval : indiquer un jeu, ou --compare RUN_A RUN_B")
        elif args.command == "serve":
            from .web import serve

            print(f"Chat web : http://{args.host}:{args.port} (Ctrl-C pour arrêter)")
            serve(host=args.host, port=args.port)
    except BackendError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    except anthropic.AuthenticationError:
        print(
            "Authentification impossible : définis ANTHROPIC_API_KEY "
            "ou connecte-toi avec `ant auth login`.",
            file=sys.stderr,
        )
        sys.exit(1)
    except KeyboardInterrupt:
        print()
        sys.exit(130)


if __name__ == "__main__":
    main()
