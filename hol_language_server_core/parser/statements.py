"""The parser: top-level statements, `let` bindings, and modules."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from hol_language_server_core.parser.lexer import (OCAML_KEYWORDS, Lexer, LexerState, ParserError, Token, TokenType,
                                                   comment_end, end_position, line_number)
from hol_language_server_core.parser.model import (CustomCommands, Definition, DefinitionType, Dependency, LoadPath,
                                                   Module, OpenDecl, ParseResult)
from hol_language_server_core.parser.terms import HOL_TOKEN_RE, declared_infixes, is_hol_name, term_constants
from hol_language_server_core.text import CHAR_LITERAL, QUOTED_STRING_OPEN, Position, Range

logger = logging.getLogger(__name__)

_OPEN_BRACKETS = ("(", "[", "[|", "{")
_CLOSE_BRACKETS = (")", "]", "|]", "}")
# Keywords whose block an `end` closes.
_BLOCK_OPENERS = ("begin", "struct", "sig", "object")

# Commands making HOL types, with the name or names in a string argument.
# These name one type: `new_type("ind",0)`, `new_basic_type_definition "num" ...`.
_TYPE_NAMING_COMMANDS = ("new_type", "new_type_definition", "new_basic_type_definition",
                         "define_quotient_type", "new_type_abbrev")
# These read `name = ...` clauses: `define_type "list = NIL | CONS A list"`,
# and `define_type_raw (parse_inductive_type_specification "...")`.
# define_auto_record_type (Library/records.ml) is define_record_type, adding
# the theorems of its components.
_TYPES_DEFINING_COMMANDS = ("define_type", "define_record_type", "define_auto_record_type",
                            "parse_inductive_type_specification")
_TYPE_COMMANDS = frozenset(_TYPE_NAMING_COMMANDS + _TYPES_DEFINING_COMMANDS)
# A name, or a numeral: `1` is the type of trivia.ml.
_HOL_NAME = r"[A-Za-z_][\w']*"
_HOL_TYPE_NAME_RE = re.compile(_HOL_NAME + r"|\d+")
_OCAML_ESCAPES = {"n": "\n", "t": "\t", "b": "\b", "r": "\r", " ": " ", "\\": "\\", '"': '"', "'": "'"}
# An OCaml string escape: a backslash-newline and the blanks after it, a
# character code (decimal, hex, octal, Unicode), or a single character.
_OCAML_ESCAPE_RE = re.compile(
    r"\\(?:\n[ \t]*|(\d{3})|x([0-9A-Fa-f]{2})|o([0-3][0-7]{2})|u\{([0-9A-Fa-f]+)\}|(.))", re.S)
_TYPE_CLAUSE_RE = re.compile(r"\s*(" + _HOL_NAME + r")\s*=")
# After the name: `,0)` of new_type, `,`:real^2`)` of new_type_abbrev.
_TYPE_COMMAND_REST_RE = re.compile(r"\s*,\s*(?:(\d+)|`[^`]*`)\s*\)")
_TYPE_SPEC_TOKEN_RE = re.compile(_HOL_NAME + r"|\d\w*|[^\sA-Za-z_\d]")
_KERNEL_TYPE_RE = re.compile(r'"(' + _HOL_NAME + r')"\s*,\s*(\d+)')
_KERNEL_TYPES_RE = re.compile(r"\s*=\s*ref\s*\[([^\]]*)\]")


def parse_text(text: str, file_path: str, custom: CustomCommands,
               infixes: frozenset[str] = frozenset()) -> ParseResult:
    """infixes: infix names declared outside the file (it may declare its own)."""
    return Parser(text, custom, infixes).parse(file_path)


def _unescape(source: str) -> tuple[str, list[int]]:
    """The value of an OCaml string literal's source (without its quotes), and
    for each of its characters, and its end, the offset in the source."""
    chars: list[str] = []
    offsets: list[int] = []
    pos = 0
    for m in _OCAML_ESCAPE_RE.finditer(source):
        for i in range(pos, m.start()):
            chars.append(source[i])
            offsets.append(i)
        dec, hex_, octal, code, char = m.groups()
        if dec or hex_ or octal or code:
            value = chr(int(dec) if dec else int(hex_, 16) if hex_ else
                        int(octal, 8) if octal else int(code, 16))
        elif char is not None:
            # An unknown escape is kept as written.
            value = _OCAML_ESCAPES.get(char, m.group(0))
        else:
            value = ""  # A newline after a backslash, and the blanks after it.
        for c in value:
            chars.append(c)
            offsets.append(m.start())
        pos = m.end()
    for i in range(pos, len(source)):
        chars.append(source[i])
        offsets.append(i)
    offsets.append(len(source))
    return "".join(chars), offsets


def _blank_hol_comments(text: str) -> str:
    """The value of a string with its HOL Light comments blanked out, keeping
    the offsets. HOL Light's lexer (parser.ml) skips from a `//` token (its
    comment_token) to the end of the line; a run of symbol characters is one
    token, so `->//` is no comment."""
    pos = 0
    while (m := HOL_TOKEN_RE.search(text, pos)) is not None:
        pos = m.end()
        if m.group(0) == "//":
            end = text.find("\n", pos)
            pos = len(text) if end < 0 else end
            text = text[:m.start()] + " " * (pos - m.start()) + text[pos:]
    return text


def _argument_type_names(rhs: str) -> list[str]:
    """The names in the argument types of a define_type clause's right side:
    after each constructor in `NIL | CONS A list`, after each `:` in a
    record's `{ x: num; y: num }`."""
    names: list[str] = []
    tokens = _TYPE_SPEC_TOKEN_RE.findall(rhs)
    if tokens[:1] == ["{"]:
        in_type = False
        for token in tokens:
            if token == ":":
                in_type = True
            elif token in (";", "}"):
                in_type = False
            elif in_type and is_hol_name(token):
                names.append(token)
        return names
    depth = 0
    first = True
    for token in tokens:
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        elif token == "|" and depth == 0:
            first = True
        elif first:
            # The constructor: a name or a symbol (`%` in `cl = S | K | % cl cl`).
            first = False
        elif is_hol_name(token):
            names.append(token)
    return names


