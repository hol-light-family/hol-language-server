"""Tests of the parser, database, symbol search by name, and util."""

import logging
import os
from pathlib import Path

import pytest
from expectations import check_expectations, read_expectations
from hol_server_paths import EXAMPLES, HOL, PROJECT
from hol_language_server_core.config import default_settings
from hol_language_server_core.database import Database
from hol_language_server_core.parser import (
    CustomCommands,
    DefinitionType,
    OpenDecl,
    Parser,
    TokenType,
    parse_text,
    term_constants,
)
from hol_language_server_core.parser.statements import (  # pyright: ignore[reportPrivateUsage]
    _blank_hol_comments, _unescape)
from hol_language_server_core.service import HolLanguageService
from hol_language_server_core.text import TextDoc
from hol_language_server_core.util import difference, filter_map, read_text


def read_doc(*parts: str) -> TextDoc:
    path = os.path.join(EXAMPLES, *parts)
    with open(path, encoding="utf-8") as handle:
        return TextDoc(path, handle.read())


def example_service() -> HolLanguageService:
    settings = default_settings()
    settings.hol_path = HOL
    settings.workspace = PROJECT
    return HolLanguageService(settings)


# ======== Parser: what parse_text finds, and what it warns or skips. =========
@pytest.mark.parametrize(("statement", "before", "after"), [
    ('load_path := "a" :: !load_path;;', ("a",), ()),
    ('load_path := "a" :: "b" :: !load_path;;', ("a", "b"), ()),
    ('load_path := "a" :: (!load_path);;', ("a",), ()),
    ('load_path :=\n  "a" ::\n  !load_path;;', ("a",), ()),
    ('load_path := ["a"; "b"] @ !load_path;;', ("a", "b"), ()),
    ('load_path := !load_path @ ["a"; "b"];;', (), ("a", "b")),
    ('load_path := ["a"; "b"];;', ("a", "b"), ()),
    # Not string constants, or not code: not read.
    ('load_path := dir :: !load_path;;', (), ()),
    ('load_path := (Filename.concat (!hol_dir) "a") :: !load_path;;', (), ()),
    ('load_path := "a" :: !other;;', (), ()),
    ('load_path := "a" :: f !load_path;;', (), ()),
    ('let load_path = ref ["a"];;', (), ()),
    ('M.load_path := "a" :: !load_path;;', (), ()),
    ('(* load_path := "a" :: !load_path;; *)', (), ()),
    ('let s = "load_path := \\"a\\" :: !load_path;;";;', (), ()),
])
def test_parser_reads_load_path_updates_of_string_constants(statement: str, before: tuple[str, ...],
                                                            after: tuple[str, ...]):
    result = parse_text(statement + '\nneeds "x.ml";;\n', "/t.ml", CustomCommands())
    [dep] = result.dependencies
    assert (dep.load_path.before, dep.load_path.after) == (before, after)


@pytest.mark.parametrize(("text", "names"), [
    ('let s = {|needs "ghost.ml";;|};;\nneeds "real.ml";;', ["real.ml"]),
    ('needs {|quoted.ml|};;\nneeds "real.ml";;', ["real.ml"]),
    # Not closed: the rest of the file is in it.
    ('needs "real.ml";;\nlet s = {|\nneeds "ghost.ml";;', ["real.ml"]),
])
def test_quoted_strings_hold_no_loads(text: str, names: list[str]):
    assert [dep.name for dep in parse_text(text, "/t.ml", CustomCommands()).dependencies] == names


def test_load_path_updates_add_up_and_apply_to_later_loads():
    result = parse_text(
        'needs "x.ml";;\nload_path := "a" :: !load_path;;\nneeds "y.ml";;\n'
        'load_path := "b" :: !load_path;;\nload_path := !load_path @ ["c"];;\nneeds "z.ml";;\n',
        "/t.ml", CustomCommands())
    assert [(dep.load_path.before, dep.load_path.after) for dep in result.dependencies] == [
        ((), ()), (("a",), ()), (("b", "a"), ("c",))]


@pytest.mark.parametrize("name", ["definitions.ml", "modules.ml", "sources.ml", "quoted_strings.ml"])
def test_parser_finds_what_the_expect_comments_say(name: str):
    doc = read_doc(name)
    check_expectations(doc.text, parse_text(doc.text, doc.path, CustomCommands()))


