"""Backends : où partent les appels au modèle.

- api    : SDK anthropic (Messages API), facturé en crédits API. Défaut.
- claude : Claude Code en mode headless (`claude -p`), qui consomme
  l'abonnement Claude (Pro/Max) du compte connecté dans Claude Code
  (`claude /login`). Réservé à un usage personnel : Anthropic impose une
  clé API aux produits construits pour des tiers.
- openai : OpenAI API (clé OPENAI_API_KEY), pour comparer l'arbitre sur
  d'autres modèles. Les modèles Claude de config.py sont remplacés par
  leurs équivalents OPENAI_MODEL / OPENAI_JUDGE_MODEL.

Sélection : flag --backend, sinon variable d'environnement RULEBOOK_BACKEND.
"""

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .config import JUDGE_MODEL, MODEL, OPENAI_JUDGE_MODEL, OPENAI_MODEL

CLAUDE_TIMEOUT = 900  # secondes par appel headless


class BackendError(Exception):
    """Échec d'un appel au modèle, quel que soit le backend."""


def get_backend(name: str | None = None):
    name = name or os.environ.get("RULEBOOK_BACKEND", "api")
    if name == "api":
        return ApiBackend()
    if name == "claude":
        return ClaudeBackend()
    if name == "openai":
        return OpenAIBackend()
    raise BackendError(f"Backend inconnu : {name} (attendu : api, claude ou openai)")


def _usage_dict(input_, cache_write, cache_read, output, cost_usd=None) -> dict:
    return {
        "input": input_,
        "cache_write": cache_write,
        "cache_read": cache_read,
        "output": output,
        "cost_usd": cost_usd,
    }


class ApiBackend:
    """Messages API via le SDK anthropic (crédits API)."""

    name = "api"

    def __init__(self):
        import anthropic

        self._client = anthropic.Anthropic()

    def resolve_model(self, model: str) -> str:
        return model

    def ask(self, system: str, question: str, *, model: str = MODEL,
            effort: str | None = None) -> tuple[str, dict]:
        import anthropic

        from .config import BETAS, FALLBACKS

        kwargs = {"output_config": {"effort": effort}} if effort else {}
        try:
            message = self._client.beta.messages.create(
                model=model,
                max_tokens=16000,
                betas=BETAS,
                fallbacks=FALLBACKS,
                cache_control={"type": "ephemeral"},
                system=system,
                messages=[{"role": "user", "content": question}],
                **kwargs,
            )
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as exc:
            raise BackendError(str(exc)) from exc
        text = "".join(b.text for b in message.content if b.type == "text")
        return text, _usage_dict(
            message.usage.input_tokens,
            message.usage.cache_creation_input_tokens or 0,
            message.usage.cache_read_input_tokens or 0,
            message.usage.output_tokens,
        )


def _claude_env() -> dict:
    """L'environnement du sous-processus, sans clé API.

    Une ANTHROPIC_API_KEY (ou AUTH_TOKEN) présente primerait sur le login
    abonnement et refacturerait tout en crédits API.
    """
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)
    return env


