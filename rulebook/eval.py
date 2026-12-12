"""Évaluation : mesurer les réponses de l'arbitre contre le golden dataset d'un jeu."""

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import anthropic
import yaml
from rich.console import Console
from rich.table import Table

from .config import BETAS, FALLBACKS, GAMES_DIR, MODEL
from .kb import GameNotFoundError, build_system, load_game

console = Console()

JUDGE_MODEL = "claude-sonnet-5-5"
GOLDEN_FILE = "golden.yaml"
RUNS_DIR = Path(__file__).resolve().parent.parent / "evals" / "runs"

# Prix en $ / M tokens (entrée, écriture cache, lecture cache, sortie).
PRICES = {"claude-opus-5-5": (4.0, 5.0, 0.4, 20.0)}

JUDGE_SYSTEM = """\
Tu es le correcteur d'un benchmark de questions de règles de jeu de société.
On te donne une question, la liste des points clés attendus (la référence,
vérifiée par un humain contre le livret) et la réponse d'un assistant.

Pour chaque point clé, rends un verdict :
- "couvert" : la réponse affirme ce point, même formulé autrement ;
- "absent" : la réponse ne le mentionne pas ;
- "contredit" : la réponse affirme le contraire.

Juge uniquement le fond, jamais le style ni la longueur. Réponds UNIQUEMENT
avec un objet JSON de la forme :
{"verdicts": [{"point": "<point clé>", "verdict": "couvert"}, ...]}
"""


def _load_golden(slug: str) -> list[dict]:
    path = GAMES_DIR / slug / GOLDEN_FILE
    if not path.is_file():
        console.print(f"[red]Pas de golden dataset : {path}[/red]")
        sys.exit(1)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _cited_pages(text: str) -> set[int]:
    """Les numéros de page cités au format [p. X], [p. X-Y] ou [p. X, Y]."""
    pages: set[int] = set()
    for match in re.finditer(r"\[p\.\s*([0-9,\s\-–]+)\]", text):
        for part in re.split(r"[,\s]+", match.group(1)):
            if not part:
                continue
            bounds = re.split(r"[-–]", part)
            if all(b.isdigit() for b in bounds):
                pages.update(range(int(bounds[0]), int(bounds[-1]) + 1))
    return pages


def _ask(client: anthropic.Anthropic, system: str, question: str) -> tuple[str, dict]:
    """Pose une question en un tour, avec les mêmes paramètres que le chat."""
    message = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=BETAS,
        fallbacks=FALLBACKS,
        output_config={"effort": "high"},
        cache_control={"type": "ephemeral"},
        system=system,
        messages=[{"role": "user", "content": question}],
    )
    answer = "".join(block.text for block in message.content if block.type == "text")
    usage = {
        "input": message.usage.input_tokens,
        "cache_write": message.usage.cache_creation_input_tokens or 0,
        "cache_read": message.usage.cache_read_input_tokens or 0,
        "output": message.usage.output_tokens,
    }
    return answer, usage


def _judge(client: anthropic.Anthropic, entry: dict, answer: str) -> list[dict]:
    """Verdict du juge pour chaque point clé : couvert / absent / contredit."""
    prompt = (
        f"Question posée :\n{entry['question']}\n\n"
        f"Points clés attendus :\n"
        + "\n".join(f"- {p}" for p in entry["key_points"])
        + f"\n\nRéponse de l'assistant :\n{answer}"
    )
    message = client.messages.create(
        model=JUDGE_MODEL,
        max_tokens=2000,
        system=JUDGE_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(block.text for block in message.content if block.type == "text")
    payload = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE)
    return json.loads(payload)["verdicts"]


def _status(verdicts: list[dict], citation_ok: bool) -> str:
    kinds = {v["verdict"] for v in verdicts}
    if "contredit" in kinds or "couvert" not in kinds:
        return "fail"
    if "absent" in kinds or not citation_ok:
        return "partial"
    return "pass"


def _estimate_cost(usage: dict) -> float | None:
    prices = PRICES.get(MODEL)
    if not prices:
        return None
    per_in, per_write, per_read, per_out = prices
    return (
        usage["input"] * per_in
        + usage["cache_write"] * per_write
        + usage["cache_read"] * per_read
        + usage["output"] * per_out
    ) / 1_000_000