def test_expectations_are_read_in_order_with_kinds_and_sources():
    definitions, modules = read_expectations(
        "(* expect: a TH:theorem@2:1-3:9 *)\n(* expect module: M *)\n(* not one *)")
    assert [(e.full_name, e.kind, e.source) for e in definitions] == [
        ("a", DefinitionType.other, None), ("TH", DefinitionType.theorem, (2, 1, 3, 9))]
    assert [e.full_name for e in modules] == ["M"]


def test_parser_definitions():
    doc = read_doc("definitions.ml")
    result = parse_text(doc.text, doc.path, CustomCommands())
    assert len(result.dependencies) == 1
    assert result.global_module.open_decls == []


def test_parser_modules():
    doc = read_doc("modules.ml")
    result = parse_text(doc.text, doc.path, CustomCommands())
    # vscode-hol-light misses newMap1 and exists1: they follow a `type`
    # item which is not ended by `;;`.
    assert len(result.dependencies) == 0
    open_at = doc.text.index("open Utils;;")
    assert result.global_module.open_decls == [OpenDecl("Utils", open_at, open_at + len("open Utils"))]
    mods = result.modules
    assert mods[0].modules == [mods[1], mods[2], mods[3]]
    assert all(mods[i + 1].start > mods[i].start for i in range(len(mods) - 1))


def parse_names(text: str, custom: CustomCommands | None = None) -> list[str]:
    return [
        f"{d.name}:{DefinitionType(d.def_type).name}:{d.content}"
        for d in parse_text(text, "x.ml", custom or CustomCommands()).definitions
    ]


def test_custom_commands_read_like_the_built_in_ones():
    text = "my_needs \"lib.ml\";;\nlet A = my_prove(`p`, TAC);;\nlet d = my_define `c = 1`;;\n"
    custom = CustomCommands(imports=["my_needs"], prove_commands=["my_prove"], definitions=["my_define"])
    assert parse_names(text) == ["A:other:", "d:other:"]
    assert parse_names(text, custom) == ["A:theorem:p", "d:definition:c = 1"]
    assert [d.name for d in parse_text(text, "x.ml", custom).dependencies] == ["lib.ml"]
    assert parse_text(text, "x.ml", CustomCommands()).dependencies == []


def test_character_literals_do_not_start_strings():
    text = (
        "let sep = if b then ';' else ':';;\n"
        "let q = Some '\"' and r = Some '\\'';;\n"
        "let s' = \"a\\\"b\" ^ s';;\n"
        "let f (x:'a) = x;;\n"
        "let needs s = s;;"
    )
    assert parse_names(text) == [
        "sep:other:", "q:other:", "r:other:", "s':other:", "f:other:", "needs:other:",
    ]


def test_time_prove_and_bindings_optional_parameters():
    assert parse_names("let TH = time prove\n (`x = x`, REFL_TAC);;") == ["TH:theorem:x = x"]
    assert parse_names(
        "let X1 = define `X1 = 1`\nand X2 = define `X2 = 2`\n"
        "and x3 = let a = 1 and b = 2 in a;;"
    ) == ["X1:definition:X1 = 1", "X2:definition:X2 = 2", "x3:other:"]
    assert parse_names(
        "let SIM_TAC ?(pre:tactic option) ?(canon=true) "
        "?(bridge:thm option = None) th = ALL_TAC;;"
    ) == ["SIM_TAC:other:"]


def test_operator_bindings_are_indexed():
    assert parse_names("let (=/) x y = x;;") == ["=/:other:"]
    assert parse_names("let ( >>= ) m f = m;;") == [">>=:other:"]


