"""The HOL name at a position inside a backquoted term, whether the term
binds it, and the types the term writes."""

import re
from collections.abc import Callable

from hol_language_server_core.parser import HOL_TOKEN_RE, is_hol_name

# A binder and the names before its dot: `!x y.`, `?x.`, `?!x.`, `\x.`,
# `@x.`, or a word: `forall x.`, `exists x.`, `existsunique x.`, `lambda x.`.
# Not the `\` of `/\` or `\/`, nor a word inside a longer name. The names may
# carry types, which may hold spaces (`x:24 word`), `->`, `^` and commas.
_BINDER_HEAD = (r"(?:(?<![/\\])(?:\?!|[!?\\@])(?!/)"
                r"|(?<![\w'])(?:forall|exists|existsunique|lambda)(?![\w']))")
_BINDER_NAMES = r"[\w'\s():^\->,]*"
_BINDER_RE = re.compile(_BINDER_HEAD + "(" + _BINDER_NAMES + r"?)\.")
_OPEN_BINDER_RE = re.compile(_BINDER_HEAD + _BINDER_NAMES + "$")


def _binder_names(group: str) -> list[str]:
    """The names of a binder group such as ` a (x:num) y:24 word`: a type
    after `:` runs to the closing parenthesis, or to the end."""
    names: list[str] = []
    depth = 0
    type_depth: int | None = None
    for token in re.findall(r"[\w']+|[():]", group):
        if token == "(":
            depth += 1
        elif token == ")":
            if type_depth == depth:
                type_depth = None
            depth -= 1
        elif token == ":":
            if type_depth is None:
                type_depth = depth
        elif type_depth is None:
            names.append(token)
    return names


def _in_scope(text: str, start: int, offset: int) -> bool:
    """Whether a binder body starting at start still runs at offset: it
    ends at the bracket that closes around the binder, or at a `;` of a
    list it is an element of."""
    depth = 0
    for char in text[start:offset]:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth < 0:
                return False
        elif char == ";" and depth == 0:
            return False
    return True


def bound_in_term(text: str, start: int, offset: int, word: str) -> bool:
    """Whether a binder of the term opening at start binds the word at
    offset: the word is one of the binder's names, or in its body."""
    # Binders before the offset lie in the same term: the pattern holds no backquote.
    for m in _BINDER_RE.finditer(text, start + 1):
        if m.start() >= offset:
            break
        if word not in _binder_names(m.group(1)):
            continue
        if offset < m.end() or _in_scope(text, m.end(), offset):
            return True
    return False


def in_open_binder(text: str, start: int, offset: int) -> bool:
    """Whether the offset, in the term opening at start, follows a binder
    whose dot is not written yet, so a word there names a variable."""
    return _OPEN_BINDER_RE.search(text, start + 1, offset) is not None


def hol_word_at(line: str, character: int) -> tuple[int, int] | None:
    """Start and end of the HOL name or symbol at the character in a term,
    or just before it."""
    before: tuple[int, int] | None = None
    for m in HOL_TOKEN_RE.finditer(line):
        if m.start() > character:
            break
        if character < m.end():
            # At a bracket right after a name, `fib|)`: the name.
            if not (m.start() == character and before is not None and before[1] == character
                    and line[character] in "()[]{},;."):
                before = m.start(), m.end()
            break
        if m.end() == character:
            before = m.start(), m.end()
    if before is None or line[before[0]] in "()[]{},;.":
        return None
    return before


# The type operators, loosest first, as in HOL Light's parser.ml:
# `A->B`, `A+B` (sum), `A#B` (product), `A^N` (finite power).
_TYPE_OPERATORS = ("->", "+", "#", "^")


class _TypeReader:
    """Reads a type from the tokens of a term, as HOL Light's parse_pretype
    does, and records the spans of the names and numerals it holds. A name
    after an operand is a type constructor (`num list`) only if
    is_constructor says it is one; one name per operand, as in HOL Light."""

    def __init__(self, tokens: list[tuple[str, int, int]], is_constructor: Callable[[str, int], bool]) -> None:
        self.tokens = tokens
        self.is_constructor = is_constructor
        self.names: list[tuple[int, int]] = []

    def _value(self, i: int) -> str:
        return self.tokens[i][0] if i < len(self.tokens) else ""

    def read(self, i: int) -> int | None:
        """The index after the type starting at i, or None if none starts there."""
        return self._binary(i, 0)

    def _binary(self, i: int, level: int) -> int | None:
        if level == len(_TYPE_OPERATORS):
            return self._application(i)
        end = self._binary(i, level + 1)
        while end is not None and self._value(end) == _TYPE_OPERATORS[level]:
            # A read that fails leaves no names behind (see _atoms).
            right = self._binary(end + 1, level + 1)
            if right is None:
                # Not a type after the operator: the type ends before it.
                break
            end = right
        return end

    def _application(self, i: int) -> int | None:
        end = self._atoms(i)
        if end is None:
            return None
        value = self._value(end)
        if is_hol_name(value) and self.is_constructor(value, self.tokens[end][1]):
            self.names.append(self.tokens[end][1:])
            end += 1
        return end

    def _atoms(self, i: int) -> int | None:
        """`(A)`, `(A,B)`, a name or a numeral."""
        value = self._value(i)
        if value == "(":
            mark = len(self.names)
            end = self.read(i + 1)
            while end is not None and self._value(end) == ",":
                end = self.read(end + 1)
            if end is None or self._value(end) != ")":
                del self.names[mark:]
                return None
            return end + 1
        if is_hol_name(value) or value[:1].isdigit():
            self.names.append(self.tokens[i][1:])
            return i + 1
        return None


def term_type_names(text: str, start: int, end: int,
                    is_constructor: Callable[[str, int], bool]) -> list[tuple[int, int]]:
    """Start and end of each name and numeral in the types of the term from
    the backquote at start to end: the type after each `:` (`x:num`,
    `(:real^N)`), or the whole term of a type quotation, `` `:num list` ``.
    A name there is a type if a type of that name is made, else a type
    variable (`A`, or `N` in `real^N`). is_constructor(name, offset) tells
    whether the name at the offset, after an operand, applies a type
    constructor to it (`num list`): in HOL Light, only a type that takes
    arguments does, so `bool` in `!x:num bool. P` is a variable."""
    body_end = end - 1 if text[end - 1:end] == "`" and end - 1 > start else end
    tokens = [(m.group(0), m.start(), m.end()) for m in HOL_TOKEN_RE.finditer(text, start + 1, body_end)]
    reader = _TypeReader(tokens, is_constructor)
    i = 0
    while i < len(tokens):
        if tokens[i][0] == ":":
            after = reader.read(i + 1)
            i = after if after is not None else i + 1
        else:
            i += 1
    return reader.names
