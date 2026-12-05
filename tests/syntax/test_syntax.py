"""The parser against the syntax of the OCaml 5.5 manual and of HOL Light:
the cases in `cases/`, their expected results checked by OCaml's own parser,
through HOL Light's preprocessor for the `+hol` cases."""

import os
from pathlib import Path
from typing import NoReturn

import pytest
from ocaml_oracle import OcamlUnavailable, Reading, hol_command, ocaml_command, read_with_ocaml, read_with_parser
from syntax_cases import Case, read_categories, read_cases, split_cases

from hol_language_server_core.parser import DefinitionType

CASES = read_cases()


def unavailable(error: OcamlUnavailable) -> NoReturn:
    """Skips the OCaml checks, or fails them with REQUIRE_SYNTAX_ORACLES set, as in CI."""
    if os.environ.get("REQUIRE_SYNTAX_ORACLES"):
        pytest.fail(f"REQUIRE_SYNTAX_ORACLES is set, but {error}")
    pytest.skip(str(error))


def case_param(case: Case) -> object:
    marks = [] if case.known is None else [pytest.mark.xfail(strict=True, reason=case.known)]
    return pytest.param(case, id=case.name, marks=marks)


@pytest.mark.parametrize("case", [case_param(case) for case in CASES])
def test_parser_finds_what_the_case_expects(case: Case):
    result, reading = read_with_parser(case.text, f"/{case.file}")
    # In source order, as `read_with_parser` lists the names.
    kinds = [DefinitionType(d.def_type) for d in sorted(result.definitions, key=lambda d: d.offset)]
    assert (reading.items, kinds, reading.errors) == (case.expected_items(), case.expected_kinds(), [])


def read_cases_with(command: list[str], hol: bool, directory: Path) -> dict[str, Reading]:
    """The oracle's reading of each case with `hol` set as given, by case name."""
    paths: dict[str, str] = {}
    for case in CASES:
        if case.hol == hol:
            path = directory / f"{case.name}.ml"
            path.write_text(case.text, encoding="utf-8", newline="")
            paths[str(path)] = case.name
    return {paths[path]: reading for path, reading in read_with_ocaml(command, list(paths)).items()}


@pytest.fixture(scope="module")
def ocaml_readings(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Reading]:
    try:
        command = ocaml_command()
    except OcamlUnavailable as error:
        unavailable(error)
    return read_cases_with(command, False, tmp_path_factory.mktemp("cases"))


@pytest.fixture(scope="module")
def hol_readings(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Reading]:
    try:
        command = hol_command()
    except OcamlUnavailable as error:
        unavailable(error)
    return read_cases_with(command, True, tmp_path_factory.mktemp("hol_cases"))


@pytest.mark.parametrize("case", [pytest.param(case, id=case.name) for case in CASES if not case.hol])
def test_ocaml_reads_what_the_case_expects(case: Case, ocaml_readings: dict[str, Reading]):
    reading = ocaml_readings[case.name]
    assert (reading.items, reading.errors) == (case.expected_items(), [])


@pytest.mark.parametrize("case", [pytest.param(case, id=case.name) for case in CASES if case.hol])
def test_hol_light_reads_what_the_case_expects(case: Case, hol_readings: dict[str, Reading]):
    reading = hol_readings[case.name]
    assert (reading.items, reading.errors) == (case.expected_items(), [])


def test_every_category_has_a_case():
    categories = read_categories()
    assert len(categories) == len(set(categories))
    names = [case.name for case in CASES]
    assert len(names) == len(set(names))
    covered = {category for case in CASES for category in case.categories}
    assert sorted(set(categories) - covered) == []
    assert sorted(covered - set(categories)) == []


@pytest.mark.parametrize("header", ["(* case: b *) ", "  (* case: b *)", "(*case: b *)", "(* Case: b *)"])
def test_a_malformed_case_header_is_an_error(header: str):
    text = f"(* case: a *)\nlet x = 1\n{header}\nlet y = 2\n"
    with pytest.raises(ValueError, match=r"^f\.ml:3: malformed case comment"):
        split_cases("f.ml", text)