def test_term_constants_are_the_heads_of_definitions():
    def heads(term: str, infixes: frozenset[str] = frozenset(), inductive: bool = False) -> list[str]:
        return [name for name, _ in term_constants(term, set(infixes), inductive)]

    # Prefix, typed, and bracketed heads, and one constant per name.
    assert heads("fib 0 = 0 /\\ fib (n + 2) = fib n + fib (n + 1)") == ["fib"]
    assert heads("(f:num->num) x = x") == ["f"]
    assert heads("(vector l):A^N = lambda i. EL (i - 1) l") == ["vector"]
    assert heads("(/\\) = \\p q. p") == ["/\\"]
    # Clauses in brackets, under `!`, conditional, and with `<=>`.
    assert heads("(!n. 0 + n = n) /\\ (!m n. SUC m + n = SUC (m + n))") == ["+"]
    assert heads("!m n. m < n ==> f m n = 1") == ["f"]
    assert heads("(EVEN 0 <=> T) /\\ (!n. EVEN (SUC n) <=> ~EVEN n)") == ["EVEN"]
    # Infixes: declared, bound on the left, or symbols. Undeclared and with
    # nothing bound, `x IN s` reads as x applied to IN and s.
    assert heads("x IN s <=> s x") == ["x"]
    assert heads("x IN s <=> s x", frozenset({"IN"})) == ["IN"]
    assert heads("!s t. s INTER t = {x | x IN s /\\ x IN t}") == ["INTER"]
    assert heads("(s:A->bool) <=_c t <=> ?f. T") == ["<=_c"]
    # A `/\` or `==>` inside a binder on the right is not a clause.
    assert heads("sqrt x = @y. y pow 2 = x /\\ &0 <= y") == ["sqrt"]
    assert heads("p x <=> !y. y = x ==> q y") == ["p"]
    # Inductive rules: the head of each conclusion.
    assert heads("evens 0 /\\ (!n. evens n ==> evens (n + 2))", inductive=True) == ["evens"]


def test_constants_are_read_from_definitions():
    text = (
        'parse_as_infix("divides_alt",(12,"right"));;\n'
        "let D = new_definition `m divides_alt n <=> ?x. n = m * x`;;\n"
        "let R = new_recursive_definition num_RECURSION `r 0 = 0 /\\ r (SUC n) = r n`;;\n"
        "let A_RULES, A_INDUCT, A_CASES = new_inductive_definition `a 0 /\\ (!n. a n ==> a (SUC n))`;;\n"
        "let T1 = prove(`r 0 = 0`, ARITH_TAC);;\n"
    )
    found = parse_text(text, "x.ml", CustomCommands()).constants
    assert [(c.name, c.defined_by, text[c.offset:c.offset + len(c.name)]) for c in found] == [
        ("divides_alt", "D", "divides_alt"), ("r", "R", "r"), ("a", "A_RULES", "a"),
    ]
    # The constants are not OCaml definitions.
    assert parse_names(text) == ["D:definition:m divides_alt n <=> ?x. n = m * x",
                                 "R:definition:r 0 = 0 /\\ r (SUC n) = r n",
                                 "A_RULES:other:", "A_INDUCT:other:", "A_CASES:other:",
                                 "T1:theorem:r 0 = 0"]


def test_types_are_read_from_type_commands():
    text = (
        'let fusion_types = 1 in let the_type_constants = ref ["bool",0; "fun",2];;\n'
        'new_type("ind",0);;\n'
        'let num_tydef = new_basic_type_definition "num" ("mk_num","dest_num") NUM_EXISTS;;\n'
        'let real_tybij = define_quotient_type "real" ("mk_real","dest_real") `(treal_eq)`;;\n'
        'let list_INDUCT, list_RECURSION = define_type\n  "tm = V num | F (tm list);\n   fm = P tm";;\n'
        'let r = define_record_type "pt = { x: num; y: num }";;\n'
        'let s = define_type_raw (parse_inductive_type_specification "sum = INL A | INR B");;\n'
        'new_type_abbrev("triple", `:A#B#C`);;\n'
        'let one_tydef = new_type_definition "1" ("one_ABS","one_REP") EXISTS_ONE_REP;;\n'
        # Not types: the commands themselves, a name from elsewhere, and a comment.
        'let new_type(name,arity) = () ;;\n'
        'let mk n = new_type_definition n ("a","b") TH;;\n'
        '(* new_type("old",0);; *)\n'
    )
    found = parse_text(text, "x.ml", CustomCommands()).types
    assert [(t.name, text[t.offset:t.offset + len(t.name)], t.content) for t in found] == [
        ("bool", "bool", 'the_type_constants: "bool", arity 0'),
        ("fun", "fun", 'the_type_constants: "fun", arity 2'),
        ("ind", "ind", 'new_type("ind",0)'),
        ("num", "num", 'new_basic_type_definition "num" ...'),
        ("real", "real", 'define_quotient_type "real" ...'),
        ("tm", "tm", 'define_type "tm = V num | F (tm list)"'),
        ("fm", "fm", 'define_type "fm = P tm"'),
        ("pt", "pt", 'define_record_type "pt = { x: num; y: num }"'),
        ("sum", "sum", 'parse_inductive_type_specification "sum = INL A | INR B"'),
        ("triple", "triple", 'new_type_abbrev("triple", `:A#B#C`)'),
        ("1", "1", 'new_type_definition "1" ...'),
    ]
    assert all(t.def_type == DefinitionType.hol_type for t in found)
    # The arities the source says: none for new_type_definition and the like,
    # 0 for an abbreviation. define_type's are the names in its constructors'
    # argument types, other than the types it makes.
    assert [(t.name, t.type_arity, t.type_parameters) for t in found] == [
        ("bool", 0, None), ("fun", 2, None), ("ind", 0, None), ("num", None, None), ("real", None, None),
        ("tm", None, ["num", "list"]), ("fm", None, ["num", "list"]), ("pt", None, ["num"]), ("sum", None, ["A", "B"]),
        ("triple", 0, None), ("1", None, None),
    ]
    # The types are not OCaml definitions.
    assert "ind" not in parse_names(text) and "num_tydef:other:" in parse_names(text)