def _run_claude(args: list[str]) -> dict:
    """Lance `claude -p ... --output-format json` et rend le JSON du résultat."""
    # Répertoire neutre : évite de charger le CLAUDE.md d'un projet.
    cmd = ["claude", *args, "--output-format", "json"]
    try:
        proc = subprocess.run(
            cmd,
            env=_claude_env(),
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            timeout=CLAUDE_TIMEOUT,
        )
    except FileNotFoundError as exc:
        raise BackendError(
            "CLI `claude` introuvable : le backend claude requiert Claude Code."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise BackendError(f"claude -p a dépassé {CLAUDE_TIMEOUT}s") from exc
    if proc.returncode != 0:
        raise BackendError(
            f"claude -p a échoué (code {proc.returncode}) : "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise BackendError(f"Sortie claude -p illisible : {proc.stdout[:500]}") from exc
    if data.get("is_error") or data.get("subtype") != "success":
        raise BackendError(f"claude -p : {data.get('result') or data.get('subtype')}")
    return data


def _claude_usage(data: dict) -> dict:
    u = data.get("usage", {})
    return _usage_dict(
        u.get("input_tokens", 0),
        u.get("cache_creation_input_tokens", 0),
        u.get("cache_read_input_tokens", 0),
        u.get("output_tokens", 0),
        cost_usd=data.get("total_cost_usd"),
    )


class ClaudeBackend:
    """Claude Code headless (abonnement)."""

    name = "claude"

    def __init__(self):
        self._system_files: dict[str, Path] = {}

    def resolve_model(self, model: str) -> str:
        return model

    def _system_file(self, system: str) -> Path:
        """Écrit le prompt système dans un fichier (réutilisé entre questions)."""
        key = hashlib.sha256(system.encode()).hexdigest()[:16]
        path = self._system_files.get(key)
        if path is None:
            path = Path(tempfile.gettempdir()) / f"rulebook-system-{key}.md"
            path.write_text(system, encoding="utf-8")
            self._system_files[key] = path
        return path

    def _base_args(self, system: str, model: str) -> list[str]:
        return [
            "--system-prompt-file", str(self._system_file(system)),
            "--exclude-dynamic-system-prompt-sections",
            "--model", model,
            "--tools", "",
            "--disallowedTools", "mcp__*",
            "--max-turns", "1",
        ]

    def ask(self, system: str, question: str, *, model: str = MODEL,
            effort: str | None = None) -> tuple[str, dict]:
        # effort : géré par Claude Code lui-même, ignoré ici.
        data = _run_claude(
            ["-p", question, *self._base_args(system, model), "--no-session-persistence"]
        )
        return data["result"], _claude_usage(data)


class OpenAIBackend:
    """OpenAI API via le SDK openai (clé OPENAI_API_KEY)."""

    name = "openai"

    # Les noms de modèles Claude de config.py sont traduits en équivalents
    # OpenAI ; tout autre nom est transmis tel quel.
    _MODELS = {MODEL: OPENAI_MODEL, JUDGE_MODEL: OPENAI_JUDGE_MODEL}

    def __init__(self):
        if not os.environ.get("OPENAI_API_KEY"):
            raise BackendError("Backend openai : définis OPENAI_API_KEY.")
        from openai import OpenAI

        self._client = OpenAI()

    def resolve_model(self, model: str) -> str:
        return self._MODELS.get(model, model)

    def ask(self, system: str, question: str, *, model: str = MODEL,
            effort: str | None = None) -> tuple[str, dict]:
        # effort : propre à l'API Anthropic, ignoré ici.
        return self.complete(system, [{"role": "user", "content": question}], model)

    def complete(self, system: str, messages: list[dict], model: str) -> tuple[str, dict]:
        import openai

        try:
            response = self._client.chat.completions.create(
                model=self.resolve_model(model),
                messages=[{"role": "system", "content": system}, *messages],
            )
        except openai.OpenAIError as exc:
            raise BackendError(str(exc)) from exc
        text = response.choices[0].message.content or ""
        u = response.usage
        details = getattr(u, "prompt_tokens_details", None)
        cached = getattr(details, "cached_tokens", 0) or 0
        return text, _usage_dict(
            u.prompt_tokens - cached, 0, cached, u.completion_tokens
        )


class OpenAIChat:
    """Conversation multi-tours sur l'OpenAI API (historique rejoué à chaque tour)."""

    def __init__(self, system: str, model: str = MODEL):
        self._backend = OpenAIBackend()
        self._system = system
        self._model = model
        self._messages: list[dict] = []

    def send(self, question: str) -> tuple[str, dict]:
        self._messages.append({"role": "user", "content": question})
        try:
            text, usage = self._backend.complete(self._system, self._messages, self._model)
        except BackendError:
            self._messages.pop()
            raise
        self._messages.append({"role": "assistant", "content": text})
        return text, usage

    def reset(self) -> None:
        self._messages = []


class ClaudeChat:
    """Conversation multi-tours sur l'abonnement, via --resume."""

    def __init__(self, system: str, model: str = MODEL):
        self._backend = ClaudeBackend()
        self._system = system
        self._model = model
        self._session_id: str | None = None

    def send(self, question: str) -> tuple[str, dict]:
        if self._session_id:
            args = ["-p", question, "--resume", self._session_id]
        else:
            args = ["-p", question, *self._backend._base_args(self._system, self._model)]
        data = _run_claude(args)
        self._session_id = data.get("session_id")
        return data["result"], _claude_usage(data)

    def reset(self) -> None:
        self._session_id = None
