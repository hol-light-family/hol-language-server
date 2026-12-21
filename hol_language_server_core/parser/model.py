"""What the parser finds: definitions, modules, dependencies, and the
commands a project adds."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from hol_language_server_core.text import Location, Position, Range, location


@dataclass(frozen=True)
class LoadPath:
    """What the `load_path` statements read so far add to the search."""
    # Searched before the root paths, and after them.
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()


class Dependency:
    def __init__(self, name: str, hol_light_relative: bool, name_range: Range,
                 load_path: LoadPath = LoadPath()) -> None:
        self.name = name
        # Resolve relative to the HOL Light base directory, not the
        # workspace roots, when the loader is `loads`.
        self.hol_light_relative = hol_light_relative
        # The quoted file name in the source.
        self.range = name_range
        # The file's `load_path` at this load.
        self.load_path = load_path


class DefinitionType(IntEnum):
    theorem = 0
    definition = 1
    term = 2
    other = 3
    # A HOL constant, introduced by a definition's term.
    constant = 4
    # A HOL type, made by a command such as `new_type_definition` or
    # `define_type`, or a type abbreviation (`new_type_abbrev`).
    hol_type = 5


DEFINITION_TYPE_NAMES = {
    DefinitionType.theorem: "theorem",
    DefinitionType.definition: "definition",
    DefinitionType.term: "term",
    DefinitionType.other: "value",
    DefinitionType.constant: "constant",
    DefinitionType.hol_type: "type",
}


class Definition:
    def __init__(self, name: str, def_type: DefinitionType, content: str, module: Module | None,
                 offset: int, file_path: str, position: Position) -> None:
        self.name = name
        self.def_type = def_type
        self.content = content
        self.module = module
        # Offset of the name token in the file text.
        self.offset = offset
        self.position = position
        # The whole item which defines this name (`let ... ;;`), shared by
        # the bindings of `let ... and ...`.
        self.source_start: int | None = None
        self.source_end: int | None = None
        # The same item as lines and characters; the end is exclusive.
        self.source_range: Range | None = None
        # Constants only: the OCaml name of the definition introducing it.
        self.defined_by: str | None = None
        # Types only: how many arguments the type takes, when the source says
        # (new_type, the kernel's types; 0 for an abbreviation, which never
        # takes any). None when it does not (new_type_definition).
        self.type_arity: int | None = None
        # Types of define_type only: the names in the constructors' argument
        # types, other than the types it makes. Those that are not types are
        # its type variables, so their number is its arity.
        self.type_parameters: list[str] | None = None
        self._file_path = file_path

    def get_file_path(self) -> str:
        return self._file_path

    def get_location(self) -> Location:
        return location(self._file_path, self.position)

    @property
    def full_name(self) -> str:
        if self.module is not None:
            return self.module.full_name + "." + self.name
        return self.name

    def to_string(self) -> str:
        if self.def_type == DefinitionType.theorem:
            return f"Theorem `{self.name}`\n```\n`|- {self.content}`\n```"
        if self.def_type == DefinitionType.definition:
            return f"Definition `{self.name}`\n```\n`|- {self.content}`\n```"
        if self.def_type == DefinitionType.term:
            return "```\n`" + self.content + "`\n```"
        if self.def_type == DefinitionType.constant:
            return f"Constant `{self.name}`, defined by `{self.defined_by}`\n```\n`|- {self.content}`\n```"
        if self.def_type == DefinitionType.hol_type:
            # content: the command that makes the type, as written.
            return f"Type `{self.name}`\n```\n{self.content}\n```"
        text = f"*{self.name}*"
        if self.content:
            # content represents type
            text += f" : {self.content}"
        return text


@dataclass
class OpenDecl:
    name: str
    # Offsets of the `open`/`include` statement and of the end of the name.
    start: int
    end: int


class Module:
    def __init__(self, name: str, parent: Module | None, start: int, file_path: str,
                 position: Position) -> None:
        self.parent = parent
        self.name = name
        self.full_name = (
            parent.full_name + "." + name if parent is not None else name
        )
        # Offset of the module name token in the file text.
        self.start = start
        self.end: int | None = None
        self.position = position
        self.end_position: Position | None = None
        self._file_path = file_path
        self.modules: list[Module] = []
        self.open_decls: list[OpenDecl] = []
        self.include_decls: list[OpenDecl] = []

    def get_file_path(self) -> str:
        return self._file_path

    def get_location(self) -> Location:
        return location(self._file_path, self.position)

    def to_string(self) -> str:
        return f"Module `{self.full_name}`"


@dataclass
class ParseResult:
    definitions: list[Definition]
    # Modules sorted by their start position.
    modules: list[Module]
    dependencies: list[Dependency]
    # Tracks all open and include statements. Holds no definitions or modules.
    global_module: Module
    # HOL constants the definitions introduce, found in their terms.
    constants: list[Definition] = field(default_factory=list[Definition])
    # HOL types the file makes (new_type, define_type, ...).
    types: list[Definition] = field(default_factory=list[Definition])
    # The `load_path` after each statement updating it, with the statement's end offset.
    load_path_updates: list[tuple[int, LoadPath]] = field(default_factory=list[tuple[int, LoadPath]])


@dataclass(init=False)
class CustomCommands:
    """A project's own command names, read like the built-in ones they stand for."""

    # Import commands (like `needs`)
    imports: list[str]
    # Prove commands (like `prove`): `let X = CMD (t, ...)` is a theorem whose
    # statement is the first argument t. Not any function returning a
    # theorem: the first argument must be its statement.
    prove_commands: list[str]
    # Constant definition commands (like `new_definition`)
    definitions: list[str]

    def __init__(self, imports: list[str] | None = None, prove_commands: list[str] | None = None,
                 definitions: list[str] | None = None, *, theorems: list[str] | None = None) -> None:
        self.imports = list(imports or [])
        # `theorems` is the old name of `prove_commands`; both are taken.
        self.prove_commands = [*(prove_commands or []), *(theorems or [])]
        self.definitions = list(definitions or [])

    @property
    def theorems(self) -> list[str]:
        """The old name of `prove_commands`."""
        return self.prove_commands
