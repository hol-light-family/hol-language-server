"""What the parser finds in a file, beside what OCaml's own parser reads there.

`ocaml_oracle.ml`, beside this file, prints through compiler-libs what the
parser should find: structure-level `let` names, `struct` modules, opens,
includes, and loads. `read_with_parser` reads the same from this
repository's parser, so the two compare kind by kind. Running OCaml needs
OCaml 5.5 or later on PATH, with compiler-libs. Reading HOL Light sources
also needs HOL Light's preprocessor command in `HOL_PP`, as `hol.sh -pp`
prints it.

Used by `test_syntax.py` on the cases, and by `stress_corpora.py` on whole
corpora.
"""

import logging
import os
import re
import shutil
import signal
import subprocess
from dataclasses import dataclass, field

from hol_language_server_core.parser import CustomCommands, ParseResult, parse_text
from hol_language_server_core.text import TextDoc

ORACLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ocaml_oracle.ml")
# What both readings list, in the words of the `expect` comments.
KINDS = ("definition", "module", "open", "include", "load")
# Files per OCaml process, to keep the command line short.
BATCH = 200
# Seconds an OCaml process may take: a start, and per file. A preprocessor that hangs
# then fails its file instead of the whole run. Reading a file takes well under a second.
TIMEOUT = 60
TIMEOUT_PER_FILE = 10
# Starts the error of a file OCaml died or hung on, instead of rejecting it.
ORACLE_FAILED = "OCaml failed: "
# The syntax cases follow the OCaml 5.5 manual.
MINIMUM_OCAML = (5, 5)


@dataclass
class Reading:
    # Full names by kind, each list in source order.
    items: dict[str, list[str]] = field(default_factory=lambda: {kind: [] for kind in KINDS})
    # OCaml's syntax error, or the parser's warnings.
    errors: list[str] = field(default_factory=list[str])

    def lines(self) -> list[str]:
        return [f"{kind} {name}" for kind in KINDS for name in self.items[kind]]


class OcamlUnavailable(Exception):
    pass


def ocaml_command() -> list[str]:
    """The command that runs `ocaml_oracle.ml`, or OcamlUnavailable saying why not."""
    ocaml = shutil.which("ocaml")
    if ocaml is None:
        raise OcamlUnavailable("ocaml is not on PATH")
    vnum = subprocess.run([ocaml, "-vnum"], capture_output=True, text=True, timeout=TIMEOUT)
    version = vnum.stdout.strip()
    match = re.match(r"(\d+)\.(\d+)", version)
    if vnum.returncode != 0 or match is None:
        raise OcamlUnavailable(f"`ocaml -vnum` gave no version: {(vnum.stdout + vnum.stderr).strip()!r}")
    if (int(match[1]), int(match[2])) < MINIMUM_OCAML:
        raise OcamlUnavailable(f"OCaml {version} is older than 5.5, which the syntax cases follow")
    command = [ocaml, "-I", "+compiler-libs", "ocamlcommon.cma", ORACLE]
    # With no file the oracle prints nothing; this run fails if compiler-libs is missing.
    trial = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT)
    if trial.returncode != 0:
        raise OcamlUnavailable(f"OCaml {version} cannot run ocaml_oracle.ml: {trial.stderr.strip()}")
    return command


def hol_command() -> list[str]:
    """The command that runs `ocaml_oracle.ml` through HOL Light's preprocessor, or OcamlUnavailable saying why not."""
    preprocessor = os.environ.get("HOL_PP", "").strip()
    if not preprocessor:
        raise OcamlUnavailable("HOL_PP is not set; set it to the output of `hol.sh -pp` to check the +hol cases")
    return [*ocaml_command(), "-pp", preprocessor]


def _run(argv: list[str], timeout: float) -> tuple[str, str | None]:
    """The output of `argv`, and why it failed, if it did. On a timeout it is killed with
    everything it started, such as a hung preprocessor."""
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               encoding="utf-8", errors="replace", start_new_session=True)
    try:
        output, errors = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        output, errors = process.communicate()
        return output, f"{ORACLE_FAILED}timed out after {timeout:.0f}s: {errors.strip()}"
    if process.returncode != 0:
        return output, f"{ORACLE_FAILED}exited with {process.returncode}: {errors.strip()}"
    return output, None


def read_with_ocaml(command: list[str], paths: list[str]) -> dict[str, Reading]:
    """OCaml's reading of each of `paths`. A file OCaml dies or hangs on gets that as its error,
    and the files after it are read by a new OCaml process."""
    readings: dict[str, Reading] = {}
    pending = list(paths)
    while pending:
        batch = pending[:BATCH]
        output, failure = _run([*command, *batch], TIMEOUT + TIMEOUT_PER_FILE * len(batch))
        current: Reading | None = None
        last = -1
        for line in output.splitlines():
            kind, rest = line.split(" ", 1)
            if kind == "file":
                current = Reading()
                readings[rest] = current
                last += 1
            elif current is None:
                continue
            elif kind == "error":
                current.errors.append(rest)
            else:
                current.items[kind].append(rest)
        if failure is None:
            pending = pending[len(batch):]
            continue
        # The file OCaml was reading when it failed: the last one it named, or the first.
        last = max(last, 0)
        readings[batch[last]] = Reading(errors=[failure])
        pending = pending[last + 1:]
    return readings


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def read_with_parser(text: str, path: str) -> tuple[ParseResult, Reading]:
    """The parse of `text`, and what it holds as a Reading with the parser's warnings."""
    handler = _Collect()
    logger = logging.getLogger("hol_language_server_core.parser")
    logger.addHandler(handler)
    try:
        result = parse_text(text, path, CustomCommands())
    finally:
        logger.removeHandler(handler)
    doc = TextDoc(path, text)
    modules = [result.global_module, *result.modules]
    found: dict[str, list[tuple[int, str]]] = {
        "definition": [(d.offset, d.full_name) for d in result.definitions],
        "module": [(m.start, m.full_name) for m in result.modules],
        "open": [(o.start, o.name) for m in modules for o in m.open_decls],
        "include": [(i.start, i.name) for m in modules for i in m.include_decls],
        "load": [(doc.offset_at(d.range.start), d.name) for d in result.dependencies],
    }
    items = {kind: [name for _, name in sorted(found[kind], key=lambda item: item[0])] for kind in KINDS}
    return result, Reading(items, handler.messages)