def test_auto_record_types_skip_hol_comments():
    # As s2n-bignum's arm/proofs/instruction.ml: HOL Light's lexer skips `//`
    # comments, so their words are not in the fields' types.
    text = (
        'let st_INDUCT,st_RECURSION,st_COMPONENTS =\n'
        '  define_auto_record_type\n'
        '   "st =\n'
        '     { PC: int64;            // the program counter\n'
        '       events: event list    // Observable events\n'
        '     }";;\n'
    )
    [st] = parse_text(text, "x.ml", CustomCommands()).types
    assert (st.name, text[st.offset:st.offset + 2]) == ("st", "st")
    assert st.content == 'define_auto_record_type "st = { PC: int64; events: event list }"'
    assert st.type_parameters == ["int64", "event", "list"]


def test_define_type_skips_hol_comments():
    # A comment's brackets and `;` do not split or end the clause, and its
    # words are not in the type. A comment before the first clause is skipped.
    text = (
        'let t = define_type "// a header\n'
        '  mytree = Lf | Nd mytree // a comment ( with ; stuff\n'
        '  A";;\n'
        # An escaped newline ends a comment, as HOL Light reads the string's value.
        'let u = define_type "other = Leaf | Node other // c\\n  B";;\n'
    )
    mytree, other = parse_text(text, "x.ml", CustomCommands()).types
    assert (mytree.name, text[mytree.offset:mytree.offset + 6]) == ("mytree", "mytree")
    assert mytree.type_parameters == ["A"]
    assert other.content == 'define_type "other = Leaf | Node other B"'
    assert other.type_parameters == ["B"]


def test_define_type_reads_the_string_value():
    # As 4CT/color.ml: a backslash-newline continues the string, so the
    # constructor after it is not a type parameter.
    text = 'let e = define_type "perm = P12 | \\\n   P21";;\n'
    [perm] = parse_text(text, "x.ml", CustomCommands()).types
    assert (perm.content, perm.type_parameters) == ('define_type "perm = P12 | P21"', [])


def test_hol_comments_are_whole_tokens():
    # A run of symbol characters is one HOL token: `->//` and `//_x` are no comments.
    assert _blank_hol_comments("x ->// y //_x z") == "x ->// y //_x z"
    assert _blank_hol_comments("a // b\nc // d") == "a     \nc     "


def test_ocaml_strings_are_unescaped():
    # The value, and where each character is in the source.
    assert _unescape(r'a\n\065\x42\\n\
   b') == ("a\nAB\\nb", [0, 1, 3, 7, 11, 13, 19, 20])


def test_numeric_literals_are_not_identifiers():
    tokens = []
    parser = Parser("[0x48; 0x8b; 1_000; 2.5e3]", CustomCommands())
    token = parser.next_token()
    while token.type != TokenType.eof:
        if token.type == TokenType.identifier:
            tokens.append(token.value)
        token = parser.next_token()
    assert tokens == []


def test_definitions_in_comments_are_not_detected():
    # Nested comments hold no definitions, and neither do our own
    # lookup comments that name definitions.
    assert parse_text("(*\nlet x = 3;; (* not a def of `x` *)\n*)\n", "x.ml", CustomCommands()).definitions == []
    result = parse_text(
        "let a = 1;;\n(* goto: -> HELPER_TAC th +3 => let HELPER_TAC th +4 *)\nlet b = 2;;\n",
        "x.ml",
        CustomCommands(),
    )
    assert [d.name for d in result.definitions] == ["a", "b"]


