#!/usr/bin/env python3
"""
LPSC Talks Explorer — Data Processing Pipeline
Splits session transcripts into individual talks, cleans text, and generates metadata.
Run: python scripts/process.py
"""

import json
import re
import os
import html
from pathlib import Path
from collections import Counter

RAW_DIR = Path(__file__).parent.parent / "raw"
DATA_DIR = Path(__file__).parent.parent / "data"
TALKS_DIR = DATA_DIR / "talks"


def clean_text(text: str) -> str:
    """Clean speech-to-text artifacts."""
    # Decode HTML entities
    text = html.unescape(text)
    # Remove repeated stutters like "t-the", "im-important"
    text = re.sub(r'\b(\w+)-\1', r'\1', text)
    # Remove standalone stutters like "t-for", "li-light"
    text = re.sub(r'\b\w{1,2}-(\w{3,})\b', r'\1', text)
    # Clean filler words at sentence starts
    text = re.sub(r'(?<=[.!?])\s+(Uh,?|Um,?|So,?|Yeah\.?)\s+', ' ', text)
    # Remove leading fillers
    text = re.sub(r'^(Uh,?|Um,?)\s+', '', text)
    # Normalize whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    # Fix common patterns
    text = text.replace(' .', '.').replace(' ,', ',')
    return text


def split_into_paragraphs(text: str) -> list[str]:
    """Split long text into readable paragraphs (~150-200 words each)."""
    sentences = re.split(r'(?<=[.!?])\s+', text)
    paragraphs = []
    current = []
    word_count = 0

    for sentence in sentences:
        words = len(sentence.split())
        if word_count + words > 180 and current:
            paragraphs.append(' '.join(current))
            current = [sentence]
            word_count = words
        else:
            current.append(sentence)
            word_count += words

    if current:
        paragraphs.append(' '.join(current))

    return paragraphs


def detect_talk_boundaries(text: str) -> list[dict]:
    """Detect individual talk boundaries within a session transcript."""
    # Patterns that indicate a new talk starting
    intro_patterns = [
        # Chair introducing a speaker
        r"(?:our |the )?(?:first|next|second|third|fourth|fifth|sixth|seventh|eighth) (?:talk|speaker|presentation)",
        r"(?:let me |I(?:'ll| will) )introduce",
        r"(?:will be |is )(?:given|presented) by",
        r"take it away",
        r"(?:go ahead|you(?:'re| are) up|the floor is yours)",
        # Speaker starting their talk
        r"(?:thank you (?:very much|everyone|all)|thanks (?:very much|everyone))[.,]?\s+(?:so |)[A-Z]",
        r"good (?:morning|afternoon|evening)[.,]?\s+(?:my name is|I'm |I am )",
    ]

    combined_pattern = '|'.join(f'({p})' for p in intro_patterns)

    # Find all potential boundaries
    matches = []
    for m in re.finditer(combined_pattern, text, re.IGNORECASE):
        matches.append(m.start())

    if not matches:
        # No clear boundaries — treat entire text as one talk
        return [{"start": 0, "end": len(text), "text": text}]

    # Build segments
    segments = []

    # Include preamble (chair's opening) as first segment if it's substantial
    if matches[0] > 500:
        segments.append({
            "start": 0,
            "end": matches[0],
            "text": text[:matches[0]].strip(),
            "is_preamble": True
        })

    for i, start in enumerate(matches):
        end = matches[i + 1] if i + 1 < len(matches) else len(text)
        segment_text = text[start:end].strip()

        # Skip short segments (transitions, intros — real talks are 800+ chars)
        if len(segment_text) < 800:
            continue

        segments.append({
            "start": start,
            "end": end,
            "text": segment_text,
            "is_preamble": False
        })

    # If splitting produced nothing useful, return the whole thing
    if not segments:
        return [{"start": 0, "end": len(text), "text": text}]

    return segments


