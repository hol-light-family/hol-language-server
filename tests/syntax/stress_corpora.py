"""Stress the parser on large corpora. Not part of the test suite.

Reads every file of each corpus with the parser and prints a report:
unreadable files, crashes, warnings, times, and how many files the parser
reads the same as OCaml's own parser (`ocaml_oracle.py`), which needs OCaml
5.5 or later on PATH. HOL Light sources are compared only with `HOL_PP` set
to HOL Light's preprocessor command (`hol.sh -pp`), through which OCaml then
reads them; without it they are read for crashes, warnings and times only.

    uv run python tests/syntax/stress_corpora.py [--only NAME...]
        [--path DIR...] [--hol-path DIR...] [--hol-light DIR] [--s2n-bignum DIR]

- The corpora: the OCaml compiler sources and ocamlformat's tests, compared
  with OCaml, and Flyspeck, read as HOL Light. Each is fetched at a pinned
  commit into a cache directory and reused from there.
- `--path` compares any directory of `.ml` files with OCaml; `--hol-path`
  reads any directory of HOL Light sources. `--hol-light` and `--s2n-bignum`
  read those checkouts as HOL Light.
- Without any of those four, every corpus runs; with one, only the corpora
  `--only` names.
"""

import argparse
import difflib
import os
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass

from ocaml_oracle import OcamlUnavailable, Reading, hol_command, ocaml_command, read_with_ocaml, read_with_parser


@dataclass(frozen=True)
class Corpus:
    name: str
    url: str
    commit: str
    # Directories inside the checkout to fetch and read.
    paths: tuple[str, ...]
    # Read as HOL Light instead of compared with OCaml.
    hol: bool


CORPORA = [
    # Branch 5.5.
    Corpus("ocaml", "https://github.com/ocaml/ocaml", "1e321f8cc6225179400ad57b357723123a0aba49",
           ("testsuite/tests", "stdlib", "parsing", "typing"), False),
    # Release 0.30.0.
    Corpus("ocamlformat", "https://github.com/ocaml-ppx/ocamlformat", "8700adc1dad91f5d38eac7dc857e881c3674db86",
           ("test/passing",), False),
    Corpus("flyspeck", "https://github.com/flyspeck/flyspeck", "32948714cdf06d700af2c993c9a92b7b551d7af5",
           ("text_formalization",), True),
]


def git(*arguments: str) -> str:
    return subprocess.run(["git", *arguments], check=True, capture_output=True, text=True).stdout.strip()


def checked_out(checkout: str) -> str | None:
    """The commit checked out in `checkout`, or None if there is none, as after an interrupted fetch."""
    if not os.path.isdir(os.path.join(checkout, ".git")):
        return None
    head = subprocess.run(["git", "-C", checkout, "rev-parse", "-q", "--verify", "HEAD"], capture_output=True, text=True)
    return head.stdout.strip() if head.returncode == 0 else None


def fetch(corpus: Corpus, cache: str) -> str:
    """The corpus checked out at its commit under `cache`, fetched if missing or incomplete."""
    checkout = os.path.join(cache, corpus.name)
    if checked_out(checkout) == corpus.commit:
        return checkout
    shutil.rmtree(checkout, ignore_errors=True)
    print(f"fetching {corpus.name} at {corpus.commit[:7]}", flush=True)
    git("init", "-q", checkout)
    git("-C", checkout, "remote", "add", "origin", corpus.url)
    git("-C", checkout, "sparse-checkout", "set", *corpus.paths)
    git("-C", checkout, "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", corpus.commit)
    git("-C", checkout, "checkout", "-q", "FETCH_HEAD")
    return checkout


def source_files(paths: list[str], suffixes: tuple[str, ...]) -> list[str]:
    files: list[str] = []
    for path in paths:
        if os.path.isfile(path):
            files.append(os.path.abspath(path))
            continue
        for root, dirs, names in os.walk(path):
            dirs.sort()
            files.extend(os.path.abspath(os.path.join(root, name)) for name in sorted(names) if name.endswith(suffixes))
    return files