def _skip_re(search_module_end: bool) -> re.Pattern[str]:
    words = "module|begin|struct|sig|object|end|let|open|include" if search_module_end else "module|let|open|include"
    return re.compile(
        CHAR_LITERAL + r"|\(\*|" + QUOTED_STRING_OPEN + r'|["`]|;;+|\b(?:' + words + r")\b"
    )


_SKIP_RE = {True: _skip_re(True), False: _skip_re(False)}

# An update of `load_path` with string constants only: `"a" :: !load_path`,
# `["a"] @ !load_path`, `!load_path @ ["a"]`, or `["a"]`. It is a runtime value:
# anything else is not read.
_STRING = r'"[^"\\\n]*"'
_STRING_LIST = r"\[\s*(?:" + _STRING + r"(?:\s*;\s*" + _STRING + r")*\s*;?\s*)?\]"
_CURRENT = r"(?:!load_path|\(\s*!load_path\s*\))"
_LOAD_PATH_UPDATE_RE = re.compile(
    r"\s*:=\s*(?:"
    r"(?P<cons>(?:" + _STRING + r"\s*::\s*)+)" + _CURRENT
    + r"|(?P<prefix>" + _STRING_LIST + r")\s*@\s*" + _CURRENT
    + r"|" + _CURRENT + r"\s*@\s*(?P<suffix>" + _STRING_LIST + r")"
    + r"|(?P<whole>" + _STRING_LIST + r"))\s*(?:;|$)"
)


def _updated_load_path(update: re.Match[str], current: LoadPath) -> LoadPath:
    """The load path after the update. A whole new list counts as searched
    first: the root paths stay, so a load the server cannot judge is not
    reported as missing."""
    def strings(group: str) -> tuple[str, ...]:
        return tuple(text[1:-1] for text in re.findall(_STRING, update.group(group) or ""))

    return LoadPath(strings("cons") + strings("prefix") + strings("whole") + current.before,
                    current.after + strings("suffix"))


@dataclass
class Binding:
    name_token: Token
    type: str = ""


