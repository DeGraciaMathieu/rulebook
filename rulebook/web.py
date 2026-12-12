"""Chat web local : FastAPI + une page HTML, même moteur que le chat terminal."""

from pathlib import Path
from typing import Iterator, Literal

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from .config import BETAS, FALLBACKS, MODEL
from .kb import GameNotFoundError, build_system, list_games, load_game

app = FastAPI(title="rulebook")

INDEX_HTML = Path(__file__).parent / "static" / "index.html"


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    game: str
    messages: list[ChatMessage]


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


@app.get("/api/games")
def games() -> list[dict]:
    return [
        {"slug": meta["slug"], "name": meta["name"], "ingested_at": meta["ingested_at"]}
        for meta in list_games()
    ]


@app.post("/api/chat")
def chat(req: ChatRequest) -> StreamingResponse:
    try:
        meta, rules, edge_cases = load_game(req.game)
    except GameNotFoundError:
        raise HTTPException(status_code=404, detail=f"Jeu inconnu : {req.game}")
    if not req.messages or req.messages[-1].role != "user":
        raise HTTPException(status_code=422, detail="Le dernier message doit venir de l'utilisateur.")

    system = build_system(meta, rules, edge_cases)
    client = anthropic.Anthropic()

    def generate() -> Iterator[str]:
        try:
            with client.beta.messages.stream(
                model=MODEL,
                max_tokens=16000,
                betas=BETAS,
                fallbacks=FALLBACKS,
                output_config={"effort": "high"},
                cache_control={"type": "ephemeral"},
                system=system,
                messages=[m.model_dump() for m in req.messages],
            ) as stream:
                for text in stream.text_stream:
                    yield text
                message = stream.get_final_message()
            if message.stop_reason == "refusal":
                yield "\n\n*La requête a été refusée par l'API.*"
        except anthropic.AuthenticationError:
            yield (
                "**Authentification impossible** : définis `ANTHROPIC_API_KEY` "
                "ou connecte-toi avec `ant auth login`, puis relance le serveur."
            )
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as exc:
            yield f"\n\n**Erreur API :** {exc}"

    return StreamingResponse(generate(), media_type="text/plain; charset=utf-8")


def serve(host: str = "127.0.0.1", port: int = 8321) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="warning")