def extract_title_and_speaker(segment_text: str, full_text: str, segment_start: int) -> tuple[str, str]:
    """Try to extract talk title and speaker name from context."""
    # Look in the text BEFORE this segment for the chair's introduction
    context_before = full_text[max(0, segment_start - 800):segment_start]
    # Also look at the intro portion of the segment itself
    segment_intro = segment_text[:600]

    speaker = "Unknown Speaker"
    title = ""

    # === Speaker extraction ===
    # 1. From chair introduction (before segment)
    speaker_patterns_before = [
        r"(?:given|presented) by\s+([A-Z][a-z]+ [A-Z][a-z]+(?:\s[A-Z][a-z]+)?)",
        r"(?:next speaker|our speaker|our next)[,:\s]+([A-Z][a-z]+ [A-Z][a-z]+)",
        r"(?:introduce|introducing)\s+([A-Z][a-z]+ [A-Z][a-z]+)",
        r"(?:take it away|go ahead)[,\s]+([A-Z][a-z]+)",
        r"talk (?:by|from)\s+([A-Z][a-z]+ [A-Z][a-z]+)",
    ]
    for pattern in speaker_patterns_before:
        m = re.search(pattern, context_before)
        if m:
            speaker = m.group(1).strip().rstrip('.,')
            break

    # 2. Speaker self-intro (within segment)
    if speaker == "Unknown Speaker":
        name_patterns = [
            r"(?:I'm|I am|my name is)\s+([A-Z][a-z]+ [A-Z][a-z]+(?:\s[A-Z][a-z]+)?)",
        ]
        for pattern in name_patterns:
            m = re.search(pattern, segment_intro)
            if m:
                speaker = m.group(1).strip().rstrip('.,')
                break

    # === Title extraction ===
    # 1. Explicit title mentions (highest priority)
    title_patterns = [
        r"titled?\s+[\"']?(.+?)[\"']?(?:\.\s|\.\s*$|,\s+(?:which|and|by|presented|given))",
        r"talk (?:on|about|entitled)\s+[\"']?(.+?)[\"']?(?:\.\s|\.\s*$|,\s+(?:which|and|by))",
        r"(?:presentation|paper) (?:on|about|entitled)\s+[\"']?(.+?)[\"']?(?:\.\s|\.\s*$)",
    ]
    search_text = context_before + " " + segment_intro
    for pattern in title_patterns:
        m = re.search(pattern, search_text, re.IGNORECASE)
        if m:
            title = m.group(1).strip().rstrip('.,')
            if len(title) > 15:  # Minimum meaningful title length
                break
            title = ""

    # 2. Fallback: first substantial, non-greeting sentence
    if not title:
        skip_words = ['thank you', 'thanks', 'good morning', 'good afternoon',
                       'good evening', 'hello', 'hi everyone', 'hi there',
                       'can everyone', 'everybody', 'all right', 'okay',
                       'our next', 'the next', 'first talk', 'let me']
        first_sentences = re.split(r'(?<=[.!?])\s+', segment_text[:800])
        for sent in first_sentences:
            sent_lower = sent.lower().strip()
            if any(sent_lower.startswith(skip) for skip in skip_words):
                continue
            if len(sent) < 25:
                continue
            # Good candidate — trim to reasonable title length
            title = sent[:150].rstrip('.,')
            if len(sent) > 150:
                title += '...'
            break

    if not title:
        # Last resort: use a portion of the text
        words = segment_text.split()[:20]
        title = ' '.join(words) + '...'

    return title, speaker


def detect_qa_sections(text: str) -> list[dict]:
    """Detect Q&A sections in the transcript."""
    qa_patterns = [
        r"(?:Q&A|question(?:s)?\s+(?:and|&)\s+answer|open it up for questions|any questions)",
        r"(?:thank you|thanks)[.,]\s+(?:we(?:'ll| will) (?:now |)(?:open|take|have)|let's (?:open|take))\s+(?:it up for |some )?questions",
        r"(?:questions? for|who has a question|does anyone have)",
    ]

    combined = '|'.join(f'({p})' for p in qa_patterns)

    sections = []
    for m in re.finditer(combined, text, re.IGNORECASE):
        # Q&A typically runs from detection point to next major transition or end
        start = m.start()
        # Look for end markers
        end_match = re.search(
            r"(?:(?:next|our next) (?:talk|speaker|presentation)|thank you (?:all |very much )?for (?:your|the) questions|let's move on|moving on)",
            text[start + 50:],
            re.IGNORECASE
        )
        end = start + 50 + end_match.start() if end_match else min(start + 3000, len(text))

        sections.append({
            "start_char": start,
            "end_char": end,
            "text": text[start:end].strip()
        })

    return sections


