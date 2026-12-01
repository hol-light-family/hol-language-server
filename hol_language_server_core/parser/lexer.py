"""Tokens of OCaml source. A HOL term, a string, or a comment is one token."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from enum import IntEnum

from hol_language_server_core.text import CHAR_LITERAL, QUOTED_STRING, QUOTED_STRING_OPEN, Position


def line_number(line_starts: list[int], pos: int) -> int:
    return bisect_right(line_starts, pos) - 1


def end_position(line_starts: list[int], end: int) -> Position:
    # The end of text[:end], on the line of its last character.
    line = line_number(line_starts, end - 1)
    return Position(line, end - line_starts[line])


# What a comment holds that OCaml lexes: nested comments, strings, quoted
# strings and character literals. A `*)` inside the last three does not end it.
_COMMENT_PART_RE = re.compile(r"\(\*|\*\)|\"|" + QUOTED_STRING_OPEN + "|" + CHAR_LITERAL)
_STRING_PART_RE = re.compile(r'"|\\[\s\S]')
_QUOTED_STRING_RE = re.compile(QUOTED_STRING)


def string_end(text: str, pos: int, limit: int) -> tuple[int, bool]:
    """End offset of the string starting at pos (at `"`) and whether it closes before limit."""
    p = pos + 1
    while (m := _STRING_PART_RE.search(text, p, limit)) is not None:
        if m.group(0) == '"':
            return m.end(), True
        p = m.end()
    return limit, False


def comment_end(text: str, pos: int) -> tuple[int, bool]:
    """End offset of the comment starting at pos (at `(*`) and whether it is closed."""
    level = 0
    p = pos
    while (m := _COMMENT_PART_RE.search(text, p)) is not None:
        part = m.group(0)
        p = m.end()
        if part == "(*":
            level += 1
        elif part == "*)":
            level -= 1
            if level == 0:
                return p, True
        elif part == '"' or part[0] == "{":
            # Only a string closed on its own line counts. OCaml rejects an
            # unclosed one, but a file being edited often has one, and it
            # would hide the rest of the file.
            line_end = text.find("\n", m.start())
            line_end = len(text) if line_end < 0 else line_end
            if part == '"':
                end, closed = string_end(text, m.start(), line_end)
            else:
                quoted = _QUOTED_STRING_RE.match(text, m.start(), line_end)
                assert quoted is not None, "matched at the opening of a quoted string"
                end, closed = quoted.end(), quoted.group("quote_close") is not None
            if closed:
                p = end
    return len(text), False


def skip_comments(text: str, pos: int) -> int:
    """End offset of the comment starting at pos. Assumes pos is at `(*`."""
    return comment_end(text, pos)[0]


class TokenType(IntEnum):
    eof = 0
    comment = 1
    string = 2
    term = 3
    statement_separator = 4
    operator = 5
    identifier = 6
    other = 7


_TOKEN_RE = re.compile(
    CHAR_LITERAL
    + r"|\(\*"
    + r"|" + QUOTED_STRING_OPEN
    + r"|[" + '"' + r"`'()\],{}]"
    + r"|\[\|?|\|\]"
    + r"|[-+*/#><=!?~%&$^@:.|]+"
    + r"|;+"
    # A raw identifier, such as `\#match`.
    + r"|\\#[a-z_][\w']*"
    + r"|[^\W\d][\w'.]*"
    + r"|\d[\w'.]*"
)

_OPERATOR_CHARS = set("-+*/#><=!?~%&$^@:.|")


OCAML_KEYWORDS = set(
    "and as assert asr begin class constraint do done downto else end "
    "exception external false for fun function functor if in include inherit "
    "initializer land lazy let lor lsl lsr lxor match method mod module mutable "
    "new nonrec object of open or private rec sig struct then to true try type "
    "val virtual when while with".split()
)


class Token:
    def __init__(self, token_type: TokenType, start: int, end: int, value: str | None = None,
                 closed: bool = True) -> None:
        self.type = token_type
        self.value = value
        # False for a comment, string, or term the text ends inside.
        self.closed = closed
        self.start_pos = start
        self.end_pos = end
        self._start_position: Position | None = None
        self._end_position: Position | None = None

    def get_value(self, text: str) -> str:
        return self.value if self.value is not None else text[self.start_pos:self.end_pos]

    def get_name(self, text: str) -> str:
        """The value as a name: a raw identifier such as `\\#match` without its `\\#`."""
        value = self.get_value(text)
        return value[2:] if value.startswith("\\#") else value

    def get_start_position(self, line_starts: list[int]) -> Position:
        if self._start_position is None:
            line = line_number(line_starts, self.start_pos)
            self._start_position = Position(line, self.start_pos - line_starts[line])
        return self._start_position

    def get_end_position(self, line_starts: list[int]) -> Position:
        if self._end_position is None:
            self._end_position = end_position(line_starts, self.end_pos)
        return self._end_position


class ParserError(Exception):
    def __init__(self, message: str, token: Token | None = None) -> None:
        super().__init__(message)
        self.token = token


@dataclass
class LexerState:
    pos: int
    cur_token: Token | None = None


class Lexer:
    """A stream of tokens over the text, with one token of lookahead."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.eof_token = Token(TokenType.eof, len(text), len(text), "")
        self._line_starts: list[int] = []
        i = 0
        while True:
            self._line_starts.append(i)
            i = text.find("\n", i) + 1
            if i <= 0:
                break
        self.pos = 0
        self._cur: Token | None = None

    def reset_state(self, state: LexerState) -> None:
        self.pos = state.pos
        self._cur = state.cur_token

    def save_state(self) -> LexerState:
        return LexerState(self.pos, self._cur)

    def peek(self) -> Token:
        if self._cur is None:
            self._cur = self.next_token()
        return self._cur

    def next_token(self) -> Token:
        if self._cur is not None:
            res = self._cur
            self._cur = None
            return res
        m = _TOKEN_RE.search(self.text, self.pos)
        if m is None:
            self.pos = len(self.text)
            return self.eof_token
        tok = m.group(0)
        if tok == "(*":
            return self._parse_comment(m.start())
        if tok == '"':
            return self._parse_string(m.start())
        if tok[0] == "{" and tok != "{":
            return self._parse_quoted_string(m.start())
        if tok == "`":
            return self._parse_term(m.start())
        self.pos = m.end()
        if tok.startswith("\\#"):
            # Its value keeps the `\#`, so it never equals a keyword.
            return Token(TokenType.identifier, m.start(), self.pos, tok)
        if tok.startswith(";;"):
            kind = TokenType.statement_separator
        elif tok[0] == "_" or tok[0].isalpha():
            kind = TokenType.identifier
        elif tok != "|]" and tok[0] in _OPERATOR_CHARS:
            kind = TokenType.operator
        else:
            kind = TokenType.other
        return Token(kind, m.start(), self.pos, tok)

    def _parse_comment(self, pos: int) -> Token:
        self.pos, closed = comment_end(self.text, pos)
        return Token(TokenType.comment, pos, self.pos, closed=closed)

    def _parse_string(self, pos: int) -> Token:
        self.pos, closed = string_end(self.text, pos, len(self.text))
        return Token(TokenType.string, pos, self.pos, closed=closed)

    def _parse_quoted_string(self, pos: int) -> Token:
        m = _QUOTED_STRING_RE.match(self.text, pos)
        assert m is not None, "called at the opening of a quoted string"
        self.pos = m.end()
        return Token(TokenType.string, pos, self.pos, closed=m.group("quote_close") is not None)

    def _parse_term(self, pos: int) -> Token:
        end = self.text.find("`", pos + 1)
        self.pos = len(self.text) if end < 0 else end + 1
        return Token(TokenType.term, pos, self.pos, closed=end >= 0)

    def skip_comments(self) -> None:
        while self.peek().type == TokenType.comment:
            self.next_token()

    def peek_skip_comments(self) -> Token:
        self.skip_comments()
        return self.peek()

    def next_skip_comments(self) -> Token:
        self.skip_comments()
        return self.next_token()

    def expect(self, value: str | TokenType) -> Token:
        token = self.next_skip_comments()
        if isinstance(value, str):
            ok = token.value == value
        else:
            ok = token.type == value
        if not ok:
            raise ParserError(f"{value if isinstance(value, str) else value.name} expected", token)
        return token

    def match1(self, value: str | TokenType) -> Token | None:
        """Consume the next non-comment token when it matches; else None."""
        token = self.peek_skip_comments()
        if isinstance(value, str):
            ok = token.value == value
        else:
            ok = token.type == value
        if ok:
            return self.next_token()
        return None

    def _skip_while_eq(self, value: str) -> None:
        while self.peek_skip_comments().value == value:
            self.next_token()
