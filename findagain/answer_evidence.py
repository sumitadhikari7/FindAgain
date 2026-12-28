import re
import sqlite3
import unicodedata
from functools import cache

from .search import SearchResult


VERIFIER_MODEL = "cross-encoder/nli-MiniLM2-L6-H768"
MIN_ENTAILMENT = 0.90
MAX_CONTRADICTION = 0.05
EXCERPT_LIMIT = 1100
CONTINUED = r"\((?:contd\.?|cont['’]d\.?|continued)\)"
BOILERPLATE_HEADING = re.compile(
    rf"(?:(?:executive )?summary|introduction)(?: {CONTINUED})?|introduction (?:to|of) .+ {CONTINUED}",
    re.IGNORECASE,
)


class VerifierUnavailable(Exception):
    pass


def strip_boilerplate_headings(text: str) -> str:
    lines = text.splitlines()
    body = []
    for index, line in enumerate(lines):
        label = " ".join(line.split()).rstrip(": ")
        if BOILERPLATE_HEADING.fullmatch(label):
            continue
        if (
            label.casefold().startswith(("introduction to ", "introduction of "))
            and index + 1 < len(lines)
            and not lines[index + 1].strip()
            and not label.endswith((".", "!", "?"))
        ):
            continue
        body.append(line)
    return "\n".join(body)


def clean_excerpt(hit: SearchResult) -> str:
    text = (hit.passage or hit.snippet).strip()
    if hit.page_number is not None:
        text = strip_boilerplate_headings(text)
        text = re.sub(r"(?<=\w)-[ \t]*\n[ \t]*(?=[a-z])", "-", text)
        text = re.sub(r"(?<=[^\s.!?:])[ \t]*\n[ \t]*(?=[a-z])", " ", text)
    # Preserve list labels and table lines for the model and the PDF reader.
    lines = [" ".join(line.split()) for line in text.splitlines()]
    excerpt = "\n".join(line for line in lines if line)
    if len(excerpt) <= EXCERPT_LIMIT:
        return excerpt
    truncated = excerpt[: EXCERPT_LIMIT - 1]
    last_word = truncated.rsplit(maxsplit=1)
    return (last_word[0] if len(last_word) > 1 else truncated) + "…"


def retrieve_evidence(connection: sqlite3.Connection, question: str) -> list[SearchResult]:
    from .document_evidence import scan_documents
    from .hybrid import MIN_RELEVANCE, ranked_hybrid_candidates

    # Keep relevant passages for different parts of a question, even if one hit scores much higher.
    ranked = ranked_hybrid_candidates(connection, question)
    hits = [hit for hit in ranked if hit.score >= MIN_RELEVANCE][:8]
    # A relevant section can continue on the next page without repeating its main keywords.
    seen = {(hit.file_id, hit.page_number) for hit in hits}
    following = []
    for hit in hits[:2]:
        if hit.page_number is None:
            continue
        page = hit.page_number + 1
        key = (hit.file_id, page)
        if key in seen:
            continue
        row = connection.execute(
            "SELECT text FROM extracted_text WHERE file_id = ? AND page_number = ?", key,
        ).fetchone()
        if row and row[0].strip():
            following.append(SearchResult(hit.name, hit.source_path, page, row[0], hit.score, hit.file_id))
            seen.add(key)
    scan = scan_documents(connection, question, hits)
    combined = {}
    for hit in [*hits[:2], *following, *scan, *hits[2:]]:
        combined.setdefault((hit.file_id, hit.page_number), hit)
    return list(combined.values())


@cache
def load_verifier():
    from sentence_transformers import CrossEncoder

    from .semantic import model_cache_folder

    return CrossEncoder(
        VERIFIER_MODEL,
        device="cpu",
        max_length=512,
        cache_folder=model_cache_folder(),
        model_kwargs={"use_safetensors": True},
    )


def number_tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text).replace("−", "-")
    normalized = re.sub(r"[ \t]+(?:percent|per cent)\b", "%", normalized, flags=re.IGNORECASE)
    return {
        token.replace(",", "").replace(" ", "")
        for token in re.findall(r"(?<![\w.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[:/-]\d+)*(?: *%)?", normalized)
    }


def question_scope_is_present(question: str, excerpts: list[str]) -> bool:
    """Keep explicit dates, weekdays, and quoted terms tied to the cited evidence."""
    evidence = " ".join(" ".join(excerpts).casefold().split())
    question = question.casefold()
    weekdays = r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?\b"
    required_days = {day.rstrip("s") for day in re.findall(weekdays, question)}
    evidence_days = {day.rstrip("s") for day in re.findall(weekdays, evidence)}
    required_dates_or_times = {token for token in number_tokens(question) if re.search(r"\d[:/-]\d", token)}
    quoted = re.findall(r'"([^"\n]+)"|“([^”\n]+)”', question)
    return (
        required_days <= evidence_days
        and required_dates_or_times <= number_tokens(evidence)
        and all(" ".join((plain or smart).split()) in evidence for plain, smart in quoted)
    )