@pytest.mark.parametrize(("text", "names"), [
    # A string closed on its line hides a comment end, as in OCaml.
    ('(* "*)" *) let x = 1;;\n', ["x"]),
    # An unclosed one, as in a file being edited, hides nothing.
    ('(* needs "a.ml *)\nlet x = 1;;\n', ["x"]),
    # One that spans lines counts as unclosed: unlike OCaml, a `*)` after it ends the comment.
    ('(* "two\nlines *) let x = 1;;\n', ["x"]),
])
def test_strings_in_comments_count_when_closed_on_their_line(text: str, names: list[str]):
    assert [d.name for d in parse_text(text, "x.ml", CustomCommands()).definitions] == names


def test_raw_identifiers_are_names_not_keywords():
    # `\#and` as a parameter does not start a second binding.
    result = parse_text("let f \\#and = \\#and + 1\nlet \\#match = 2\n", "x.ml", CustomCommands())
    assert [d.name for d in result.definitions] == ["f", "match"]


def test_a_let_module_starting_a_line_is_a_module():
    # HOL Light's impconv.ml defines its modules this way and names their
    # values by module; one inside an expression is local.
    text = "let f =\nlet module M = struct let a = 1 end in\nM.a;;\nlet g = let module N = struct let b = 1 end in N.b;;\n"
    result = parse_text(text, "x.ml", CustomCommands())
    assert [d.full_name for d in result.definitions] == ["f", "M.a", "g"]
    assert [m.full_name for m in result.modules] == ["M"]


def test_module_rec_inside_module_rec_keeps_both_ands():
    text = ("module rec A : S = struct\n  module rec C : S = struct let c = 1 end\n"
            "  and D : S = struct let d = 1 end\nend\nand B : S = struct let b = 1 end\n")
    result = parse_text(text, "x.ml", CustomCommands())
    assert [m.full_name for m in result.modules] == ["A", "A.C", "A.D", "B"]


@pytest.mark.parametrize(("text", "names"), [
    # A comment before a `let` on its line does not hide the item.
    ("let x = 1\n(* note *) let y = 2\n", ["x", "y"]),
    ("(* a *) let x = 1\n(* b *) (* c *) open M\nlet y = 2\n", ["x", "y"]),
    # Indented deeper than the item, it stays inside it, as without the comment.
    ("let x = 1\n  (* note *) let y = 2\n", ["x"]),
    # A comment spanning lines counts from the line it starts.
    ("let x = 1\n(* a\n*) let y = 2\n", ["x", "y"]),
    ("let x = 1\n(* a\n   b *) (* c\n *) let y = 2\n", ["x", "y"]),
    ("let x = 1\n  (* a\n*) let y = 2\n", ["x"]),
    # A comment after code on its line starts no line, as the code would not.
    ("let x = 1 (* a\n*) let y = 2\n", ["x"]),
])
def test_an_item_may_follow_a_comment_on_its_line(text: str, names: list[str]):
    assert [d.name for d in parse_text(text, "x.ml", CustomCommands()).definitions] == names

def test_parser_warns_about_what_it_skips(caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.WARNING, logger="hol_language_server_core.parser"):
        parse_text("open 5;;\n", "x.ml", CustomCommands())
    assert [r.getMessage() for r in caplog.records] == ["Error: identifier expected x.ml:1:6"]


# ======== Index and dependencies: database, workspace, and base HOL. =========
def test_database_definitions_and_dependencies():
    doc = read_doc("definitions.ml")
    database = Database()
    database.index_document_with_dependencies(doc, HOL, ["."], True, CustomCommands())
    dep_path = os.path.join(EXAMPLES, "modules.ml")
    examples = {doc.path, dep_path}
    # 38 in vscode-hol-light (see modules.ml above).
    assert len({d.name for ds in database._definition_index.values() for d in ds
                if d.get_file_path() in examples}) == 40
    assert len({m.name for ms in database._module_index.values() for m in ms
                if m.get_file_path() in examples}) == 6
    assert {p for p in database.all_dependencies(doc.path)
            if not database.is_base_hol_light_file(p)} == examples
    _, mods = database.find_definitions_and_modules("Utils", doc.path, 0)
    [utils_mod] = mods
    all_deps = database.all_dependencies(doc.path)
    assert len(database.find_definitions("x", all_deps, True, set())) == 2
    assert database.find_definitions("const", all_deps, True, set()) == []
    assert (
        len(database.find_definitions("const", all_deps, True, {utils_mod})) == 1
    )
    # Pair is seen only after `open Utils`.
    dep_text = read_doc("modules.ml").text
    before_open = dep_text.index("let expr")
    after_open = dep_text.index("module Mmap")
    assert database.find_definitions_and_modules("Pair", dep_path, before_open) == ([], set())
    assert database.find_definitions_and_modules("Pair", dep_path, after_open) == (
        [],
        {utils_mod.modules[0]},
    )


