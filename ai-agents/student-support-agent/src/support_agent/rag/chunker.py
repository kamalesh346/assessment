"""Split markdown policy documents into chunks that can be searched and cited.

Chunk ids have the form ``<source>#<section-slug>:<n>``, for example
``fee_policy#5-hall-ticket-withholding:0``. The part before the colon is the
section id, which is what workflows and answers cite.
"""

from __future__ import annotations

from dataclasses import dataclass

from support_agent.rag.text import normalize_space, slugify, split_sentences


@dataclass(frozen=True)
class Chunk:
    id: str
    source: str
    source_title: str
    section: str
    text: str

    @property
    def section_id(self) -> str:
        return self.id.rsplit(":", 1)[0]


def document_title(text: str, source: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return source.replace("_", " ").title()


def chunk_markdown(
    text: str,
    source: str,
    *,
    max_chars: int = 500,
    overlap: int = 80,
) -> list[Chunk]:
    """Return the chunks of one markdown document, in document order."""
    title = document_title(text, source)
    chunks: list[Chunk] = []
    for heading, body in _split_sections(text, title):
        sentences: list[str] = []
        for sentence in split_sentences(body):
            sentences.extend(_split_long_sentence(sentence, max_chars))
        for chunk_text in _pack_sentences(sentences, max_chars, overlap):
            chunks.append(_make_chunk(source, title, heading, chunk_text, chunks))
    return chunks


def _split_sections(text: str, title: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    heading = title
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if lines:
                sections.append((heading, normalize_space(" ".join(lines))))
                lines.clear()
            heading = stripped.lstrip("#").strip()
            continue
        if stripped:
            lines.append(stripped)
    if lines:
        sections.append((heading, normalize_space(" ".join(lines))))
    return sections


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    if len(sentence) <= max_chars:
        return [sentence]
    parts: list[str] = []
    current = ""
    for word in sentence.split():
        candidate = word if not current else f"{current} {word}"
        if current and len(candidate) > max_chars:
            parts.append(current)
            current = word
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


def _pack_sentences(sentences: list[str], max_chars: int, overlap: int) -> list[str]:
    if not sentences:
        return []
    packed: list[str] = []
    prev_sentences: list[str] = []
    i = 0
    while i < len(sentences):
        overlap_sentences = _overlap_prefix(prev_sentences, sentences[i], max_chars, overlap)
        current = [*overlap_sentences, sentences[i]]
        i += 1
        while i < len(sentences) and len(" ".join(current)) + 1 + len(sentences[i]) <= max_chars:
            current.append(sentences[i])
            i += 1
        packed.append(" ".join(current))
        prev_sentences = current
    return packed


def _overlap_prefix(
    prev_sentences: list[str], next_sentence: str, max_chars: int, overlap: int
) -> list[str]:
    if not prev_sentences or overlap <= 0:
        return []
    prefix: list[str] = []
    for sentence in reversed(prev_sentences):
        candidate = [sentence, *prefix]
        candidate_text = " ".join(candidate)
        if len(candidate_text) > overlap:
            break
        if len(candidate_text) + 1 + len(next_sentence) > max_chars:
            break
        prefix = candidate
    return prefix


def _make_chunk(
    source: str, title: str, heading: str, text: str, existing: list[Chunk]
) -> Chunk:
    section_id = f"{source}#{slugify(heading)}"
    index = sum(1 for c in existing if c.section_id == section_id)
    return Chunk(
        id=f"{section_id}:{index}",
        source=source,
        source_title=title,
        section=heading,
        text=text,
    )