def quote_candidates(passage: str) -> list[str]:
    lines = passage.splitlines()
    bullets = [index for index, line in enumerate(lines) if line.startswith(("•", "●", "▪", "◦"))]
    if bullets and 0 < bullets[0] <= 2 and len(lines[0].split()) <= 12:
        # Preserve the subject of slide bullets such as “Helps with…” and keep related facts together.
        end = bullets[4] if len(bullets) > 4 else len(lines)
        return ["\n".join(lines[:end])]
    if len(lines) > 1 and len(lines[0].split()) <= 12 and not lines[0].endswith((".", "!", "?", ":")):
        passage = "\n".join(lines[1:])
    return [" ".join(part.split()) for part in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n(?=\s*[•●▪◦])", passage)]


def relevant_quotations(question: str, passages: list[str], sections: list[str] | None = None) -> list[tuple[int, str]]:
    """Surface source text when no paraphrase can be verified."""
    from .hybrid import relevance_scores
    from .semantic import load_model

    candidates = {}
    for index, passage in enumerate(passages, start=1):
        for quote in quote_candidates(passage):
            if 6 <= len(quote.split()) <= 110:
                candidates.setdefault(quote, index)
    if not candidates:
        return []

    sections = sections or [""] * len(passages)
    headings = list(dict.fromkeys(section for section in sections if section))
    matching = set()
    if headings:
        matching = {heading for heading, score in zip(headings, relevance_scores(question, headings)) if score >= -5.0}

    quotes = list(candidates)
    scores = relevance_scores(question, quotes)
    structured = {quote for quote in quotes if quote.count("\n•") >= 2 and sections[candidates[quote] - 1] in matching}
    # A matching section can explain a topic in discrete examples even when the introduction shares more query words.
    ranked = sorted(
        ((float(score) + (4.0 if quote in structured and score >= -4.0 else 0.0), quote)
         for score, quote in zip(scores, quotes)),
        key=lambda item: item[0], reverse=True,
    )
    cutoff = max(0.5, float(ranked[0][0]) - 5.0)
    available = [(float(score), quote) for score, quote in ranked[:24] if score >= cutoff]
    if not available:
        return []

    vectors = load_model().encode([quote for _, quote in available], normalize_embeddings=True, show_progress_bar=False)
    similarity = vectors @ vectors.T
    remaining = list(range(len(available)))
    selected = []
    grouped = {index for index, (_, quote) in enumerate(available) if quote in structured}
    while remaining and len(selected) < 7:
        pool = [index for index in remaining if index in grouped] if selected and len(grouped) >= 3 else remaining
        index = max(pool or remaining, key=lambda item: available[item][0] - 5 * max(
            (float(similarity[item, picked]) for picked in selected), default=0.0,
        ))
        remaining.remove(index)
        quote = available[index][1]
        if any(similarity[index, picked] >= (0.88 if quote in structured else 0.72) for picked in selected):
            continue
        selected.append(index)
    return [(candidates[available[index][1]], available[index][1]) for index in selected]


def infer_support(pairs: list[tuple[str, str]]) -> list[bool]:
    from torch.nn import Identity

    try:
        verifier = load_verifier()
    except OSError as error:
        raise VerifierUnavailable(
            "Could not load the source verifier. Cache it with network access before using offline mode."
        ) from error
    scores = verifier.predict(pairs, activation_fn=Identity(), apply_softmax=True, show_progress_bar=False)
    labels = {name.casefold(): index for index, name in verifier.config.id2label.items()}
    return [
        score[labels["entailment"]] >= MIN_ENTAILMENT and score[labels["contradiction"]] <= MAX_CONTRADICTION
        for score in scores
    ]


def verify_sources(statement: str, passages: list[str], proposed: list[int]) -> list[int]:
    """Locate support in the cited excerpts first, then check the other retrieved evidence."""
    source_ids = list(dict.fromkeys([*proposed, *range(1, len(passages) + 1)]))
    normalized = [" ".join(passage.split()) for passage in passages]
    # Direct quotations must match a complete sentence, including its qualifiers.
    for index in source_ids:
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", normalized[index - 1])
        if statement in sentences:
            return [index]

    numbers = number_tokens(statement)
    options = [[index] for index in source_ids]
    if len(proposed) > 1:
        options.append(proposed)
    candidates = [
        (indices, "\n\n".join(normalized[index - 1] for index in indices)) for indices in options
    ]
    candidates = [(indices, excerpt) for indices, excerpt in candidates if numbers <= number_tokens(excerpt)]
    if not candidates:
        return []

    verdicts = infer_support([(excerpt, statement) for _, excerpt in candidates])
    return next((indices for (indices, _), supported in zip(candidates, verdicts) if supported), [])
