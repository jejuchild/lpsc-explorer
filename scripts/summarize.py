#!/usr/bin/env python3
"""
LPSC Talks Explorer — Summarization via Groq API (free, fast)
Generates summaries and key takeaways for each talk.
Run: python scripts/summarize.py
"""

import json
import os
import sys
import time
from pathlib import Path
import requests

DATA_DIR = Path(__file__).parent.parent / "data"
TALKS_DIR = DATA_DIR / "talks"

GROQ_API_KEY = os.environ.get('GROQ_API_KEY')
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "llama-3.1-8b-instant"  # Fast model for batch summarization

def call_groq(prompt: str, max_tokens: int = 800) -> str:
    r = requests.post(GROQ_URL,
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3,
            "max_tokens": max_tokens
        },
        timeout=60
    )
    if r.status_code == 429:
        raise Exception("rate_limit")
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def summarize_talk(talk: dict) -> tuple[str, list[str]]:
    # Use first 2500 words to fit context
    text = ' '.join(talk['transcript_cleaned'].split()[:2500])

    prompt = f"""Summarize this scientific talk from the Lunar and Planetary Science Conference (LPSC).

Speaker: {talk.get('speaker', 'Unknown')}
Topics: {', '.join(talk.get('tags', [])) or 'Planetary science'}

Transcript:
{text}

Respond EXACTLY in this format (no other text):
SUMMARY: [2-3 sentence summary of the main finding/argument]

TAKEAWAYS:
- [key point 1]
- [key point 2]
- [key point 3]
- [key point 4 if relevant]
- [key point 5 if relevant]

Be specific and technical. Use actual scientific terms from the talk."""

    response = call_groq(prompt)

    summary = ""
    takeaways = []

    if "SUMMARY:" in response:
        parts = response.split("TAKEAWAYS:")
        summary = parts[0].replace("SUMMARY:", "").strip()
        if len(parts) > 1:
            takeaways = [
                line.strip().lstrip('- •*').strip()
                for line in parts[1].strip().split('\n')
                if line.strip() and (line.strip().startswith(('-', '•', '*')) or line.strip()[0].isdigit())
            ]
            # Clean numbered items
            takeaways = [t.lstrip('0123456789.) ').strip() for t in takeaways if len(t) > 5]
    else:
        summary = response[:500]

    return summary, takeaways[:5]


def main():
    if not GROQ_API_KEY:
        print("ERROR: GROQ_API_KEY not set")
        sys.exit(1)

    index_path = DATA_DIR / 'talks.json'
    with open(index_path) as f:
        index = json.load(f)

    total = len(index)
    done = sum(1 for e in index if e.get('summary'))
    print(f"=== Summarizing {total} talks ({done} already done) ===\n")

    batch_count = 0
    errors = 0

    for i, entry in enumerate(index):
        if entry.get('summary') and entry['summary'].strip():
            continue

        talk_path = TALKS_DIR / f"{entry['id']}.json"
        with open(talk_path) as f:
            talk = json.load(f)

        print(f"[{i+1}/{total}] {entry['id'][:20]}...", end=" ", flush=True)

        try:
            summary, takeaways = summarize_talk(talk)
            talk['summary'] = summary
            talk['key_takeaways'] = takeaways
            entry['summary'] = summary
            entry['key_takeaways'] = takeaways

            with open(talk_path, 'w', encoding='utf-8') as f:
                json.dump(talk, f, ensure_ascii=False, indent=2)

            print(f"OK ({len(summary)} chars, {len(takeaways)} takeaways)")
            batch_count += 1

            # Save index every 20 talks
            if batch_count % 20 == 0:
                with open(index_path, 'w', encoding='utf-8') as f:
                    json.dump(index, f, ensure_ascii=False, indent=2)
                print(f"  [checkpoint saved: {batch_count} new summaries]")

            # 8b model has higher rate limit
            time.sleep(0.5)

        except Exception as e:
            errors += 1
            err_str = str(e)
            if "rate_limit" in err_str:
                print("RATE LIMITED — waiting 60s...")
                # Save progress
                with open(index_path, 'w', encoding='utf-8') as f:
                    json.dump(index, f, ensure_ascii=False, indent=2)
                time.sleep(60)
            else:
                print(f"ERROR: {err_str[:80]}")
                if errors > 10:
                    print("Too many errors, stopping.")
                    break

    # Final save
    with open(index_path, 'w', encoding='utf-8') as f:
        json.dump(index, f, ensure_ascii=False, indent=2)

    done_final = sum(1 for e in index if e.get('summary'))
    print(f"\n=== Done! {done_final}/{total} summarized ({batch_count} new) ===")


if __name__ == '__main__':
    main()
