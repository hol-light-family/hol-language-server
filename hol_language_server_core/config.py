"""Settings: the non-REPL options of vscode-hol-light, as server flags."""

import argparse
import json
import os
import re
from dataclasses import dataclass, field

from hol_language_server_core import util
from hol_language_server_core.parser import CustomCommands

DEBUG = bool(os.environ.get("HOL_LS_DEBUG"))

DEFAULT_ROOT_PATHS = [".", "{hol}", "{workspace}"]


@dataclass
class Settings:
    # A HOL Light directory (with hol.ml)
    hol_path: str = ""
    # Where `needs` paths are searched: may contain `.`, `{hol}`, `{workspace}`
    root_paths: list[str] = field(default_factory=lambda: list(DEFAULT_ROOT_PATHS))
    # Searched after root_paths, as HOL Light reads `load_path` entries:
    # `$HOLLIGHT_LOAD_PATH` unless `--load-path` is given
    load_path: list[str] = field(default_factory=list[str])
    # The workspace root which replaces `{workspace}` in root_paths
    workspace: str = ""
    # Automatically index open documents.
    auto_index: bool = True
    # Index all HOL Light files of the workspace. Needed for definitions
    # which a file sees only because the file which loads it loaded them first.
    index_workspace: bool = False
    # The project's own import, theorem and definition commands.
    custom_commands: CustomCommands = field(default_factory=CustomCommands)
    # A JSON file of loads the sources do not write (see read_extra_dependencies).
    extra_dependencies: str = ""


# The editor settings and the type each must have.
_OPTION_TYPES = {"path": str, "rootPaths": list, "autoIndex": bool, "indexWorkspace": bool,
                 "customImports": list, "customProveCommands": list, "customTheorems": list, "customDefinitions": list,
                 "extraDependencies": str}

# A command name is an OCaml identifier, since the parser matches it as one.
_COMMAND_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_']*")


def _command_names(names: list[object], what: str) -> list[str]:
    """The names, checked to be identifiers. Raises ValueError otherwise."""
    for name in names:
        if not isinstance(name, str) or not _COMMAND_NAME.fullmatch(name):
            raise ValueError(f"{what}: {name!r} is not an OCaml identifier")
    return [str(name) for name in names]


def split_load_path(value: str) -> list[str]:
    """The directories of `$HOLLIGHT_LOAD_PATH`, split as `hol_loader.ml` does:
    no split at a separator that is escaped or quoted, and the backslashes
    and quotes stay in the directory. Empty ones are dropped."""
    paths: list[str] = []
    start = 0
    escaped = False
    quote: str | None = None
    for i, char in enumerate(value):
        if escaped:
            escaped = False
        elif quote is not None:
            if char == quote:
                quote = None
        elif char == os.pathsep:
            paths.append(value[start:i])
            start = i + 1
        elif char == "\\":
            escaped = True
        elif char in "'\"":
            quote = char
    paths.append(value[start:])
    return [path for path in paths if path]


def default_settings() -> Settings:
    return Settings()


