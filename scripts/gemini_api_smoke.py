"""Run a small interactive Gemini chat using the local .env key."""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        from dotenv import load_dotenv
    except ImportError:
        load_dotenv = None
    if load_dotenv:
        load_dotenv(PROJECT_ROOT / ".env")

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print(
            "GEMINI_API_KEY is missing. Add it to your local .env file and install the project requirements, "
            "or export GEMINI_API_KEY in your shell.",
            file=sys.stderr,
        )
        return 1

    try:
        from google import genai
    except ImportError:
        print(
            "The Gemini SDK is not installed. Run: pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    model = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    client = genai.Client(api_key=api_key)
    previous_interaction_id = None
    print(f"Gemini chat using {model}. Type 'exit' or 'quit' to end.\n")

    while True:
        try:
            question = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nChat ended.")
            break

        if not question:
            continue
        if question.lower() in {"exit", "quit"}:
            print("Chat ended.")
            break

        request_args = {"model": model, "input": question}
        if previous_interaction_id:
            request_args["previous_interaction_id"] = previous_interaction_id

        interaction = None
        for attempt, delay in enumerate((0, 2, 5), start=1):
            if delay:
                print(
                    f"Gemini is temporarily unavailable. Retrying in {delay} seconds "
                    f"(attempt {attempt}/3)...",
                    file=sys.stderr,
                )
                time.sleep(delay)
            try:
                interaction = client.interactions.create(**request_args)
                break
            except Exception as error:
                status_code = getattr(error, "code", None) or getattr(error, "status_code", None)
                if status_code is None:
                    match = re.search(r"Error code:\s*(\d{3})", str(error))
                    status_code = int(match.group(1)) if match else None

                if status_code not in {500, 502, 503, 504} or attempt == 3:
                    print(
                        f"Gemini API request failed ({type(error).__name__}): {error}\n"
                        "Your chat is still open; you can try the question again shortly.",
                        file=sys.stderr,
                    )
                    break

        if interaction is None:
            continue

        answer = getattr(interaction, "output_text", None)
        if not answer:
            print("Gemini returned no text for that turn. Try another question.\n", file=sys.stderr)
            continue

        previous_interaction_id = interaction.id
        print(f"Gemini: {answer}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
