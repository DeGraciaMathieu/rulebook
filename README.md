# rulebook

Extracts the full ruleset from a board game rulebook PDF (text **and**
images/icons), then lets you ask rules questions in a terminal chat.

## How it works

No RAG, no vector database: rulebooks easily fit in the model's context,
and that is what makes the tool accurate.

```mermaid
flowchart LR
    subgraph ingest["rulebook ingest  (once per game)"]
        direction LR
        PDF["📄 Rulebook PDF<br/>text + images"] --> P1["Pass 1<br/>Claude Opus 5.5<br/>exhaustive extraction"]
        P1 --> P2["Pass 2<br/>review against the PDF<br/>fixes · edge cases"]
    end

    P2 --> KB["games/&lt;game&gt;/<br/>rules.md<br/>edge-cases.md<br/>meta.json"]

    subgraph chat["rulebook chat / serve"]
        direction LR
        SP["System prompt<br/>(prompt caching)"] --> REF["🧑‍⚖️ Referee answer<br/>rule + page cited"]
        Q["❓ Rules question"] --> REF
    end

    KB --> SP
```

1. **Ingestion** (`rulebook ingest`) — the PDF is sent as-is to
   Claude Opus 5.5, which sees each page as text + image (so it reads
   icons, diagrams and illustrated examples). Two passes:
   - *Pass 1*: exhaustive, structured extraction of the rules in markdown,
     with a dedicated icons section and source pages `[p. X]`.
   - *Pass 2*: review of the PDF against the extraction — corrections,
     rules carried only by images, edge cases, common mistakes.

   Output in `games/<game>/`: `rules.md`, `edge-cases.md`, `meta.json`.

2. **Chat** (`rulebook chat`) — the full knowledge base is loaded into the
   system prompt with *prompt caching*: the first question pays for the
   loading, the following ones read from the cache (~10% of the price).
   The model answers as a referee, citing the rule and its page.

## Requirements

- `uv` (already installed on the machine).
- An Anthropic API key: `export ANTHROPIC_API_KEY=...` or `ant auth login`.

## Usage

```bash
cd ~/Projects/Lab/rulebook
uv sync                                        # once

uv run rulebook ingest ~/Downloads/narak-rules.pdf --name "Lost Ruins of Arnak"
uv run rulebook list
uv run rulebook chat lost-ruins-of-arnak
```

In the chat: `/reset` clears the conversation, `/quit` (or Ctrl-D) exits.

### Local web chat

```bash
uv run rulebook serve          # http://127.0.0.1:8321
```

Same engine as the terminal chat, in the browser: game selector, streaming
responses with markdown rendering, page-side history ("Reset" button). The
server reads `games/` live — a new ingestion shows up on page reload,
without restarting.

### `--pdf` verification mode

```bash
uv run rulebook chat lost-ruins-of-arnak --pdf
```

Adds the original PDF to the context: the model can double-check directly
in the rulebook when the written reference is not enough. First turn is
more expensive (the whole PDF as input), then cached.

## Costs (order of magnitude)

With Claude Opus 5.5 ($4 / M input tokens, $20 / M output tokens):

- Ingesting a 30–40 page rulebook: ≈ $1 to $2 (two full passes).
- A chat question: a few cents (the rulebook is served from the cache
  after the first question).

The number of tokens consumed is displayed after each call.

A server-side fallback (`fallbacks: "default"`) is enabled: if a safety
classifier refuses a request, it is automatically replayed on a fallback
model within the same call. Remove `FALLBACKS` in `rulebook/config.py` to
disable it.

## Limitations

- 600-page / 500 MB PDF maximum (API limits) — far beyond any rulebook.
- The uploaded PDF stays stored on the API side (Files API) and is reused
  by the `--pdf` mode; it can be deleted via the API if needed.