def parse_settings(argv: list[str] | None, description: str | None) -> tuple[Settings, bool]:
    """Settings from the server flags, and whether `--workspace` was given."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--hol-path", default=None)
    parser.add_argument("--root", action="append", default=None)
    parser.add_argument("--load-path", action="append", default=None,
                        help="a directory searched after the roots (repeatable); default: $HOLLIGHT_LOAD_PATH")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--no-index-workspace", action="store_true")
    parser.add_argument("--custom-import", action="append", default=[],
                        help="a command that loads a file like `needs` (repeatable)")
    parser.add_argument("--custom-prove-command", action="append", default=[],
                        help="a command whose first argument is the statement of the theorem it returns, "
                             "like `prove` (repeatable)")
    # The old name of --custom-prove-command.
    parser.add_argument("--custom-theorem", action="append", default=[], help=argparse.SUPPRESS)
    parser.add_argument("--custom-definition", action="append", default=[],
                        help="a command that defines a constant like `new_definition` (repeatable)")
    parser.add_argument("--extra-dependencies", default="",
                        help="a JSON file of files each file loads without saying so")
    args = parser.parse_args(argv)
    settings = default_settings()
    settings.hol_path = args.hol_path or os.environ.get("HOL_LIGHT_DIR", "")
    settings.workspace = args.workspace or os.getcwd()
    if args.root:
        settings.root_paths = args.root
    if args.load_path is not None:
        settings.load_path = args.load_path
    else:
        settings.load_path = split_load_path(os.environ.get("HOLLIGHT_LOAD_PATH", ""))
    settings.index_workspace = not args.no_index_workspace
    settings.extra_dependencies = args.extra_dependencies
    settings.custom_commands = CustomCommands(
        imports=_command_names(args.custom_import, "--custom-import"),
        prove_commands=[*_command_names(args.custom_prove_command, "--custom-prove-command"),
                        *_command_names(args.custom_theorem, "--custom-theorem")],
        definitions=_command_names(args.custom_definition, "--custom-definition"),
    )
    return settings, args.workspace is not None


def _prove_commands(options: dict[str, object], base: list[str]) -> list[str]:
    """customProveCommands and its old name customTheorems, together; the base
    when neither is set."""
    if "customProveCommands" not in options and "customTheorems" not in options:
        return base
    names: list[str] = []
    for key in ("customProveCommands", "customTheorems"):
        names += _command_names(options.get(key, []), f"hol-light setting {key}")  # type: ignore[arg-type]
    return names


def settings_from_options(options: object, base: Settings) -> Settings:
    """The `hol-light` section of the editor settings over the base settings.
    Raises ValueError on an unknown setting or a value of the wrong type."""
    if not isinstance(options, dict):
        raise ValueError(f"hol-light settings must be an object, not {options!r}")
    unknown = sorted(str(key) for key in options if key not in _OPTION_TYPES)
    if unknown:
        raise ValueError(f"Unknown hol-light settings: {', '.join(unknown)}")
    for key, value in options.items():
        if not isinstance(value, _OPTION_TYPES[key]):
            raise ValueError(
                f"hol-light setting {key} must be a {_OPTION_TYPES[key].__name__}, not {value!r}"
            )
    root_paths = options.get("rootPaths", base.root_paths)
    if not all(isinstance(path, str) for path in root_paths):
        raise ValueError(f"hol-light setting rootPaths must hold strings, not {root_paths!r}")
    return Settings(
        hol_path=options.get("path", base.hol_path),
        root_paths=list(root_paths),
        load_path=base.load_path,
        workspace=base.workspace,
        auto_index=options.get("autoIndex", base.auto_index),
        index_workspace=options.get("indexWorkspace", base.index_workspace),
        extra_dependencies=options.get("extraDependencies", base.extra_dependencies),
        custom_commands=CustomCommands(
            imports=_command_names(options.get("customImports", base.custom_commands.imports),
                                   "hol-light setting customImports"),
            prove_commands=_prove_commands(options, base.custom_commands.prove_commands),
            definitions=_command_names(options.get("customDefinitions", base.custom_commands.definitions),
                                       "hol-light setting customDefinitions"),
        ),
    )


def _dependency_path(path: object, where: str, base: str, hol_path: str) -> str:
    if not isinstance(path, str) or not path:
        raise ValueError(f"{where}: {path!r} is not a file name")
    expanded = util.hol_expand_directory(path, hol_path)
    return os.path.normpath(os.path.join(base, expanded))


def read_extra_dependencies(settings: Settings) -> dict[str, list[str]]:
    """The loads of the extra dependencies file, by loading file: absolute,
    normalized paths.

    The file is a JSON object from a file to the files it loads before its
    first statement, in order, as if it began with `needs` of each:
    `{"b.ml": ["a.ml"]}`. It is for projects whose files depend on files
    they do not load, because a build script loads them first. Names are
    relative to the workspace; an initial `$/` is the HOL Light directory.
    Empty when no file is set. Raises ValueError on a file that cannot be
    read or is not such an object."""
    if not settings.extra_dependencies:
        return {}
    # Absolute, so the names match the absolute paths files are indexed under.
    workspace = os.path.abspath(settings.workspace)
    source = os.path.join(workspace, settings.extra_dependencies)
    try:
        with open(source, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as err:
        raise ValueError(f"Extra dependencies {source}: {err}") from err
    if not isinstance(data, dict):
        raise ValueError(f"Extra dependencies {source}: not a JSON object")
    result: dict[str, list[str]] = {}
    for loader, loads in data.items():
        where = f"Extra dependencies {source}, {loader!r}"
        if not isinstance(loads, list):
            raise ValueError(f"{where}: not a list of file names")
        key = _dependency_path(loader, f"Extra dependencies {source}", workspace, settings.hol_path)
        result.setdefault(key, []).extend(
            _dependency_path(path, where, workspace, settings.hol_path) for path in loads)
    return result


def expand_root_paths(settings: Settings) -> list[str]:
    """Replace the `{hol}` and `{workspace}` parts of the root paths, then add
    the load path, with its `$` expanded. Raises ValueError on another
    placeholder, an unset value, or an empty root path."""
    values = {"hol": settings.hol_path, "workspace": settings.workspace}

    def expand(path: str) -> str:
        def replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in values:
                raise ValueError(f"Root path {path!r}: unknown placeholder {{{key}}}")
            if not values[key]:
                raise ValueError(f"Root path {path!r}: {{{key}}} is not set")
            return values[key]

        expanded = re.sub(r"\{(.*?)\}", replace, path)
        if not expanded:
            raise ValueError("Empty root path")
        return expanded

    return [*(expand(path) for path in settings.root_paths),
            *(util.hol_expand_directory(path, settings.hol_path) for path in settings.load_path)]
