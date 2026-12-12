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

### Benchmarks

```bash
uv run rulebook eval re2                       # full run (~$1)
uv run rulebook eval re2 --limit 2             # smoke test
uv run rulebook eval --compare evals/runs/A.json evals/runs/B.json
```

```mermaid
flowchart LR
    GD["📋 games/&lt;game&gt;/golden.yaml<br/>questions · key points<br/>expected pages"] --> REF

    subgraph eval["rulebook eval  (per question)"]
        direction LR
        REF["🧑‍⚖️ Referee answer<br/>same engine as chat<br/>(shared prompt cache)"] --> CIT["Mechanical check<br/>[p. X] citations"]
        REF --> J["LLM judge<br/>Claude Sonnet 5.5<br/>covered · missing · contradicted"]
        CIT --> V["pass · partial · fail"]
        J --> V
    end

    V --> RUN["evals/runs/&lt;timestamp&gt;-&lt;game&gt;.json<br/>config snapshot + token counts"]
    RUN --> CMP["eval --compare<br/>run A vs run B"]
```

Each game can have a golden dataset (`games/<game>/golden.yaml`): real player
questions with human-verified key points and expected page citations. A first
draft can be generated with `rulebook golden <game>` (from the extracted
knowledge base), then reviewed by hand against the physical rulebook. The
`eval` command asks each question through the same engine as the chat (one
shot, shared prompt cache), then grades the answer in two layers: a mechanical
check of the `[p. X]` citations, and an LLM judge (Claude Sonnet 5.5) that
scores each key point as covered, missing or contradicted. Results land in
`evals/runs/<timestamp>-<game>.json` with a config snapshot and token counts,
so two runs (e.g. Opus vs Sonnet as the referee) can be compared with
`--compare`.

## Backends

By default rulebook calls the Anthropic API directly (`anthropic` SDK, billed
in API credits). Two other backends are available:

- `claude` (for `chat` and `eval`) routes requests through Claude Code in
  headless mode (`claude -p`), so they are covered by a Claude subscription
  (Pro/Max) instead of API credits;
- `openai` (for `ingest`, `chat` and `eval`) calls the OpenAI API
  (`OPENAI_API_KEY`), mainly to benchmark the pipeline on other models:
  `claude-opus-5-5` / `claude-sonnet-5-5` are mapped to `gpt-6.2-astra` /
  `gpt-6.2-sol` (see `OPENAI_MODEL` in `rulebook/config.py`).

```bash
uv run rulebook chat re2 --backend claude
uv run rulebook eval re2 --backend openai
export RULEBOOK_BACKEND=claude                 # or set it once
```

Requirements and caveats:

- Claude Code must be installed and logged in with the claude.ai account
  (`/login`). The subprocess strips `ANTHROPIC_API_KEY` from its environment,
  because a key would silently take precedence over the subscription login.
- Chat answers are not streamed on these backends, and `--pdf` mode remains
  Anthropic-API-only. `ingest` works on `api` and `openai` (both expose a
  files API for the PDF) but not on `claude`: there is no way to hand a PDF
  to `claude -p`.
- The dollar amounts shown are Claude Code's client-side tracking, not a
  bill — subscription usage counts against the plan's rate limits.
- Anthropic requires an API key for products built for third parties; the
  `claude` backend is meant for personal use of one's own subscription.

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
