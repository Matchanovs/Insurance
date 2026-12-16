"""Recognise which checklist document(s) a file is, by matching keywords in the
file name and in the file's text. No AI is used.

A single PDF can hold several documents (for example policy + passport in one
scan), so a file can match more than one document type.
"""
from __future__ import annotations

from dataclasses import dataclass

from .products import Product
from .textnorm import contains, normalize

FILENAME_WEIGHT = 3
TEXT_WEIGHT = 1
MIN_SCORE = 1           # the best match needs at least one keyword hit
EXTRA_MIN_SCORE = 2     # a second/third match needs stronger evidence
RELATIVE_CUTOFF = 0.5   # extra matches must score at least half of the best one


@dataclass
class Match:
    doc_id: str
    score: int
    hits: list[str]


def score_documents(product: Product, filename: str, text: str) -> list[Match]:
    name_norm = normalize(filename.rsplit(".", 1)[0] if filename else "")
    text_norm = normalize(text or "")
    matches = []
    for doc in product.documents:
        score = 0
        hits: list[str] = []
        # the same word in two scripts (паспорт / pasport) counts once
        for kw in dict.fromkeys(normalize(k) for k in doc.keywords):
            if name_norm and contains(name_norm, kw):
                score += FILENAME_WEIGHT
                hits.append(f"name:{kw}")
            if text_norm and contains(text_norm, kw):
                # count each keyword once, but repeated mentions add a little
                score += TEXT_WEIGHT
                hits.append(f"text:{kw}")
        if score:
            matches.append(Match(doc.id, score, hits))
    matches.sort(key=lambda m: m.score, reverse=True)
    return matches


def classify(product: Product, filename: str, text: str) -> list[str]:
    """Return the document ids this file most likely is (best first).

    An empty list means "not recognised"; staff or the claimant then pick
    the type by hand.
    """
    matches = [m for m in score_documents(product, filename, text) if m.score >= MIN_SCORE]
    if not matches:
        return []
    best = matches[0]
    extra = [
        m.doc_id for m in matches[1:]
        if m.score >= EXTRA_MIN_SCORE and m.score >= best.score * RELATIVE_CUTOFF
    ]
    return [best.doc_id, *extra][:3]


def detect_product(products: dict[str, Product], *texts: str) -> str | None:
    """Guess the product from an email subject/body. None when unsure."""
    joined = normalize(" ".join(t for t in texts if t))
    if not joined:
        return None
    scores = {}
    for pid, p in products.items():
        s = sum(1 for kw in p.detect_keywords if contains(joined, kw))
        if s:
            scores[pid] = s
    if not scores:
        return None
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    return ranked[0][0]
