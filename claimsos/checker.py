"""Compare the files of a claim with the product checklist."""
from __future__ import annotations

from dataclasses import dataclass, field

from .products import DocumentType, Product


@dataclass
class FileInfo:
    id: int
    filename: str
    doc_types: list[str]        # recognised (or set by hand) checklist ids
    problems: list[str]         # codes from extract/storage, e.g. low_resolution
    duplicate_of: int | None = None


@dataclass
class CheckResult:
    product_id: str
    received: list[DocumentType] = field(default_factory=list)
    missing: list[DocumentType] = field(default_factory=list)
    # needed only if the claimant answers "yes"; the answer isn't known yet
    maybe_missing: list[tuple[DocumentType, str]] = field(default_factory=list)
    unrecognised: list[FileInfo] = field(default_factory=list)
    problem_files: list[FileInfo] = field(default_factory=list)
    duplicates: list[FileInfo] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not (self.missing or self.maybe_missing or self.problem_files)


# Problems that make a file useless, so it does not count as received.
BLOCKING_PROBLEMS = {"empty", "unreadable", "password_protected", "unsupported_type"}


def check_claim(product: Product, files: list[FileInfo], answers: dict[str, bool | None]) -> CheckResult:
    res = CheckResult(product_id=product.id)
    present: set[str] = set()
    for f in files:
        if f.duplicate_of is not None:
            res.duplicates.append(f)
            continue
        if f.problems:
            res.problem_files.append(f)
        if set(f.problems) & BLOCKING_PROBLEMS:
            continue
        if not f.doc_types:
            res.unrecognised.append(f)
        present.update(f.doc_types)

    for doc in product.documents:
        if doc.id in present:
            res.received.append(doc)
            continue
        if not doc.required:
            continue
        if doc.when is None:
            res.missing.append(doc)
            continue
        answer = answers.get(doc.when)
        if answer is True:
            res.missing.append(doc)
        elif answer is None:
            res.maybe_missing.append((doc, doc.when))
        # answer False -> not needed
    return res