def test_indexing_resolves_dependencies_and_reports_unresolved():
    service = example_service()
    main_path = os.path.join(PROJECT, "main.ml")
    unresolved = service.index(main_path, True)
    assert [dep.name for dep in unresolved] == ["missing.ml"]
    assert service.database.is_base_hol_light_file(os.path.join(HOL, "hol.ml"))


def test_indexing_a_workspace():
    service = example_service()
    assert [dep.name for dep in service.index_workspace()] == ["missing.ml"]
    assert [os.path.basename(s.path) for s in service.find_symbols("USES_CONTEXT")] == ["ctx.ml"]


def test_base_indexing_refuses_a_missing_or_wrong_hol_light_directory(tmp_path: Path):
    with pytest.raises(ValueError, match="No HOL Light directory"):
        Database().index_base_hol_light_files("", CustomCommands())
    with pytest.raises(ValueError, match="no hol.ml"):
        Database().index_base_hol_light_files(str(tmp_path), CustomCommands())


# ============ Symbols: find by name, rank exact full names first. ============
def test_symbols():
    service = example_service()
    service.index(os.path.join(PROJECT, "main.ml"), True)
    assert [s.path for s in service.find_symbols("ADD_SYM")] == [
        os.path.join(HOL, "hol.ml")
    ]
    # kernel.ml is indexed as a base file and ctx.ml uses it through `include Kernel`.
    assert [os.path.basename(s.path) for s in service.find_symbols("kfun2")] == ["kernel.ml"]


def test_find_symbols_ranks_exact_full_name_first(tmp_path: Path):
    first = tmp_path / "first.ml"
    first.write_text(
        "module A = struct\nmodule Mod = struct\nlet foo = 1;;\nend\nend\n",
        encoding="utf-8",
    )
    second = tmp_path / "second.ml"
    second.write_text("module Mod = struct\nlet foo = 2;;\nend\n", encoding="utf-8")
    service = example_service()
    service.index(str(first), True)
    service.index(str(second), True)
    assert [s.full_name for s in service.find_symbols("Mod.foo")] == [
        "Mod.foo",
        "A.Mod.foo",
    ]


def test_definitions_in_comments_are_not_indexed(tmp_path: Path):
    # tmp_path: a two-line synthetic probe, not a lookup case.
    path = tmp_path / "comment_defs.ml"
    path.write_text("(* let ghost = 1;; *)\nlet real = 1;;\n", encoding="utf-8")
    service = example_service()
    service.index(str(path), True)
    assert service.find_symbols("ghost") == []
    assert [s.full_name for s in service.find_symbols("real")] == ["real"]


# ========== Text and util: filter_map, difference, non-UTF8 input. ===========
def test_filter_map_and_difference():
    assert filter_map([1, 2, 3, 4, 5], lambda x: x * 2 if x % 2 == 0 else None) == [4, 8]
    assert filter_map([1, 2, 3, 4, 5], lambda x: None if x == 3 else x * 2) == [2, 4, 8, 10]
    assert difference({1, 2, 3, 4}, [3, 4, 5]) == [1, 2]
    assert difference([1, 2, 3], {1, 2, 3}) == []


def test_non_utf8_text_is_replaced_with_a_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    path = tmp_path / "latin1.ml"
    path.write_bytes(b"let x = 1;; (* caf\xe9 *)\r\n")
    with caplog.at_level(logging.WARNING, logger="hol_language_server_core.util"):
        assert read_text(str(path)) == "let x = 1;; (* caf\ufffd *)\r\n"
    assert "is not valid UTF-8" in caplog.text