class Parser(Lexer):
    def __init__(self, text: str, custom: CustomCommands, infixes: frozenset[str] = frozenset()) -> None:
        super().__init__(text)

        def mk(words: list[str]) -> re.Pattern[str]:
            return re.compile("^(?:" + "|".join(words) + ")$")

        self._import_re = mk(["needs", "loads", "loadt", *custom.imports])
        self._theorem_re = mk(["prove", "VECTOR_ARITH", "ARITH_RULE", "REAL_ARITH", *custom.prove_commands])
        self._definition_re = mk(["new_definition", "new_basic_definition", "define", *custom.definitions])
        self._def_other_re = mk(["new_recursive_definition"])
        self._inductive_re = mk(["new_inductive_definition"])
        # Infix names, to find the head of `x IN s = ...`.
        self._infixes = declared_infixes(text) | infixes
        self._constants: list[Definition] = []
        self._types: list[Definition] = []
        self._uri = ""

    def skip_to_next_statement(self, search_module_end: bool, item_indent: int) -> None:
        # The next call skips the current token. Do not check for `module`
        # and `end` here: a current `module` or `end` is handled by parse().
        # Skip comments first: the current token starts the statement.
        if self.next_skip_comments().type == TokenType.statement_separator:
            return
        # Not strictly necessary since next_token resets _cur.
        self._cur = None

        # With search_module_end, `end` tokens closing a module expression
        # are honored. Some modules hold no `;;`, and `end` is not always
        # followed by `;;`. A `begin`, `struct`, `sig` or `object` met while
        # skipping opens a block its `end` closes.
        # A `let`, `open` or `include` starting a line, indented no deeper
        # than the current item, and not opening a `let ... in` expression,
        # starts the next item.
        # Items are often not separated by `;;` inside modules (the kernel
        # in HOL Light's fusion.ml) and sometimes at the top level.
        pattern = _SKIP_RE[search_module_end]
        pos = self.pos
        begin_level = 0
        # The end and indent of the last comment met that starts its line,
        # so that an item after a comment spanning lines still starts a line.
        lead: tuple[int, int] | None = None
        while True:
            m = pattern.search(self.text, pos)
            if m is None:
                break
            tok = m.group(0)
            pos = m.end()
            if tok.startswith("'"):
                # A character literal.
                continue
            if tok == "(*":
                indent = self._line_indent(m.start(), lead)
                self._parse_comment(m.start())
                pos = self.pos
                if indent is not None:
                    lead = (pos, indent)
            elif tok == '"':
                self._parse_string(m.start())
                pos = self.pos
            elif tok[0] == "{":
                self._parse_quoted_string(m.start())
                pos = self.pos
            elif tok == "`":
                self._parse_term(m.start())
                pos = self.pos
            elif tok in _BLOCK_OPENERS:
                begin_level += 1
            elif tok in ("let", "open", "include"):
                indent = self._line_indent(m.start(), lead)
                if (
                    not begin_level
                    and indent is not None
                    and indent <= item_indent
                    and (tok != "let" or not self._is_let_in_expression(m.start()))
                ):
                    self.pos = m.start()
                    return
            elif tok == "end":
                if begin_level:
                    begin_level -= 1
                else:
                    self.pos = m.start()
                    return
            elif tok == "module":
                # Not a first-class `(module M : S)`, and not `let module M =
                # ... in` inside an expression. A `let module` starting a line
                # at the item's depth is read as a module: HOL Light's
                # impconv.ml defines its modules that way, and its code names
                # their values by module (`Impconv.IMP_REWRITE_TAC`).
                window = max(0, m.start() - 80)
                before = self.text[window:m.start()].rstrip()
                if before.endswith("("):
                    continue
                if re.search(r"\blet$", before):
                    indent = self._line_indent(window + len(before) - 3, lead)
                    if begin_level or indent is None or indent > item_indent:
                        continue
                self.pos = m.start()
                return
            else:
                # Past the matched `;;`.
                self.pos = pos
                return
        self.pos = len(self.text)

    def _line_indent(self, pos: int, lead: tuple[int, int] | None = None) -> int | None:
        """The column of the first character of pos's line, when only blanks and closed comments precede pos on it; else None.

        `lead` is the end and indent of a comment that starts its line. When it
        ends on pos's line, after an earlier one, its line's indent is pos's.
        """
        line_start = self.text.rfind("\n", 0, pos) + 1
        indent: int | None = None
        p = line_start
        if lead is not None and line_start < lead[0] <= pos:
            p, indent = lead
        while True:
            while p < pos and self.text[p].isspace():
                p += 1
            if indent is None:
                indent = p - line_start
            if p == pos:
                return indent
            if not self.text.startswith("(*", p):
                return None
            p, closed = comment_end(self.text, p)
            if not closed or p > pos:
                return None

    def _is_let_in_expression(self, pos: int) -> bool:
        """Whether the `let` at pos closes with an `in` before `;;`."""
        saved = self.save_state()
        self.pos = pos
        self._cur = None
        try:
            self.next_token()
            depth = 1
            while True:
                token = self.next_skip_comments()
                if (
                    token.type == TokenType.eof
                    or token.type == TokenType.statement_separator
                ):
                    return False
                if token.value == "let":
                    depth += 1
                elif token.value == "in" and depth - 1 == 0:
                    return True
                elif token.value == "in":
                    depth -= 1
        finally:
            self.reset_state(saved)

    def _parse_type(self, allow_comma: bool = False) -> str:
        def atom() -> str:
            result = ""
            token = self.next_skip_comments()
            if token.value == "(":
                if self.peek_skip_comments().value == "module":
                    # A package type, `(module S)`.
                    self._skip_until(")")
                    result = self.text[token.start_pos:self.expect(")").end_pos]
                else:
                    inner = self._parse_type(True)
                    self.expect(")")
                    result = f"({inner})"
            elif token.type == TokenType.identifier:
                result = token.get_value(self.text)
            elif token.value == "'":
                token = self.expect(TokenType.identifier)
                result = "'" + token.get_value(self.text)
            while (self.peek_skip_comments().type == TokenType.identifier
                   and self.peek().value not in OCAML_KEYWORDS):
                result = result + " " + self.next_token().get_value(self.text)
            return result

        def compound_type() -> str:
            result: list[str] = []
            while True:
                result.append(atom())
                token = self.peek_skip_comments()
                if token.value in ("->", "*") or (allow_comma and token.value == ","):
                    self.next_token()
                    result.append(", " if token.value == "," else " " + token.value + " ")
                elif token.value == "as":
                    # An alias, `t as 'a`.
                    self.next_token()
                    result.append(" as " + atom())
                    break
                else:
                    break
            return "".join(result)

        return compound_type()

    def _parse_pattern(self, allow_constructor: bool) -> list[Binding]:
        def atom() -> list[Binding]:
            result: list[Binding]
            token = self.next_skip_comments()
            if token.value == "lazy" or (token.type == TokenType.identifier and (token.value or "").endswith(".")):
                # `lazy p`, or a local open `M.(p)` or `M.[p]`: the names are those of p.
                return atom()
            if token.value == "(":
                # ( pattern [: type] )
                token = self.peek_skip_comments()
                operator = self._operator_name()
                if token.value == ")":
                    # unit pattern
                    self.next_token()
                    result = []
                elif operator is not None:
                    # ( operator ), including binding operators such as ( let* )
                    result = [Binding(operator)]
                elif token.value in ("type", "module"):
                    # Locally abstract types, `(type a b)`, and first-class
                    # modules, `(module X : S)`: no value is bound.
                    self._skip_until(")")
                    self.expect(")")
                    result = []
                else:
                    result = self._parse_pattern(True)
                    if self.match1(":"):
                        type_text = self._parse_type()
                        if len(result) == 1 and not result[0].type:
                            # A pattern with a single name is just a simple pattern.
                            result[0].type = type_text
                    self.expect(")")
            elif token.value == "[" or token.value == "[|":
                # list or array of patterns
                end_value = "|]" if token.value == "[|" else "]"
                result = self._parse_pattern(True)
                while self.match1(";"):
                    if self.peek_skip_comments().value == end_value:
                        break
                    result.extend(self._parse_pattern(True))
                self.expect(end_value)
            elif token.value == "{":
                # record pattern
                result = record_field()
                while self.match1(";"):
                    token = self.peek_skip_comments()
                    if token.value == "_":
                        self.next_token()
                        self.match1(";")
                        break
                    if token.value == "}":
                        break
                    result.extend(record_field())
                self.expect("}")
            elif token.value == "#":
                # A type abbreviation of polymorphic variants, `#t`.
                self.expect(TokenType.identifier)
                result = []
            elif token.value == "~":
                # An element of a labeled tuple: `~x`, `~(x : t)`, or `~x:p`.
                if self.peek_skip_comments().value == "(":
                    result = atom()
                else:
                    label = self.expect(TokenType.identifier)
                    result = atom() if self.match1(":") else [Binding(label)]
            elif token.type == TokenType.string or (token.value or "")[:1].isdigit() or (
                    (token.value or "")[:1] == "'" and len(token.value or "") > 1):
                # A constant, which binds nothing: a string, a number, or a
                # character literal (a lone `'` is a type variable's quote).
                result = []
            elif token.type == TokenType.identifier:
                # identifier
                result = [] if token.value == "_" else [Binding(token)]
                first = token.get_value(self.text)[:1]
                if allow_constructor and first.isupper() and first.isascii():
                    # constructor?
                    token = self.peek_skip_comments()
                    if token.type == TokenType.identifier:
                        # constructor with one argument
                        self.next_token()
                        result = [] if token.value == "_" else [Binding(token)]
                    elif (token.value or "") in ("(", "[", "{"):
                        # constructor with a pattern
                        result = self._parse_pattern(False)
            else:
                raise ParserError("identifier, (, or [ expected", token)
            return result

        def record_field() -> list[Binding]:
            field = self.next_skip_comments()
            if field.type != TokenType.identifier:
                raise ParserError("field name: identifier expected", field)
            result = [Binding(field)]
            if self.match1(":"):
                result[0].type = self._parse_type()
            if self.match1("="):
                return self._parse_pattern(True)
            return result

        def cons() -> list[Binding]:
            result: list[Binding] = []
            while True:
                result.extend(atom())
                # `::` conses; `..` makes a character range.
                if self.peek_skip_comments().value not in ("::", ".."):
                    break
                self.next_token()
            return result

        def tup() -> list[Binding]:
            result: list[Binding] = []
            while True:
                result.extend(cons())
                if self.match1("as"):
                    result.append(Binding(self.expect(TokenType.identifier)))
                if self.peek_skip_comments().value != ",":
                    break
                self.next_token()
            return result

        return tup()

    def _operator_name(self) -> Token | None:
        """After `(`: an operator name such as `+` or `let*` and its `)`, consumed; else None, consuming nothing."""
        state = self.save_state()
        name = self.next_skip_comments()
        if name.value in ("let", "and"):
            operator = self.next_token()
            if operator.type != TokenType.operator or operator.start_pos != name.end_pos:
                self.reset_state(state)
                return None
            name = Token(TokenType.operator, name.start_pos, operator.end_pos,
                         self.text[name.start_pos:operator.end_pos])
        if name.type == TokenType.operator and self.match1(")") is not None:
            return name
        self.reset_state(state)
        return None

    def _skip_attributes(self) -> None:
        """Skip attributes such as `[@inline]` at the current position."""
        while self.peek_skip_comments().value == "[":
            state = self.save_state()
            self.next_token()
            if not (self.peek().value or "").startswith("@"):
                self.reset_state(state)
                return
            self._skip_until("]")
            self.match1("]")

    def _skip_until(self, stop: str) -> None:
        """Skip tokens until `stop` outside brackets, such as an unmatched `)` (not consumed)."""
        depth = 0
        while True:
            token = self.peek_skip_comments()
            if token.type == TokenType.eof or token.type == TokenType.statement_separator:
                return
            if token.value == stop and depth == 0:
                return
            if token.value in _OPEN_BRACKETS:
                depth += 1
            elif token.value in _CLOSE_BRACKETS:
                depth -= 1
            self.next_token()

    def _parse_parameter(self) -> list[Binding]:
        token = self.peek_skip_comments()
        if token.value == "~":
            # Labeled parameters.
            self.next_token()
            if self.match1("("):
                name_token = self.expect(TokenType.identifier)
                type_text = ""
                if self.match1(":"):
                    type_text = self._parse_type()
                self.expect(")")
            else:
                name_token = self.expect(TokenType.identifier)
                type_text = ""
                if self.match1(":"):
                    return self._parse_pattern(False)
            return [Binding(name_token, type_text)]
        if token.value == "?":
            # Optional parameters.
            self.next_token()
            if self.match1("("):
                name_token = self.expect(TokenType.identifier)
                type_text = ""
                if self.match1(":"):
                    type_text = self._parse_type()
                if self.match1("="):
                    # A default value: skip the expression.
                    self._skip_until(")")
                self.expect(")")
            else:
                name_token = self.expect(TokenType.identifier)
                type_text = ""
                if self.match1(":"):
                    if self.match1("("):
                        # ?x:(pattern [: type] [= default])
                        result = self._parse_pattern(True)
                        if self.match1(":"):
                            self._parse_type()
                        if self.match1("="):
                            self._skip_until(")")
                        self.expect(")")
                        return result
                    return self._parse_pattern(False)
            return [Binding(name_token, type_text)]
        return self._parse_pattern(False)

    def _parse_let_binding_lhs(self) -> list[Binding]:
        """Left hand side of a let binding (`=` not included, may be missing)."""
        result = self._parse_pattern(False)
        types: list[str] = []
        while True:
            token = self.peek_skip_comments()
            if token.value == ":>":
                self._skip_until("=")
                return result
            if token.value == ":" or token.value == "=":
                break
            par = self._parse_parameter()
            if len(par) == 1 and par[0].type:
                types.append(par[0].type)
            else:
                types.append("?")
        if token.value == ":":
            self.next_token()
            type_text = self._parse_type()
            if len(result) == 1 and not result[0].type:
                types.append(type_text)
                result[0].type = " -> ".join(
                    f"({t})" if "->" in t else t for t in types
                )
        return result

    def _parse_type_params(self) -> None:
        def type_param() -> None:
            token = self.next_skip_comments()
            if (token.value or "") in ("+", "-", "+!", "-!", "!-", "!+"):
                token = self.next_token()
            if token.value != "'":
                raise ParserError("' expected", token)
            self.expect(TokenType.identifier)

        if self.match1("("):
            while True:
                type_param()
                if not self.match1(","):
                    break
        else:
            type_param()

    def _parse_extended_module_path(self) -> str:
        result = ""
        while True:
            token = self.expect(TokenType.identifier)
            result += token.get_value(self.text)
            token = self.peek_skip_comments()
            if token.value == "(":
                self.next_token()
                inner = self._parse_extended_module_path()
                self.expect(")")
                result += f"({inner})"
            elif token.value == ".":
                result += "."
            else:
                break
        return result

    def _parse_mod_constraint(self) -> None:
        token = self.next_skip_comments()
        if token.value == "type":
            token = self.peek_skip_comments()
            if (token.value or "") in ("+", "-", "+!", "-!", "!-", "!+", "'", "("):
                self._parse_type_params()
            # should be [extended-module-path.]typeconst-name
            self._parse_extended_module_path()
            self._expect_equals()
            self._parse_type()
            if self.match1("constraint"):
                self._parse_type()
                self.expect("=")
                self._parse_type()
        elif token.value == "module" and self.match1("type"):
            self._parse_extended_module_path()
            self._expect_equals()
            self._parse_module_type()
        elif token.value == "module":
            self._parse_extended_module_path()
            self._expect_equals()
            self._parse_extended_module_path()
        else:
            raise ParserError("type or module expected", token)

    def _expect_equals(self) -> None:
        """`=`, or `:=` in a destructive substitution."""
        token = self.next_skip_comments()
        if token.value not in ("=", ":="):
            raise ParserError("= expected", token)

    def _skip_block(self) -> None:
        """After `struct`, `sig`, `object` or `begin`: skip to its `end`, consumed."""
        depth = 1
        while depth:
            token = self.next_skip_comments()
            if token.type == TokenType.eof:
                return
            if token.value in _BLOCK_OPENERS:
                depth += 1
            elif token.value == "end":
                depth -= 1

    def _parse_functor_parameters(self) -> None:
        """Functor parameters, `(X : S)` or `()`, as many as there are."""
        while self.match1("("):
            if self.match1(")"):
                continue
            self.expect(TokenType.identifier)
            self.expect(":")
            self._parse_module_type()
            self.expect(")")

    def _parse_module_type(self) -> None:
        """Parses module types. Currently, does not return anything."""
        token = self.peek_skip_comments()
        if token.value == "(":
            self.next_token()
            self._parse_module_type()
            self.expect(")")
        elif token.value == "sig":
            self.next_token()
            self._skip_block()
        elif token.value == "functor":
            self.next_token()
            self._parse_functor_parameters()
            self.expect("->")
            self._parse_module_type()
        elif token.value == "module":
            # module type of M
            self.next_token()
            self.expect("type")
            self.expect("of")
            self._parse_extended_module_path()
        elif token.type == TokenType.identifier:
            self._parse_extended_module_path()
        else:
            raise ParserError("Module type expected", token)
        if self.match1("with"):
            while True:
                self._parse_mod_constraint()
                if not self.match1("and"):
                    break

    def _parse_module_expr(self) -> bool:
        """Parses a module expr. Only the start of `struct` is consumed."""
        token = self.next_skip_comments()
        if token.value == "struct":
            return True
        if token.value == "(":
            if self.peek_skip_comments().value == "val":
                # Unpacking a first-class module.
                self._skip_until(")")
                self.expect(")")
                return False
            inner = self._parse_module_expr()
            if inner:
                # Closing ')' is not consumed (silently ignored after the end).
                return inner
            if self.match1(":"):
                self._parse_module_type()
            self.expect(")")
        elif token.value == "functor":
            self._parse_functor_parameters()
            self.expect("->")
            return self._parse_module_expr()
        elif token.type != TokenType.identifier:
            raise ParserError("Unsupported module expression", token)
        # Applications, `F (X)`, `G ()`, or `F (struct ... end)`: no body of
        # the module being defined.
        while self.match1("("):
            if self.match1(")"):
                continue
            if self._parse_module_expr():
                self._skip_block()
            self.expect(")")
        return False

    def _parse_module_definition(self) -> Token | None:
        """`module` is already consumed. Returns the name token for `struct`."""
        if self.match1("type"):
            self.expect(TokenType.identifier)
            self.expect("=")
            self._parse_module_type()
            return None
        self.match1("rec")
        name_token = self.expect(TokenType.identifier)
        self._parse_functor_parameters()
        token = self.next_skip_comments()
        if token.value == ":":
            self._parse_module_type()
            token = self.next_skip_comments()
        if token.value != "=":
            raise ParserError("= expected after a module declaration", token)
        return name_token if self._parse_module_expr() else None

    def _find_top_level_ands(self) -> list[LexerState]:
        """States after each `and` starting a new binding of this `let`.

        Finds `and` tokens not nested in brackets, `begin ... end`, or inner
        `let ... in` expressions. The parser state is not changed.
        """
        saved = self.save_state()
        result: list[LexerState] = []
        depth = 0
        let_depth = 0
        while True:
            token = self.next_skip_comments()
            if token.type == TokenType.eof or token.type == TokenType.statement_separator:
                break
            value = token.value or ""
            if value in _OPEN_BRACKETS or value in _BLOCK_OPENERS:
                depth += 1
            elif value in _CLOSE_BRACKETS or value == "end":
                depth -= 1
                if depth < 0:
                    break
            elif value == "let":
                let_depth += 1
            elif value == "in":
                let_depth = max(0, let_depth - 1)
            elif value == "and":
                if depth == 0 and let_depth == 0:
                    result.append(self.save_state())
        self.reset_state(saved)
        return result

    def _add_definition(self, uri: str, definitions: list[Definition],
                        module_stack: list[Module | None], name: str, def_type: DefinitionType,
                        content: str, offset: int, position: Position) -> None:
        module = module_stack[-1] if module_stack else None
        definitions.append(
            Definition(name, def_type, content, module, offset, uri, position)
        )

    def _add_constants(self, uri: str, name: str, token: Token, inductive: bool) -> None:
        """Record the constants that the definition `name`'s term token introduces."""
        if token.type != TokenType.term:
            return
        term = token.get_value(self.text)[1:-1]
        for constant, at in term_constants(term, self._infixes, inductive):
            offset = token.start_pos + 1 + at
            line = line_number(self._line_starts, offset)
            found = Definition(constant, DefinitionType.constant, term, None, offset, uri,
                               Position(line, offset - self._line_starts[line]))
            found.defined_by = name
            self._constants.append(found)

    def _parse_binding(self, uri: str, definitions: list[Definition],
                       module_stack: list[Module | None]) -> None:
        """Classifies one binding of the current `let`."""
        lhs = self._parse_let_binding_lhs()
        # `let R_RULES, R_INDUCT, R_CASES = new_inductive_definition `...``.
        state = self.save_state()
        if lhs and self.next_skip_comments().value == "=":
            self._skip_while_eq("(")
            if self._inductive_re.match(self.next_skip_comments().value or ""):
                self._skip_while_eq("(")
                self._add_constants(uri, lhs[0].name_token.get_name(self.text),
                                    self.next_skip_comments(), True)
        self.reset_state(state)
        if len(lhs) == 1 and self.next_skip_comments().value == "=":
            name = lhs[0].name_token.get_name(self.text)
            pos = lhs[0].name_token.start_pos
            position = lhs[0].name_token.get_start_position(self._line_starts)
            self._skip_while_eq("(")
            token = self.next_skip_comments()
            # `time f x` evaluates `f x` (e.g., `let TH = time prove(...)`).
            if token.value == "time":
                self._skip_while_eq("(")
                token = self.next_skip_comments()
            if token.type == TokenType.term:
                self._add_definition(
                    uri, definitions, module_stack,
                    name, DefinitionType.term,
                    token.get_value(self.text)[1:-1], pos, position,
                )
                return
            value = token.value or ""
            if self._theorem_re.match(value):
                self._skip_while_eq("(")
                # Accept terms, strings, and identifiers.
                token = self.next_skip_comments()
                if token.type in (TokenType.term, TokenType.string):
                    text = token.get_value(self.text)[1:-1]
                    self._add_definition(uri, definitions, module_stack,
                                         name, DefinitionType.theorem, text, pos, position)
                    return
                if token.type == TokenType.identifier:
                    self._add_definition(
                        uri, definitions, module_stack,
                        name, DefinitionType.theorem,
                        token.get_value(self.text), pos, position,
                    )
                    return
                if token.type != TokenType.statement_separator:
                    # `;;` here is an alias for a theorem-producing function.
                    self._report(f"Unparsed theorem: {name}", pos, uri)
            elif self._definition_re.match(value):
                self._skip_while_eq("(")
                token = self.next_skip_comments()
                self._add_constants(uri, name, token, False)
                if token.type in (TokenType.term, TokenType.string):
                    text = token.get_value(self.text)[1:-1]
                    self._add_definition(uri, definitions, module_stack,
                                         name, DefinitionType.definition, text, pos, position)
                    return
                if token.type == TokenType.identifier:
                    self._add_definition(
                        uri, definitions, module_stack,
                        name, DefinitionType.definition,
                        token.get_value(self.text), pos, position,
                    )
                    return
                if token.type != TokenType.statement_separator:
                    self._report(f"Unparsed definition: {name}", pos, uri)
            elif self._def_other_re.match(value):
                # Skip the next token.
                self.next_token()
                self._skip_while_eq("(")
                token = self.next_skip_comments()
                self._add_constants(uri, name, token, False)
                if token.type in (TokenType.term, TokenType.string):
                    text = token.get_value(self.text)[1:-1]
                    self._add_definition(uri, definitions, module_stack,
                                         name, DefinitionType.definition, text, pos, position)
                    return
                if token.type == TokenType.identifier:
                    self._add_definition(
                        uri, definitions, module_stack,
                        name, DefinitionType.definition,
                        token.get_value(self.text), pos, position,
                    )
                    return
                self._report(f"Unparsed definition(2): {name}", pos, uri)
        # Default case.
        for binding in lhs:
            name = binding.name_token.get_name(self.text)
            pos = binding.name_token.start_pos
            position = binding.name_token.get_start_position(self._line_starts)
            self._add_definition(uri, definitions, module_stack,
                                 name, DefinitionType.other, binding.type, pos, position)

    def _parse_let_statement(self, uri: str, definitions: list[Definition],
                             module_stack: list[Module | None]) -> None:
        """`let` is already consumed. Records the bindings it defines."""
        if (self.peek().value or "").startswith("%"):
            # An extension node, `let%ext`: its meaning is up to a preprocessor.
            return
        if self.peek_skip_comments().value in ("module", "open", "exception"):
            # `let module`, `let open`, `let exception`: local, and no value.
            return
        self._skip_attributes()
        if self.peek_skip_comments().value == "rec":
            self.next_token()
            self._skip_attributes()
        # `let a = ... and b = ...`: states after each top-level `and`.
        and_states = self._find_top_level_ands()
        self._parse_binding(uri, definitions, module_stack)
        for and_state in and_states:
            self.reset_state(and_state)
            try:
                self._parse_binding(uri, definitions, module_stack)
            except ParserError as err:
                self._report(f"Error: {err}", err.token, uri)

    def _scan_imports(self, dependencies: list[Dependency]) -> list[tuple[int, LoadPath]]:
        """Record every import call with its string argument, wherever it
        sits, under the load path at that point, and every type a type
        command with a string argument makes (`_add_types`). Returns the
        load path updates."""
        state = self.save_state()
        prev: Token | None = None
        # A type command, and whether its `(` has been read.
        type_command: Token | None = None
        type_paren = False
        load_path = LoadPath()
        updates: list[tuple[int, LoadPath]] = []
        while True:
            token = self.next_token()
            if token.type == TokenType.eof:
                break
            if token.type != TokenType.comment:
                if type_command is not None and token.type == TokenType.string and self.text[token.start_pos] == '"':
                    self._add_types(type_command, token)
                    type_command = None
                elif type_command is not None and token.value == "(" and not type_paren:
                    type_paren = True
                else:
                    type_command = None
                    if token.type == TokenType.identifier and token.value in _TYPE_COMMANDS:
                        type_command, type_paren = token, False
                    elif token.value == "the_type_constants":
                        self._add_kernel_types(token)
            if token.value == "load_path":
                update = _LOAD_PATH_UPDATE_RE.match(self.text, token.end_pos)
                if update is not None:
                    load_path = _updated_load_path(update, load_path)
                    updates.append((update.end(), load_path))
            if (
                prev is not None
                and prev.type == TokenType.identifier
                and self._import_re.match(prev.value or "")
                and token.type == TokenType.string
                # Not a quoted string: `needs {|a.ml|}` is not read.
                and self.text[token.start_pos] == '"'
                # Skip very long strings: most definitely invalid
                # (probably not properly closed yet).
                and token.end_pos - token.start_pos <= 2000
            ):
                text = token.get_value(self.text)[1:-1]
                # Ignore multiline strings: legal OCaml, but a path
                # with a newline never resolves to a file.
                if "\n" not in text:
                    dependencies.append(
                        Dependency(
                            text,
                            (prev.value or "") == "loads",
                            Range(
                                token.get_start_position(self._line_starts),
                                token.get_end_position(self._line_starts),
                            ),
                            load_path,
                        )
                    )
            prev = token
        self.reset_state(state)
        return updates

    def _add_type(self, name: str, offset: int, content: str, arity: int | None = None) -> Definition:
        line = line_number(self._line_starts, offset)
        made = Definition(name, DefinitionType.hol_type, " ".join(content.split()), None,
                          offset, self._uri, Position(line, offset - self._line_starts[line]))
        made.type_arity = arity
        self._types.append(made)
        return made

    def _add_types(self, command: Token, string: Token) -> None:
        """The types the type command makes, given its string argument:
        `new_type("ind",0)`, `new_type_definition "real" ...`, `new_type_abbrev("point",`:real^2`)`,
        and each `name = ...` of `define_type "list = NIL | CONS A list"`,
        where `;` separates several."""
        text = string.get_value(self.text)[1:-1]
        start = string.start_pos + 1
        name = command.value or ""
        if name in _TYPES_DEFINING_COMMANDS:
            # HOL Light reads the string's value: an escaped `\n` is a newline
            # (it ends a comment), and a backslash-newline is nothing (`\` in
            # 4CT/'s long clauses is no name). `at` maps it to the source.
            text, at = _unescape(text)
            text = _blank_hol_comments(text)
            # `;` separates types, but not inside the braces of a record.
            depth = 0
            clause_start = 0
            made: list[Definition] = []
            # The names in the constructors' argument types, for all of them.
            parameters: list[str] = []
            for i, char in enumerate(text + ";"):
                if char in "({":
                    depth += 1
                elif char in ")}":
                    depth -= 1
                elif char == ";" and depth <= 0:
                    clause = text[clause_start:i]
                    m = _TYPE_CLAUSE_RE.match(clause)
                    if m is not None:
                        made.append(self._add_type(m.group(1), start + at[clause_start + m.start(1)],
                                                   f'{name} "{clause.strip()}"'))
                        parameters += _argument_type_names(clause[m.end():])
                    clause_start = i + 1
            names = {t.name for t in made}
            shared = list(dict.fromkeys(p for p in parameters if p not in names))
            for t in made:
                t.type_parameters = shared
            return
        if not _HOL_TYPE_NAME_RE.fullmatch(text):
            return
        content = self.text[command.start_pos:string.end_pos]
        # The arity of `new_type`, the type of `new_type_abbrev`.
        rest = _TYPE_COMMAND_REST_RE.match(self.text, string.end_pos)
        content += rest.group(0) if rest is not None else " ..."
        arity: int | None = None
        if name == "new_type_abbrev":
            # An abbreviation is never a type constructor (HOL Light's get_type_arity fails on it).
            arity = 0
        elif name == "new_type" and rest is not None and rest.group(1) is not None:
            arity = int(rest.group(1))
        self._add_type(text, start, content, arity)

    def _add_kernel_types(self, token: Token) -> None:
        """The types of the kernel's `the_type_constants = ref ["bool",0; "fun",2]`."""
        m = _KERNEL_TYPES_RE.match(self.text, token.end_pos)
        if m is None:
            return
        for pair in _KERNEL_TYPE_RE.finditer(m.group(1)):
            self._add_type(pair.group(1), m.start(1) + pair.start(1),
                           f'the_type_constants: "{pair.group(1)}", arity {pair.group(2)}', int(pair.group(2)))

    def parse(self, uri: str) -> ParseResult:
        self.pos = 0
        self._cur = None
        self._constants = []
        self._types = []
        self._uri = uri

        global_module = Module("", None, 0, uri, Position(0, 0))
        definitions: list[Definition] = []
        dependencies: list[Dependency] = []
        modules: list[Module] = []
        # The modules being read, innermost last. `open struct` and `include
        # struct` push the enclosing module again (None at the top level):
        # their values belong to it.
        module_stack: list[Module | None] = []
        # Depths of the open `module rec` statements: an `and` at one of them
        # starts the next module.
        recursive_depths: set[int] = set()

        # Imports sit anywhere in a statement (`then loads "x"`), so they get their own scan.
        load_path_updates = self._scan_imports(dependencies)

        while self.peek().type != TokenType.eof:
            # Save and restore the state at the end of the loop: parsing may
            # consume a statement separator, which must not be skipped.
            # (For example, `let x;;` consumes its own `;;`.)
            state = self.save_state()

            # Safe to consume: the position is restored from `state`.
            statement_token = self.next_skip_comments()
            statement_value = statement_token.value or ""
            first_definition = len(definitions)

            if statement_value == "module" and self.peek_skip_comments().value == "rec":
                recursive_depths.add(len(module_stack))
            elif statement_value not in ("and", "end"):
                recursive_depths.discard(len(module_stack))

            try:
                if statement_value == "let":
                    self._parse_let_statement(uri, definitions, module_stack)
                elif statement_value == "module" or (statement_value == "and" and len(module_stack) in recursive_depths):
                    module_name_token = self._parse_module_definition()
                    if module_name_token is not None:
                        pos = module_name_token.start_pos
                        name = module_name_token.get_value(self.text)
                        parent = module_stack[-1] if module_stack else None
                        module = Module(
                            name, parent, pos, uri,
                            module_name_token.get_start_position(self._line_starts),
                        )
                        if parent is not None:
                            parent.modules.append(module)
                        module_stack.append(module)
                        modules.append(module)
                    # `module Module = struct` is not followed by `;;`.
                    continue
                elif statement_value == "end":
                    if module_stack:
                        module = module_stack.pop()
                        if module is not None and module not in module_stack:
                            module.end = statement_token.end_pos
                            module.end_position = statement_token.get_end_position(self._line_starts)
                    else:
                        self._report("Unexpected end", statement_token, uri)
                    # Some `end` tokens are not followed by `;;`.
                    continue
                elif statement_value in ("open", "include"):
                    self.match1("!")
                    if self.match1("struct"):
                        # Its values belong to the enclosing module.
                        module_stack.append(module_stack[-1] if module_stack else None)
                        continue
                    name_token = self.expect(TokenType.identifier)
                    # A functor application, `open F (X)`, opens no module path.
                    if self.peek_skip_comments().value != "(":
                        module = (module_stack[-1] if module_stack else None) or global_module
                        decl = OpenDecl(
                            name_token.get_value(self.text),
                            statement_token.start_pos,
                            name_token.end_pos,
                        )
                        if statement_value == "include":
                            module.include_decls.append(decl)
                        else:
                            module.open_decls.append(decl)
            except ParserError as err:
                self._report(f"Error: {err}", err.token, uri)

            self.reset_state(state)
            # lastIndexOf('\n', startPos - 1): the newline at or before the token.
            line_start = self.text.rfind("\n", 0, statement_token.start_pos) + 1
            column = statement_token.start_pos - line_start
            self.skip_to_next_statement(len(module_stack) > 0, column)
            if len(definitions) > first_definition:
                end = self.pos
                while end > statement_token.start_pos and self.text[end - 1].isspace():
                    end -= 1
                source_range = Range(statement_token.get_start_position(self._line_starts),
                                     end_position(self._line_starts, end))
                for found in definitions[first_definition:]:
                    found.source_start = statement_token.start_pos
                    found.source_end = end
                    found.source_range = source_range

        unclosed: list[Module] = []
        for mod in module_stack:
            if mod is not None and mod not in unclosed:
                unclosed.append(mod)
                self._report(f"Unclosed module: {mod.name}", mod.start, uri)

        return ParseResult(definitions, modules, dependencies, global_module, constants=self._constants,
                           types=self._types, load_path_updates=load_path_updates)

    def _report(self, message: str, token_or_offset: Token | int | None, uri: str) -> None:
        """Warn about something the parser skipped or misread."""
        if isinstance(token_or_offset, Token):
            offset = token_or_offset.start_pos
        else:
            offset = token_or_offset
        if offset is None:
            line, col = 0, 0
        else:
            upto = self.text[:offset]
            line = len(upto.split("\n"))
            col = offset - (upto.rfind("\n") + 1) + 1
        logger.warning("%s %s:%d:%d", message, uri, line, col)