def extract_topics(text: str) -> list[str]:
    """Extract topic tags from transcript content."""
    topic_keywords = {
        "Mars": [r"\bmars\b", r"\bmartian\b"],
        "Moon": [r"\bmoon\b", r"\blunar\b", r"\bselenology\b"],
        "Asteroid": [r"\basteroid\b", r"\bbennu\b", r"\bryugu\b", r"\bvesta\b", r"\bceres\b"],
        "Comet": [r"\bcomet\b", r"\bcometary\b"],
        "Venus": [r"\bvenus\b", r"\bvenusian\b"],
        "Mercury": [r"\bmercury\b(?!.*thermometer)"],
        "Jupiter": [r"\bjupiter\b", r"\bjovian\b"],
        "Saturn": [r"\bsaturn\b"],
        "Titan": [r"\btitan\b"],
        "Europa": [r"\beuropa\b"],
        "Enceladus": [r"\benceladus\b"],
        "Pluto": [r"\bpluto\b"],
        "Meteorite": [r"\bmeteorit\w+\b", r"\bchondrit\w+\b"],
        "Sample Return": [r"\bsample return\b", r"\breturned sample\b"],
        "Crater": [r"\bcrater\b", r"\bimpact\b"],
        "Volcanism": [r"\bvolcan\w+\b", r"\blava\b", r"\bmagma\b"],
        "Water/Ice": [r"\bwater ice\b", r"\bground ice\b", r"\bpermafrost\b", r"\bice\b"],
        "Mineralogy": [r"\bmineral\w+\b", r"\bolivin\w+\b", r"\bpyroxen\w+\b", r"\bfeldspar\b"],
        "Spectroscopy": [r"\bspectroscop\w+\b", r"\bspectr\w+\b"],
        "Remote Sensing": [r"\bremote sensing\b", r"\borbiter\b"],
        "Geomorphology": [r"\bgeomorpholog\w+\b", r"\btopograph\w+\b"],
        "Astrobiology": [r"\bastrobiolog\w+\b", r"\bbiosignature\b", r"\bhabitab\w+\b"],
        "Early Solar System": [r"\bearly solar system\b", r"\bCAI\b", r"\bchondrule\b", r"\bprotoplanetary\b"],
        "Exoplanet": [r"\bexoplanet\b"],
        "Mission": [r"\bmission\b", r"\bNASA\b", r"\bESA\b", r"\bJAXA\b"],
        "InSight": [r"\binsight\b"],
        "Perseverance": [r"\bperseverance\b", r"\bjezero\b"],
        "Curiosity": [r"\bcuriosity\b", r"\bgale crater\b"],
        "OSIRIS-REx": [r"\bosiris.?rex\b"],
        "Hayabusa": [r"\bhayabusa\b"],
    }

    text_lower = text.lower()
    found_tags = []

    for tag, patterns in topic_keywords.items():
        count = 0
        for p in patterns:
            count += len(re.findall(p, text_lower))
        if count >= 2:  # At least 2 mentions to qualify as a topic
            found_tags.append(tag)

    return found_tags[:8]  # Max 8 tags per talk


