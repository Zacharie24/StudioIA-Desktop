"""Local-only structural script analysis linked to uploads by exact YouTube ID."""
from __future__ import annotations
import json
import re
from pathlib import Path

_PRAYER = re.compile(r"\b(prions|prière|priere|prions|amen|seigneur|nous te prions|let us pray|we pray|lord,? we|ann n priye)\b", re.I)
_BIBLE = re.compile(r"\b(?:Genèse|Exode|Psaume?s?|Proverbes|Ésaïe|Esaïe|Matthieu|Marc|Luc|Jean|Romains|Philippiens|Genesis|Psalms?|Proverbs|Isaiah|Matthew|Mark|Luke|John|Romans|Philippians)\s+\d{1,3}(?::\d{1,3}(?:[-–]\d{1,3})?)?", re.I)
_SITUATION = re.compile(r"\b(maladie|malade|travail|famille|enfant|dette|peur|insomnie|solitude|deuil|problème|probleme|épreuve|epreuve|hospital|job|family|fear|grief|sick|lonely)\b", re.I)


def analyze_text(text: str) -> dict:
    text = str(text or "").strip()
    words = re.findall(r"[\wÀ-ÿ’'-]+", text.lower())
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    prayer_match = _PRAYER.search(text)
    intro_words = len(re.findall(r"[\wÀ-ÿ’'-]+", text[:prayer_match.start()])) if prayer_match else None
    n = 8
    shingles = [" ".join(words[i:i+n]) for i in range(max(0, len(words)-n+1))]
    counts = {}
    for phrase in shingles:
        counts[phrase] = counts.get(phrase, 0) + 1
    repeated = sorted((phrase for phrase, count in counts.items() if count > 1))[:8]
    return {
        "word_count": len(words), "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences), "estimated_narration_minutes_150wpm": round(len(words)/150, 1),
        "actual_video_duration_seconds": None, "intro_words_to_first_prayer": intro_words,
        "bible_references": list(dict.fromkeys(m.group(0) for m in _BIBLE.finditer(text)))[:30],
        "daily_situations_terms": list(dict.fromkeys(m.group(0).lower() for m in _SITUATION.finditer(text)))[:30],
        "repeated_8_word_phrases": repeated,
        "timestamp_mapping": "unavailable_without_timestamped_transcript",
    }


def analyze_uploaded_scripts(projects_root, account_id: str, videos: list[dict]) -> dict:
    wanted = {str(v.get("id")): v for v in videos if v.get("id")}
    found = {}
    corpora = {}
    for queue_path in Path(projects_root).glob("*/*upload*.json"):
        try:
            queue = json.loads(queue_path.read_text(encoding="utf-8-sig"))
            if queue.get("account_id") != account_id or queue.get("platform", "youtube") != "youtube":
                continue
            project_dir = queue_path.parent
            project = json.loads((project_dir / "project.json").read_text(encoding="utf-8-sig"))
            for item in queue.get("videos") or []:
                video_id = str(item.get("video_id") or "")
                if video_id not in wanted or video_id in found:
                    continue
                filename = Path(item.get("video") or "").name
                match = re.search(r"short[_ -]?(\d+)", filename, re.I)
                script_path = project_dir / "scripts" / f"short_{int(match[1]):02d}.txt" if match else project_dir / "script.txt"
                if not script_path.is_file() or script_path.stat().st_size > 2_000_000:
                    continue
                text = script_path.read_text(encoding="utf-8-sig").strip()
                if text:
                    found[video_id] = {"video_id": video_id, "title": wanted[video_id].get("titre"),
                                       "format": wanted[video_id].get("format"),
                                       "actual_video_duration_seconds": wanted[video_id].get("duree_secondes"),
                                       "analysis": analyze_text(text), "source": "script local lié par ID YouTube",
                                       "project_language": project.get("langue")}
                    tokens = re.findall(r"[\wÀ-ÿ’'-]+", text.lower())
                    corpora[video_id] = {" ".join(tokens[i:i+8]) for i in range(max(0, len(tokens)-7))}
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    # Similarity is descriptive only and compared within format; it is not a penalty.
    for item in found.values():
        matches = []
        left = corpora.get(item["video_id"], set())
        for other_id, other in found.items():
            if other_id == item["video_id"] or other.get("format") != item.get("format"):
                continue
            right = corpora.get(other_id, set())
            union = left | right
            score = len(left & right) / len(union) if union else 0
            matches.append({"video_id": other_id, "title": other.get("title"), "jaccard_8_word_shingles": round(score*100, 1)})
        item["similar_scripts"] = sorted(matches, key=lambda x:x["jaccard_8_word_shingles"], reverse=True)[:3]
        item["similarity_note"] = "Comparaison indicative par groupes de 8 mots, même format; formules bibliques récurrentes peuvent augmenter la similarité." if matches else "Aucun autre script lié comparable dans ce format."
    return {"matched_count": len(found), "available": bool(found), "scripts": list(found.values())}
