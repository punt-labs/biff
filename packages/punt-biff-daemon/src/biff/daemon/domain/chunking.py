"""Message chunking for the ``write`` command.

Splits long messages into parts that fit within the ``Message.body``
character limit (512).  Both the MCP tool and CLI command use this
to auto-split instead of silently truncating.
"""

from __future__ import annotations

MAX_CHUNK_CHARS: int = 512
"""Maximum characters per message chunk.

Matches the ``max_length=512`` constraint on :pyattr:`Message.body`.
"""


def chunk_message(text: str) -> list[str]:
    """Split *text* into chunks of at most :data:`MAX_CHUNK_CHARS` characters.

    Breaks at word boundaries when possible.  If a single word exceeds
    the limit, it is hard-split at the character boundary.

    Returns a list of 1+ non-empty strings whose concatenation, joined
    by single spaces, equals ``" ".join(text.split())``.  Consecutive
    whitespace and newlines are normalized during chunking.
    """
    if len(text) <= MAX_CHUNK_CHARS:
        return [text]

    words = text.split()
    if not words:
        return [text]
    chunks: list[str] = []
    current: list[str] = []

    for word in words:
        if len(word) > MAX_CHUNK_CHARS:
            chunks.extend(_closed(current))
            current = []
            chunks.extend(_hard_split(word))
        elif current and len(" ".join([*current, word])) > MAX_CHUNK_CHARS:
            chunks.extend(_closed(current))
            current = [word]
        else:
            current.append(word)

    chunks.extend(_closed(current))
    return chunks


def _closed(words: list[str]) -> list[str]:
    """Return the chunk *words* make, or nothing when no word is waiting."""
    return [" ".join(words)] if words else []


def _hard_split(word: str) -> list[str]:
    """Cut a word longer than the limit into limit-sized pieces."""
    return [word[i : i + MAX_CHUNK_CHARS] for i in range(0, len(word), MAX_CHUNK_CHARS)]
