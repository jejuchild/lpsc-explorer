#!/usr/bin/env python3
"""Generate concise academic titles from summaries using Groq."""

import json
import os
import time
from pathlib import Path
import requests

DATA_DIR = Path(__file__).parent.parent / "data"
TALKS_DIR = DATA_DIR / "talks"
GROQ_API_KEY = os.environ.get('GROQ_API_KEY')
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def call_groq(prompt: str) -> str:
    r = requests.post(GROQ_URL,
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": "llama-3.1-8b-instant",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "max_tokens": 100
        }, timeout=30)
    if r.status_code == 429:
        raise Exception("rate_limit")
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


def generate_title(summary: str, tags: list, speaker: str) -> str:
    prompt = f"""Generate a concise academic talk title (under 15 words) from this summary.
Return ONLY the title, nothing else. No quotes, no prefix.

Summary: {summary}
Topics: {', '.join(tags) if tags else 'planetary science'}

Title:"""
    title = call_groq(prompt)
    # Clean up
    title = title.strip('"\'').strip()
    # Remove "Title:" prefix if model adds it
    if title.lower().startswith('title:'):
        title = title[6:].strip()
    return title


def main():
    with open(DATA_DIR / 'talks.json') as f:
        index = json.load(f)

    print(f"Retitling {len(index)} talks...\n")
    errors = 0

    for i, entry in enumerate(index):
        summary = entry.get('summary', '')
        if not summary:
            continue

        print(f"[{i+1}/{len(index)}] ", end="", flush=True)

        try:
            new_title = generate_title(summary, entry.get('tags', []), entry.get('speaker', ''))

            old_title = entry['title']
            entry['title'] = new_title

            # Update individual talk file too
            talk_path = TALKS_DIR / f"{entry['id']}.json"
            with open(talk_path) as f:
                talk = json.load(f)
            talk['title'] = new_title
            with open(talk_path, 'w', encoding='utf-8') as f:
                json.dump(talk, f, ensure_ascii=False, indent=2)

            print(f"{new_title[:70]}")
            time.sleep(0.4)

        except Exception as e:
            errors += 1
            print(f"ERROR: {e}")
            if "rate_limit" in str(e):
                with open(DATA_DIR / 'talks.json', 'w', encoding='utf-8') as f:
                    json.dump(index, f, ensure_ascii=False, indent=2)
                print("  Rate limited, waiting 60s...")
                time.sleep(60)
            if errors > 10:
                break

    with open(DATA_DIR / 'talks.json', 'w', encoding='utf-8') as f:
        json.dump(index, f, ensure_ascii=False, indent=2)

    print(f"\nDone! Retitled {len(index) - errors} talks.")


if __name__ == '__main__':
    main()
