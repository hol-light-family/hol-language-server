"""The syntax cases of `cases/*.ml`. The format is in tests/README.md, "Syntax cases"."""

import os
import re
from dataclasses import dataclass

from expectations import read_expectations, read_statements

from hol_language_server_core.parser import DefinitionType

CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases")

_CASE_RE = re.compile(r"^\(\* case: (.*?) \*\)\n", re.M)
_KNOWN_RE = re.compile(r"\(\* known: (.*?) \*\)", re.S)
_FLAGS = {"+hol", "+crlf"}


@dataclass
class Case:
    # The first category.
    name: str
    categories: list[str]
    file: str
    line: int
    hol: bool
    # Why the parser fails this case, when it is a known failure.
    known: str | None
    # From the `case` comment to the next one.
    text: str

    def expected_items(self) -> dict[str, list[str]]:
        definitions, modules = read_expectations(self.text)
        return {
            "definition": [e.full_name for e in definitions],
            "module": [e.full_name for e in modules],
            **read_statements(self.text),
        }

    def expected_kinds(self) -> list[DefinitionType]:
        return [e.kind for e in read_expectations(self.text)[0]]


def read_cases() -> list[Case]:
    cases: list[Case] = []
    for file in sorted(name for name in os.listdir(CASES) if name.endswith(".ml")):
        with open(os.path.join(CASES, file), encoding="utf-8") as handle:
            text = handle.read()
        headers = list(_CASE_RE.finditer(text))
        if not headers:
            raise ValueError(f"{file}: no case comments")
        for index, header in enumerate(headers):
            end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
            words = header.group(1).split()
            flags = {word for word in words if word.startswith("+")}
            if flags - _FLAGS:
                raise ValueError(f"{file}: unknown flags {sorted(flags - _FLAGS)}")
            categories = [word for word in words if not word.startswith("+")]
            body = text[header.start():end].rstrip("\n") + "\n"
            known = _KNOWN_RE.search(body)
            cases.append(Case(
                categories[0], categories, file, text.count("\n", 0, header.start()) + 1,
                "+hol" in flags, None if known is None else " ".join(known.group(1).split()),
                body.replace("\n", "\r\n") if "+crlf" in flags else body,
            ))
    return cases


def read_categories() -> list[str]:
    """The category names in `categories.txt`, from its lines `- NAME: production`."""
    with open(os.path.join(CASES, "categories.txt"), encoding="utf-8") as handle:
        return [line[2:].split(":", 1)[0] for line in handle if line.startswith("- ")]