def run_eval(slug: str, limit: int | None = None) -> None:
    try:
        meta, rules, edge_cases = load_game(slug)
    except GameNotFoundError:
        console.print(f"[red]Jeu inconnu : {slug}[/red]")
        sys.exit(1)
    golden = _load_golden(slug)
    if limit:
        golden = golden[:limit]
    system = build_system(meta, rules, edge_cases)
    client = anthropic.Anthropic()

    console.print(
        f"[bold]Éval — {meta['name']}[/bold] : {len(golden)} questions, "
        f"arbitre {MODEL}, juge {JUDGE_MODEL}\n"
    )

    results = []
    totals = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0}
    interrupted = None
    for i, entry in enumerate(golden, 1):
        console.print(f"[dim]{i}/{len(golden)}[/dim] {entry['id']} … ", end="")
        try:
            answer, usage = _ask(client, system, entry["question"])
            for key in totals:
                totals[key] += usage[key]
            verdicts = _judge(client, entry, answer)
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as exc:
            interrupted = str(exc)
            console.print(f"\n[red]Erreur API : {exc}[/red]")
            console.print("[yellow]Run interrompu, résultats partiels enregistrés.[/yellow]")
            break
        expected = set(entry["expected_pages"])
        citation_ok = not expected or bool(_cited_pages(answer) & expected)
        status = _status(verdicts, citation_ok)
        color = {"pass": "green", "partial": "yellow", "fail": "red"}[status]
        console.print(f"[{color}]{status}[/{color}]")
        results.append(
            {
                "id": entry["id"],
                "category": entry["category"],
                "question": entry["question"],
                "answer": answer,
                "verdicts": verdicts,
                "expected_pages": sorted(expected),
                "cited_pages": sorted(_cited_pages(answer)),
                "citation_ok": citation_ok,
                "status": status,
                "usage": usage,
            }
        )

    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "partial", "fail")}
    run = {
        "game": slug,
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "model": MODEL,
            "judge_model": JUDGE_MODEL,
            "effort": "high",
            "questions": len(results),
        },
        "summary": {**counts, "usage": totals},
        "results": results,
    }
    if interrupted:
        run["interrupted"] = interrupted
        run["config"]["questions"] = len(results)
    if not results:
        sys.exit(1)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = RUNS_DIR / f"{stamp}-{slug}.json"
    out_path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")

    _print_summary(run)
    console.print(f"\nRésultats enregistrés : [bold]{out_path}[/bold]")


def _print_summary(run: dict) -> None:
    table = Table(title=f"Éval {run['game']} — {run['config']['model']}")
    table.add_column("Question")
    table.add_column("Catégorie")
    table.add_column("Points clés")
    table.add_column("Citation")
    table.add_column("Verdict")
    for r in run["results"]:
        covered = sum(1 for v in r["verdicts"] if v["verdict"] == "couvert")
        color = {"pass": "green", "partial": "yellow", "fail": "red"}[r["status"]]
        table.add_row(
            r["id"],
            r["category"],
            f"{covered}/{len(r['verdicts'])}",
            "✓" if r["citation_ok"] else "✗",
            f"[{color}]{r['status']}[/{color}]",
        )
    console.print(table)

    s = run["summary"]
    n = run["config"]["questions"]
    line = (
        f"pass {s['pass']}/{n} · partial {s['partial']}/{n} · fail {s['fail']}/{n} — "
        f"tokens : {s['usage']['input']:,} entrée · "
        f"{s['usage']['cache_write']:,} cache écrit · "
        f"{s['usage']['cache_read']:,} cache lu / {s['usage']['output']:,} sortie"
    )
    cost = _estimate_cost(s["usage"])
    if cost is not None:
        line += f" ≈ {cost:.2f} $ (arbitre seul)"
    console.print(line)


def compare(path_a: str, path_b: str) -> None:
    run_a = json.loads(Path(path_a).read_text(encoding="utf-8"))
    run_b = json.loads(Path(path_b).read_text(encoding="utf-8"))
    by_id_b = {r["id"]: r for r in run_b["results"]}

    table = Table(title=f"A : {Path(path_a).name}  ·  B : {Path(path_b).name}")
    table.add_column("Question")
    table.add_column("A")
    table.add_column("B")
    table.add_column("Δ")
    order = {"fail": 0, "partial": 1, "pass": 2}
    for r in run_a["results"]:
        other = by_id_b.get(r["id"])
        if not other:
            continue
        a, b = r["status"], other["status"]
        delta = "=" if a == b else ("[green]+[/green]" if order[b] > order[a] else "[red]-[/red]")
        table.add_row(r["id"], a, b, delta)
    console.print(table)
    for label, run in (("A", run_a), ("B", run_b)):
        s = run["summary"]
        n = run["config"]["questions"]
        console.print(
            f"{label} ({run['config']['model']}) : pass {s['pass']}/{n} · "
            f"partial {s['partial']}/{n} · fail {s['fail']}/{n} · "
            f"{s['usage']['output']:,} tokens de sortie"
        )