def process_session(session_file: Path) -> list[dict]:
    """Process a single session file into individual talks."""
    session_id = session_file.stem
    raw_text = session_file.read_text(encoding='utf-8', errors='replace')

    if len(raw_text.strip()) < 100:
        print(f"  Skipping {session_id}: too short ({len(raw_text)} chars)")
        return []

    # Split into individual talks
    segments = detect_talk_boundaries(raw_text)

    talks = []
    for i, segment in enumerate(segments):
        if segment.get('is_preamble'):
            continue  # Skip chair's opening remarks

        text = segment['text']
        cleaned = clean_text(text)

        if len(cleaned) < 500:
            continue

        word_count = len(cleaned.split())
        # Real 10-min talks are ~1200-1800 words. Filter out Q&A fragments.
        if word_count < 400:
            continue

        # Skip segments that look like Q&A or transitions (not real talks)
        first_100_lower = cleaned[:200].lower()
        qa_indicators = ['any questions', 'q&a', 'question for', 'do you mind',
                         'i was curious', "i'd like to hear", 'can you clarify',
                         'what about', 'how does that']
        is_qa = sum(1 for q in qa_indicators if q in first_100_lower)
        if is_qa >= 1 and word_count < 800:
            continue

        title, speaker = extract_title_and_speaker(text, raw_text, segment['start'])
        tags = extract_topics(cleaned)
        qa_sections = detect_qa_sections(text)
        paragraphs = split_into_paragraphs(cleaned)

        word_count = len(cleaned.split())

        talk = {
            "id": f"{session_id}-{i:03d}",
            "session_id": session_id,
            "talk_index": i,
            "title": title,
            "speaker": speaker,
            "tags": tags,
            "transcript_cleaned": cleaned,
            "transcript_original": text,
            "paragraphs": paragraphs,
            "qa_sections": qa_sections,
            "word_count": word_count,
            "estimated_duration_min": round(word_count / 150),  # ~150 wpm speaking rate
            "summary": "",  # Filled by summarize.py
            "key_takeaways": [],  # Filled by summarize.py
        }

        talks.append(talk)

    return talks


def compute_related_talks(all_talks: list[dict]) -> None:
    """Compute related talks based on tag similarity."""
    for talk in all_talks:
        talk_tags = set(talk['tags'])
        if not talk_tags:
            talk['related_talk_ids'] = []
            continue

        scores = []
        for other in all_talks:
            if other['id'] == talk['id']:
                continue
            other_tags = set(other['tags'])
            if not other_tags:
                continue
            # Jaccard similarity
            intersection = len(talk_tags & other_tags)
            union = len(talk_tags | other_tags)
            if intersection > 0:
                scores.append((other['id'], intersection / union))

        scores.sort(key=lambda x: x[1], reverse=True)
        talk['related_talk_ids'] = [s[0] for s in scores[:5]]


def main():
    print("=== LPSC Talks Explorer — Data Processing ===\n")

    session_files = sorted(RAW_DIR.glob("*.txt"))
    print(f"Found {len(session_files)} session files\n")

    all_talks = []

    for sf in session_files:
        print(f"Processing {sf.name}...")
        talks = process_session(sf)
        print(f"  → {len(talks)} talks extracted")
        all_talks.append((sf.stem, talks))

    # Flatten
    flat_talks = [t for _, talks in all_talks for t in talks]

    print(f"\n=== Total: {len(flat_talks)} talks from {len(session_files)} sessions ===\n")

    # Compute related talks
    print("Computing related talks...")
    compute_related_talks(flat_talks)

    # Save individual talk files
    TALKS_DIR.mkdir(parents=True, exist_ok=True)
    for talk in flat_talks:
        talk_path = TALKS_DIR / f"{talk['id']}.json"
        with open(talk_path, 'w', encoding='utf-8') as f:
            json.dump(talk, f, ensure_ascii=False, indent=2)

    # Save index (lightweight, for listing)
    index = []
    for talk in flat_talks:
        index.append({
            "id": talk['id'],
            "session_id": talk['session_id'],
            "title": talk['title'],
            "speaker": talk['speaker'],
            "tags": talk['tags'],
            "summary": talk['summary'],
            "key_takeaways": talk['key_takeaways'],
            "word_count": talk['word_count'],
            "estimated_duration_min": talk['estimated_duration_min'],
        })

    with open(DATA_DIR / 'talks.json', 'w', encoding='utf-8') as f:
        json.dump(index, f, ensure_ascii=False, indent=2)

    # Collect all tags with counts
    tag_counter = Counter()
    for talk in flat_talks:
        for tag in talk['tags']:
            tag_counter[tag] += 1

    tags_list = [{"name": tag, "count": count} for tag, count in tag_counter.most_common()]
    with open(DATA_DIR / 'tags.json', 'w', encoding='utf-8') as f:
        json.dump(tags_list, f, ensure_ascii=False, indent=2)

    # Stats
    print(f"Talks saved to {TALKS_DIR}")
    print(f"Index saved to {DATA_DIR / 'talks.json'}")
    print(f"Tags: {len(tags_list)} unique tags")
    print(f"Top tags: {', '.join(f'{t['name']}({t['count']})' for t in tags_list[:10])}")


if __name__ == '__main__':
    main()
