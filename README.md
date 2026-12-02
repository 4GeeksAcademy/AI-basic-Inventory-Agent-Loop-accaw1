# Coffee Shop Inventory Agent

A FastAPI inventory API and a manually implemented, tool-calling Groq assistant. Inventory is stored in `products.csv`; the CLI appends each user message, assistant response or tool call, and tool result to `conversation_log.csv`.

## Setup

Install Python 3.15 and [uv](https://docs.astral.sh/uv/getting-started/installation/), then run `uv sync`. Create a `.env` file in the project root:

```dotenv
GROQ_API_KEY=your_key_here
# Optional:
# GROQ_MODEL=openai/gpt-oss-120b
# INVENTORY_API_URL=http://127.0.0.1:8000
```

Keep `.env` private; it is ignored by Git. A Groq API key and network access are required for the agent.

## Run

Open two terminals in the project directory:

```bash
# Terminal 1: start the API first
uv run uvicorn api.app:app --reload
```

```bash
# Terminal 2
uv run python agent.py
```

Try “Add oat milk at Downtown, 30 liters”, “We sold 12 liters of oat milk at Downtown”, or “What is running low?”. The assistant asks for clarification when it cannot identify the location. Type `exit`, or press Ctrl+C, to stop the agent; then stop the API with Ctrl+C. A new agent session starts with fresh in-memory context, while the CSV log retains prior sessions.

## API

- `GET /inventory`: list all products.
- `POST /inventory`: create a product, e.g. `{"name":"Oat milk","quantity":30,"unit":"liters","location":"Downtown"}`. Location defaults to `Main` if omitted.
- `PATCH /inventory/{product_id}`: change stock, e.g. `{"delta":-12}`. Stock cannot go negative.
- `GET /inventory/alerts?threshold=10`: products strictly below the threshold; the default is 10.

Products with the same name can exist at different locations, but not twice at the same location. Quantities can be fractional. Interactive API documentation is available at `http://127.0.0.1:8000/docs`. `INVENTORY_FILE` can override the default root `products.csv` path for the API.

Run one API process/worker: writes are protected within a process and replaced atomically, but concurrent processes do not share a lock. Back up `products.csv` and `conversation_log.csv` as needed; the latter is ignored by Git because it can contain private conversation data. This local API has no authentication and should not be exposed publicly.

## Tests

```bash
uv run python -m unittest discover -s tests -v
```
