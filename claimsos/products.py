"""Product checklists: which documents a claim for each insurance product needs.

Checklists are YAML files in ``config/products`` (see README.md), so a company
can change them without touching code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

LANGS = ("uz", "ru", "en")


@dataclass(frozen=True)
class DocumentType:
    id: str
    names: dict[str, str]
    keywords: tuple[str, ...]
    required: bool = True
    when: str | None = None  # id of a yes/no question; needed only on "yes"

    def name(self, lang: str) -> str:
        return self.names.get(lang) or self.names.get("en") or self.id


@dataclass(frozen=True)
class Product:
    id: str
    names: dict[str, str]
    documents: tuple[DocumentType, ...]
    detect_keywords: tuple[str, ...] = ()
    questions: dict[str, dict[str, str]] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)

    def name(self, lang: str) -> str:
        return self.names.get(lang) or self.names.get("en") or self.id

    def document(self, doc_id: str) -> DocumentType | None:
        for d in self.documents:
            if d.id == doc_id:
                return d
        return None

    def question(self, qid: str, lang: str) -> str:
        q = self.questions.get(qid, {})
        return q.get(lang) or q.get("en") or qid


class ChecklistError(ValueError):
    pass


def _load_one(path: Path) -> Product:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        pid = str(raw["id"])
        names = dict(raw["names"])
        docs_raw = raw["documents"]
    except (KeyError, TypeError) as exc:
        raise ChecklistError(f"{path.name}: missing field {exc}") from exc
    questions = dict(raw.get("questions") or {})
    docs = []
    seen = set()
    for d in docs_raw:
        did = str(d["id"])
        if did in seen:
            raise ChecklistError(f"{path.name}: document id '{did}' is used twice")
        seen.add(did)
        when = d.get("when")
        if when and when not in questions:
            raise ChecklistError(f"{path.name}: document '{did}' uses unknown question '{when}'")
        docs.append(
            DocumentType(
                id=did,
                names=dict(d.get("names") or {"en": did}),
                keywords=tuple(str(k) for k in (d.get("keywords") or [])),
                required=bool(d.get("required", True)),
                when=when,
            )
        )
    return Product(
        id=pid,
        names=names,
        documents=tuple(docs),
        detect_keywords=tuple(str(k) for k in (raw.get("detect_keywords") or [])),
        questions=questions,
        notes=dict(raw.get("notes") or {}),
    )


def load_products(directory: str | Path) -> dict[str, Product]:
    directory = Path(directory)
    products: dict[str, Product] = {}
    for path in sorted(directory.glob("*.yaml")):
        p = _load_one(path)
        if p.id in products:
            raise ChecklistError(f"product id '{p.id}' is defined twice")
        products[p.id] = p
    if not products:
        raise ChecklistError(f"no product checklists found in {directory}")
    return products