def report(name: str, paths: list[str], hol: bool, oracle_command: list[str] | None, show: int) -> None:
    """Reads the `.ml` files under `paths` (and `.hl` ones when `hol`) and prints what it found,
    compared with what `oracle_command` reads unless it is None."""
    print(f"\n== {name}", flush=True)
    texts: dict[str, str] = {}
    unreadable: list[str] = []
    for path in source_files(paths, (".ml", ".hl") if hol else (".ml",)):
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                texts[path] = handle.read()
        except OSError as error:
            # Such as a dangling link the walk lists: report it and read on, without asking OCaml.
            unreadable.append(f"{path}: {error.strerror}")
    files = list(texts)
    compared = oracle_command is not None
    oracle: dict[str, Reading] = read_with_ocaml(oracle_command, files) if compared else {}
    rejected = 0
    crashed: list[str] = []
    differing: list[tuple[str, list[str]]] = []
    warned = 0
    warnings = 0
    definitions = 0
    timings: list[tuple[float, str]] = []
    for path in files:
        if compared and oracle[path].errors:
            rejected += 1
            continue
        start = time.perf_counter()
        try:
            _, got = read_with_parser(texts[path], path)
        except Exception:
            # A crash is a finding: count it and read on through the corpus.
            crashed.append(path + "\n" + traceback.format_exc())
            continue
        timings.append((time.perf_counter() - start, path))
        definitions += len(got.items["definition"])
        if compared and got.items != oracle[path].items:
            diff = difflib.unified_diff(oracle[path].lines(), got.lines(), "ocaml", "parser", lineterm="", n=0)
            differing.append((path, list(diff)[2:]))
        if got.errors:
            warned += 1
            warnings += len(got.errors)
    print(f"files: {len(files)}")
    print(f"unreadable (not read): {len(unreadable)}")
    if not compared:
        print("not compared with OCaml: HOL_PP is not set")
    else:
        print(f"rejected by OCaml (not compared): {rejected}")
    print(f"parser crashed: {len(crashed)}")
    print(f"parsed: {len(timings)} in {sum(t for t, _ in timings):.2f}s, definitions: {definitions}")
    if compared:
        print(f"equal to OCaml: {len(timings) - len(differing)}, differing: {len(differing)}")
    print(f"files with parser warnings: {warned} ({warnings} warnings)")
    for seconds, path in sorted(timings, reverse=True)[:5]:
        print(f"slowest: {seconds:.3f}s {path}")
    for entry in unreadable:
        print("unreadable:", entry)
    for crash in crashed:
        print("crash:", crash)
    for path, lines in differing[:show]:
        print("differs:", path)
        for line in lines:
            print("  " + line)


def hol_light_paths(checkout: str) -> list[str]:
    # `_opam` holds an opam switch's OCaml sources, not HOL Light.
    return [os.path.join(checkout, name) for name in sorted(os.listdir(checkout)) if name != "_opam"]


def main() -> None:
    names = [corpus.name for corpus in CORPORA]
    arguments = argparse.ArgumentParser(description="Stress the parser on large OCaml and HOL Light corpora.")
    arguments.add_argument("--only", nargs="+", choices=names,
                           help="downloaded corpora to run (default: all, or none with a local path)")
    arguments.add_argument("--path", nargs="+", default=[], help="local .ml files or directories to compare with OCaml")
    arguments.add_argument("--hol-path", nargs="+", default=[], help="local HOL Light files or directories to read")
    arguments.add_argument("--hol-light", help="a local HOL Light checkout to read")
    arguments.add_argument("--s2n-bignum", help="a local s2n-bignum checkout to read")
    arguments.add_argument("--cache", default=os.path.join(
        os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "hol-language-server", "stress"),
        help="where the downloaded corpora are kept (default: %(default)s)")
    arguments.add_argument("--show", type=int, default=0, help="differing files to print in full, per corpus")
    options = arguments.parse_args()
    local = options.path or options.hol_path or options.hol_light is not None or options.s2n_bignum is not None
    only = options.only if options.only is not None else ([] if local else names)
    selected = [corpus for corpus in CORPORA if corpus.name in only]
    ocaml: list[str] | None = None
    if options.path or any(not corpus.hol for corpus in selected):
        try:
            ocaml = ocaml_command()
        except OcamlUnavailable as error:
            sys.exit(f"{error}; install OCaml 5.5 or later, or leave out the corpora compared with OCaml")
    hol: list[str] | None = None
    if "HOL_PP" in os.environ:
        try:
            hol = hol_command()
        except OcamlUnavailable as error:
            sys.exit(f"{error}; install OCaml 5.5 or later, or unset HOL_PP to read HOL Light sources without comparing")
    for corpus in selected:
        checkout = fetch(corpus, options.cache)
        report(corpus.name, [os.path.join(checkout, path) for path in corpus.paths], corpus.hol,
               hol if corpus.hol else ocaml, options.show)
    if options.path:
        report("path", options.path, False, ocaml, options.show)
    if options.hol_path:
        report("hol-path", options.hol_path, True, hol, options.show)
    if options.hol_light is not None:
        report("hol-light", hol_light_paths(options.hol_light), True, hol, options.show)
    if options.s2n_bignum is not None:
        report("s2n-bignum", hol_light_paths(options.s2n_bignum), True, hol, options.show)


if __name__ == "__main__":
    main()
