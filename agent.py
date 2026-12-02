import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError

ROOT = Path(__file__).resolve().parent
LOG_FILE = ROOT / "conversation_log.csv"
API_URL = os.getenv("INVENTORY_API_URL", "http://127.0.0.1:8000").rstrip("/")
SYSTEM_PROMPT = (
    "You are a coffee shop inventory assistant. Use tools for inventory facts and changes. "
    "There can be multiple locations. Before changing stock, list inventory to identify the "
    "correct product ID and location; ask the user if the product or location is ambiguous. "
    "Use positive deltas for deliveries and negative deltas for sales. Never claim an action "
    "succeeded if a tool reports an error. When creating a product, ask for any missing name, "
    "quantity, unit, or location. Answer clearly and include units and locations."
)


def tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


TOOLS = [
    tool("list_inventory", "List all products and their IDs, stock, units and locations.", {}, []),
    tool(
        "add_product", "Register a new product at a specific location.",
        {
            "name": {"type": "string", "description": "Product name"},
            "quantity": {"type": "number", "description": "Initial non-negative quantity"},
            "unit": {"type": "string", "description": "Unit of measure, e.g. bags or liters"},
            "location": {"type": "string", "description": "Store location"},
        },
        ["name", "quantity", "unit", "location"],
    ),
    tool(
        "update_stock", "Apply a stock change to a product ID: positive for deliveries, negative for sales.",
        {
            "product_id": {"type": "integer", "description": "ID obtained from the inventory"},
            "delta": {"type": "number", "description": "Amount to add or subtract"},
        },
        ["product_id", "delta"],
    ),
    tool(
        "inventory_alerts", "List products with quantity strictly below the threshold (default 10).",
        {"threshold": {"type": "number", "description": "Non-negative low-stock threshold"}},
        [],
    ),
]


def log_event(actor: str, message: str, tool_call: str = "") -> None:
    with LOG_FILE.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["actor", "message", "tool_call", "timestamp"])
        if file.tell() == 0:
            writer.writeheader()
        writer.writerow({
            "actor": actor,
            "message": message,
            "tool_call": tool_call,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })


def api_request(method: str, path: str, data: dict | None = None) -> str:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(API_URL + path, data=body, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=15) as response:
            return response.read().decode("utf-8")
    except HTTPError as exc:
        return json.dumps({"error": f"Inventory API returned HTTP {exc.code}", "detail": exc.read().decode("utf-8")})
    except (URLError, TimeoutError, OSError) as exc:
        return json.dumps({"error": f"Inventory API request failed: {exc}. The operation may not have completed; check inventory before retrying."})


def execute_tool(name: str, arguments: str) -> str:
    try:
        args = json.loads(arguments)
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be a JSON object")
        if name == "list_inventory" and not args:
            return api_request("GET", "/inventory")
        if name == "inventory_alerts" and set(args) <= {"threshold"}:
            query = "?" + urlencode(args) if args else ""
            return api_request("GET", "/inventory/alerts" + query)
        if name == "add_product" and set(args) == {"name", "quantity", "unit", "location"}:
            return api_request("POST", "/inventory", args)
        if name == "update_stock" and set(args) == {"product_id", "delta"}:
            product_id = args["product_id"]
            if isinstance(product_id, bool) or not isinstance(product_id, int):
                raise ValueError("product_id must be an integer")
            return api_request("PATCH", f"/inventory/{product_id}", {"delta": args["delta"]})
        raise ValueError(f"Unknown tool or invalid arguments: {name}")
    except (json.JSONDecodeError, ValueError) as exc:
        return json.dumps({"error": str(exc)})


def respond(client: OpenAI, history: list[dict], user_message: str, model: str) -> str:
    history.append({"role": "user", "content": user_message})
    log_event("user", user_message)
    for _ in range(20):
        response = client.chat.completions.create(model=model, messages=history, tools=TOOLS)
        message = response.choices[0].message
        history.append(message.model_dump(exclude_none=True))
        if not message.tool_calls:
            answer = message.content or "The model returned an empty response."
            log_event("agent", answer)
            return answer
        if message.content:
            log_event("agent", message.content)
        for call in message.tool_calls:
            name, arguments = call.function.name, call.function.arguments
            log_event("agent", arguments, name)
            result = execute_tool(name, arguments)
            log_event("tool", result, name)
            history.append({"role": "tool", "tool_call_id": call.id, "content": result})
    answer = "Stopped after 20 tool rounds; please check inventory before trying again."
    log_event("agent", answer)
    return answer


def main() -> None:
    load_dotenv(ROOT / ".env")
    # Read the URL after loading the environment file.
    global API_URL
    API_URL = os.getenv("INVENTORY_API_URL", API_URL).rstrip("/")
    key = os.getenv("GROQ_API_KEY")
    if not key:
        raise SystemExit("Set GROQ_API_KEY in .env before starting the agent.")
    try:
        with urlopen(API_URL + "/inventory", timeout=5) as response:
            if response.status != 200:
                raise SystemExit("Inventory API is not ready.")
    except (URLError, TimeoutError, OSError) as exc:
        raise SystemExit(f"Start the inventory API first: {exc}") from exc
    client = OpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", timeout=30, max_retries=0)
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    history = [{"role": "system", "content": SYSTEM_PROMPT}]
    print("Inventory assistant ready. Type 'exit' to quit.")
    while True:
        try:
            text = input("You: ").strip()
            if text.lower() in {"exit", "quit"}:
                break
            if not text:
                continue
            print("Agent:", respond(client, history, text, model))
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break
        except OpenAIError as exc:
            # A failed model request may leave an incomplete turn; start a new session.
            log_event("agent", f"Model request failed: {exc}")
            print(f"Agent: Model request failed: {exc}. Restart the agent to try again.")
            break


if __name__ == "__main__":
    main()
