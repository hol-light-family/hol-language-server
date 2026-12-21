"""In-memory index of parsed HOL Light sources and their dependencies."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from hol_language_server_core import util
from hol_language_server_core.config import DEBUG
from hol_language_server_core.parser import (CustomCommands, Definition, LoadPath, Module, OpenDecl, ParseResult,
                                             declared_infixes, parse_text)
from hol_language_server_core.parser import Dependency as ParsedDependency
from hol_language_server_core.text import Location, Position, Range, TextDoc, astral_lines, location

logger = logging.getLogger(__name__)

HOL_LIGHT_BASE_SKIP = re.compile(r"^(?:bignum_num|database|make|pa_j|update_database)")


def _extra_key(path: str) -> str:
    """A file as the extra dependencies are looked up: the same file through
    a link, or with other letter case where case does not count, is one key."""
    return os.path.normcase(os.path.realpath(path))


class Dependency:
    def __init__(self, dep: ParsedDependency, path: str | None = None, extra: bool = False) -> None:
        self._dep = dep
        self.path = path
        # From the extra dependencies, not from the source.
        self.extra = extra

    @property
    def parsed(self) -> ParsedDependency:
        return self._dep

    @property
    def is_resolved(self) -> bool:
        return self.path is not None

    @property
    def name(self) -> str:
        return self._dep.name

    @property
    def range(self) -> Range:
        return self._dep.range

    def get_location(self) -> Location | None:
        if self.path is None:
            return None
        return location(self.path, Position(0, 0))


def _search_dirs(load_path: LoadPath, hol_path: str, base_path: str, root_paths: list[str]) -> list[str]:
    """The directories a load searches, in order. A relative `load_path` entry
    is relative to the working directory of HOL Light, which the server does
    not know: it is tried under each root."""
    roots = [base_path if root == "." else root for root in root_paths]

    def entries(paths: tuple[str, ...]) -> list[str]:
        return [os.path.join(root, util.hol_expand_directory(path, hol_path))
                for path in paths for root in roots]

    return [*entries(load_path.before), *roots, *entries(load_path.after)]


def _resolve_dependency_path(dep: ParsedDependency, hol_path: str, base_path: str,
                             root_paths: list[str]) -> str | None:
    if os.path.isabs(dep.name):
        return dep.name if util.file_exists(dep.name, False) else None
    if dep.hol_light_relative:
        # hol_path is only used for `loads` dependencies.
        candidate = os.path.join(hol_path, dep.name)
        return candidate if util.file_exists(candidate, False) else None
    for directory in _search_dirs(dep.load_path, hol_path, base_path, root_paths):
        candidate = os.path.join(directory, dep.name)
        if util.file_exists(candidate, False):
            return candidate
    return None


def _resolve_dependencies(parser_deps: list[ParsedDependency], hol_path: str, base_path: str,
                          root_paths: list[str]) -> list[Dependency]:
    return [
        Dependency(
            parser_dep,
            _resolve_dependency_path(parser_dep, hol_path, base_path, root_paths),
        )
        for parser_dep in parser_deps
    ]


class FileIndex:
    """Everything indexed for one file: its dependencies, definitions, HOL
    constants, modules, and the module tracking its open/include statements."""

    def __init__(self, mtime: float | None, dependencies: list[Dependency], result: ParseResult,
                 astral: dict[int, str]) -> None:
        self.mtime = mtime
        # The text's lines outside the Basic Multilingual Plane, for UTF-16
        # columns without reading the file again.
        self.astral_lines = astral
        # Resolved and unresolved dependencies. May be cyclic (`needs`
        # allows cyclic dependencies, but the result could be unpredictable).
        self.dependencies = dependencies
        self.definitions = result.definitions
        self.constants = result.constants
        self.types = result.types
        self.modules = result.modules
        self.global_module = result.global_module
        self.load_path_updates = result.load_path_updates


def _text_key(text: str) -> tuple[int, int]:
    """Length and hash of the text, standing in for it. Python caches a
    string's hash on the string, so a request on unchanged text hashes nothing,
    and changed text is always a new string with its own hash."""
    return len(text), hash(text)


@dataclass
class _ParsedDocument:
    """The last parse of a document, with the text it was parsed from, as
    `_text_key`, and the settings."""
    text_key: tuple[int, int]
    custom: CustomCommands
    infixes: frozenset[str]
    result: ParseResult


class Database:
    def __init__(self) -> None:
        # Loads the sources do not write, by loading file (normalized paths):
        # read as loads before the file's first statement.
        self.extra_dependencies: dict[str, list[str]] = {}
        # Base HOL Light files: every other file is assumed to depend on them.
        self._base_hol_light_files: set[str] = set()
        # Information about all indexed files.
        self._file_index: dict[str, FileIndex] = {}
        # Definitions sharing a name (key) live in different files.
        self._definition_index: dict[str, list[Definition]] = {}
        # HOL constants, looked up from inside terms only.
        self._constant_index: dict[str, list[Definition]] = {}
        # HOL types, looked up from the types inside terms only.
        self._type_index: dict[str, list[Definition]] = {}
        # Infix names the base HOL Light files declare (`parse_as_infix`).
        self._infixes: frozenset[str] = frozenset()
        # Modules sharing a name may live in different files or nest.
        self._module_index: dict[str, list[Module]] = {}
        # Results of all_dependencies and loaders_of; cleared on any change.
        self._dependency_cache: dict[str, set[str]] = {}
        self._open_modules_cache: dict[str, set[Module]] = {}
        self._loaders: dict[str, list[tuple[str, int]]] | None = None
        self._base_hol_light_indexed = False
        # The last parse of each indexed document, reused while its text is
        # unchanged. Keys the text by `_text_key`, not the text, to keep no copy.
        self._parsed_documents: dict[str, _ParsedDocument] = {}

    def is_base_hol_light_file(self, file_path: str) -> bool:
        return file_path in self._base_hol_light_files

    def get_file_index(self, file_path: str) -> FileIndex | None:
        return self._file_index.get(file_path)

    def filter_by_name(self, predicate: Callable[[str], bool],
                       deps: set[str] | None = None) -> tuple[list[Definition], list[Module]]:
        """Definitions and modules whose names satisfy the predicate,
        in deps when given."""
        defs: list[Definition] = []
        mods: list[Module] = []
        for name, items in self._definition_index.items():
            if predicate(name):
                defs.extend(d for d in items if deps is None or d.get_file_path() in deps)
        for name, items in self._module_index.items():
            if predicate(name):
                mods.extend(m for m in items if deps is None or m.get_file_path() in deps)
        return defs, mods

    @staticmethod
    def _filter_by_name(index: dict[str, list[Definition]], predicate: Callable[[str], bool],
                        deps: set[str]) -> list[Definition]:
        found: list[Definition] = []
        for name, items in index.items():
            if predicate(name):
                found.extend(d for d in items if d.get_file_path() in deps)
        return found

    def filter_constants_by_name(self, predicate: Callable[[str], bool],
                                 deps: set[str]) -> list[Definition]:
        """HOL constants whose names satisfy the predicate, in deps."""
        return self._filter_by_name(self._constant_index, predicate, deps)

    def filter_types_by_name(self, predicate: Callable[[str], bool],
                             deps: set[str]) -> list[Definition]:
        """HOL types whose names satisfy the predicate, in deps."""
        return self._filter_by_name(self._type_index, predicate, deps)

    def search_dirs(self, file_path: str, offset: int, hol_path: str, root_paths: list[str]) -> list[str]:
        """The directories a load at the offset of the file searches."""
        file = self._file_index.get(file_path)
        load_path = LoadPath()
        for end, updated in file.load_path_updates if file is not None else []:
            if end <= offset:
                load_path = updated
        return _search_dirs(load_path, hol_path, os.path.dirname(file_path), root_paths)

    def find_dependency(self, file_path: str, name: str) -> Dependency | None:
        file = self._file_index.get(file_path)
        if file is None:
            return None
        for dep in file.dependencies:
            if dep.name == name:
                return dep
        return None

    def set_extra_dependencies(self, extra: dict[str, list[str]]) -> None:
        """Set the extra loads. Files already indexed get them at their next
        indexing, so set them before indexing."""
        self.extra_dependencies = {_extra_key(loader): loads for loader, loads in extra.items()}
        self._invalidate_caches()

    def _extra_paths(self, file_path: str) -> list[str]:
        """The file's extra loads whose files exist. One that does not exist
        is left out: it has no place in the source to warn at."""
        extra = self.extra_dependencies.get(_extra_key(file_path)) if self.extra_dependencies else None
        return [path for path in extra or [] if util.file_exists(path, False)]

    def _with_extra(self, file_path: str, deps: list[Dependency]) -> list[Dependency]:
        """The file's extra loads, then its own loads (without extra ones)."""
        start = Position(0, 0)
        return [
            *(Dependency(ParsedDependency(path, False, Range(start, start)), path, extra=True)
              for path in self._extra_paths(file_path)),
            *(dep for dep in deps if not dep.extra),
        ]

    def _add_to_index(self, file_path: str, result: ParseResult, deps: list[Dependency],
                      mtime: float | None, astral: dict[int, str]) -> None:
        self._remove_from_index(file_path)
        self._invalidate_caches()
        self._file_index[file_path] = FileIndex(mtime, deps, result, astral)

        def add[T: (Definition, Module)](index: dict[str, list[T]], items: list[T]) -> None:
            for item in items:
                index.setdefault(item.name, []).append(item)

        add(self._definition_index, result.definitions)
        add(self._constant_index, result.constants)
        add(self._type_index, result.types)
        add(self._module_index, result.modules)

    def _remove_from_index(self, file_path: str) -> None:
        file = self._file_index.get(file_path)
        if file is None:
            return
        self._invalidate_caches()

        def remove[T: (Definition, Module)](index: dict[str, list[T]], items: list[T]) -> None:
            for item in items:
                entries = index[item.name]
                entries.remove(item)
                if not entries:
                    del index[item.name]

        remove(self._definition_index, file.definitions)
        remove(self._constant_index, file.constants)
        remove(self._type_index, file.types)
        remove(self._module_index, file.modules)
        del self._file_index[file_path]

    def index_file(self, file_path: str, hol_path: str, root_paths: list[str] | None,
                   custom: CustomCommands) -> tuple[bool, list[Dependency]]:
        """Index the file when new or modified. Returns whether it was
        indexed and its dependencies (existing ones when untouched)."""
        file = self._file_index.get(file_path)
        mtime = os.stat(file_path).st_mtime
        known = file.mtime if file is not None and file.mtime is not None else -1
        if mtime > known:
            text = util.read_text(file_path)
            result = parse_text(text, file_path, custom, self._infixes)
            # The index no longer holds a document's stored parse: drop it.
            self._parsed_documents.pop(file_path, None)
            if root_paths is None:
                deps = []
            else:
                deps = self._with_extra(file_path, _resolve_dependencies(
                    result.dependencies,
                    hol_path,
                    os.path.dirname(file_path),
                    root_paths,
                ))
            self._add_to_index(file_path, result, deps, mtime, astral_lines(text))
            return True, deps
        if file is None:
            return False, []
        if root_paths is not None:
            self._refresh_dependencies(file_path, file, hol_path, root_paths)
        return False, file.dependencies

    def _refresh_dependencies(self, file_path: str, file: FileIndex, hol_path: str, root_paths: list[str]) -> None:
        """Resolve again the loads of an unchanged file whose targets are not
        there: one may have been deleted, or a missing one created."""
        for dep in file.dependencies:
            if dep.extra or (dep.path is not None and util.file_exists(dep.path, False)):
                continue
            path = _resolve_dependency_path(dep.parsed, hol_path, os.path.dirname(file_path), root_paths)
            if path != dep.path:
                dep.path = path
                self._invalidate_caches()
        # Extra loads are taken again: one whose file is gone is left out, not
        # missing, and one whose file was created comes in.
        deps = self._with_extra(file_path, file.dependencies)
        if [dep.path for dep in deps if dep.extra] != [dep.path for dep in file.dependencies if dep.extra]:
            file.dependencies = deps
            self._invalidate_caches()

    def _add_closure(self, file_path: str, visited: set[str]) -> None:
        if file_path in visited and file_path not in self._base_hol_light_files:
            return
        visited.add(file_path)
        queue = [file_path]
        while queue:
            name = queue.pop()
            file = self._file_index.get(name)
            for dep in file.dependencies if file is not None else []:
                if dep.path is not None and dep.path not in visited:
                    visited.add(dep.path)
                    queue.append(dep.path)

    def _loaders_of(self, file_path: str) -> list[tuple[str, int]]:
        """Files loading the file: [loading file, position in its list]."""
        if self._loaders is None:
            self._loaders = {}
            for loader, file in self._file_index.items():
                for i, dep in enumerate(file.dependencies):
                    if dep.path is not None:
                        self._loaders.setdefault(dep.path, []).append((loader, i))
        return self._loaders.get(file_path, [])

    def load_context(self, file_path: str) -> list[str]:
        """Files loaded before the file by the files loading it.

        For example, s2n-bignum's arm/proofs/base.ml loads
        arm/proofs/decode.ml and then arm/proofs/arm.ml, which uses
        definitions from decode.ml without loading it. The loading files
        themselves are included.
        """
        result: list[str] = []
        seen = {file_path}
        queue = [file_path]
        while queue:
            file = queue.pop()
            for loader, index in self._loaders_of(file):
                if loader in seen:
                    continue
                seen.add(loader)
                result.append(loader)
                deps = self._file_index.get(loader)
                siblings = deps.dependencies if deps is not None else []
                result.extend(
                    util.filter_map(siblings[:index], lambda dep: dep.path)
                )
                queue.append(loader)
        return result

    def all_dependencies(self, file_path: str) -> set[str]:
        """The file's dependencies, plus files loaded before it by its loaders."""
        if file_path in self._dependency_cache:
            return self._dependency_cache[file_path]
        visited = set(self._base_hol_light_files)
        self._add_closure(file_path, visited)
        for file in self.load_context(file_path):
            self._add_closure(file, visited)
        self._dependency_cache[file_path] = visited
        return visited

    def _invalidate_caches(self) -> None:
        self._dependency_cache.clear()
        self._open_modules_cache.clear()
        self._loaders = None

    def resolve_module_name(self, module_name: str, open_modules: set[Module],
                            deps: set[str]) -> set[Module]:
        """Modules for the name. Shadowing modules are all returned."""
        if not module_name:
            return set(open_modules)
        if module_name.endswith("."):
            module_name = module_name[:-1]
        names = module_name.split(".")
        modules: list[Module] = []
        for mod in self._module_index.get(names[0], []):
            if mod.parent is not None:
                if mod.parent in open_modules:
                    modules.append(mod)
            elif mod.get_file_path() in deps:
                modules.append(mod)
        for name in names[1:]:
            if not modules:
                break
            modules = [
                submod
                for mod in modules
                for submod in mod.modules
                if submod.name == name
            ]
        return set(modules)

    def _load_order(self, file_path: str, deps: set[str]) -> list[str]:
        """The deps in the order they load: the core HOL Light files, by name
        since they keep no loads, then each file after the files it loads,
        from the outermost files loading this one."""
        order: list[str] = []
        seen: set[str] = set()

        def loads(file: str) -> Iterator[Dependency]:
            index = self._file_index.get(file)
            return iter(index.dependencies if index is not None else [])

        def visit(root: str) -> None:
            if root in seen or root not in deps:
                return
            seen.add(root)
            # Not recursive: chains of loads can be long.
            stack = [(root, loads(root))]
            while stack:
                file, rest = stack[-1]
                for dep in rest:
                    if dep.path is not None and dep.path in deps and dep.path not in seen:
                        seen.add(dep.path)
                        stack.append((dep.path, loads(dep.path)))
                        break
                else:
                    order.append(file)
                    stack.pop()

        outermost = sorted(file for file in self.load_context(file_path) if not self._loaders_of(file))
        for root in [*sorted(self._base_hol_light_files), *outermost, file_path, *sorted(deps)]:
            visit(root)
        return order

    def _dependency_open_modules(self, file_path: str, deps: set[str]) -> set[Module]:
        """Top-level opened/included modules of the file's dependencies, in
        load order, since an open may name a module an earlier one reveals.

        In the OCaml toplevel they stay open for files loaded later: e.g.,
        HOL Light's fusion.ml defines the kernel in `module Hol` and then
        calls `include Hol`.
        """
        result = self._open_modules_cache.get(file_path)
        if result is None:
            result = set()
            for dep in self._load_order(file_path, deps):
                file = None if dep == file_path else self._file_index.get(dep)
                decls: list[OpenDecl] = []
                if file is not None:
                    decls = file.global_module.open_decls + file.global_module.include_decls
                for decl in decls:
                    result.update(self.resolve_module_name(decl.name, result, deps))
            self._open_modules_cache[file_path] = result
        return result

    def all_open_modules(self, file_path: str, offset: int, deps: set[str]) -> set[Module]:
        """All modules open at the offset in the file."""
        result = set(self._dependency_open_modules(file_path, deps))
        file = self._file_index.get(file_path)
        if file is None:
            return result
        # Globally open (and included) modules from the current file.
        for decl in file.global_module.open_decls + file.global_module.include_decls:
            if decl.start < offset:
                result.update(self.resolve_module_name(decl.name, result, deps))
        # Modules defined in the file, sorted by start: previously open
        # modules may affect the visibility of submodules.
        for module in file.modules:
            if module.start <= offset and (module.end is None or module.end > offset):
                result.add(module)
                for decl in module.open_decls:
                    if decl.end < offset:
                        result.update(self.resolve_module_name(decl.name, result, deps))
        return result

    def find_definitions(self, name: str, deps: set[str], allow_global: bool,
                         modules: set[Module]) -> list[Definition]:
        """Definitions of the name in the file's dependencies, visible from
        the global module or one of the given modules."""
        return [
            definition
            for definition in self._definition_index.get(name, [])
            if definition.get_file_path() in deps
            and (definition.module in modules if definition.module is not None else allow_global)
        ]

    def _find(self, index: dict[str, list[Definition]], name: str, file_path: str) -> list[Definition]:
        deps = self.all_dependencies(file_path)
        return [d for d in index.get(name, []) if d.get_file_path() in deps]

    def find_constants(self, name: str, file_path: str) -> list[Definition]:
        """HOL constants of the name that the file or its dependencies define."""
        return self._find(self._constant_index, name, file_path)

    def find_types(self, name: str, file_path: str) -> list[Definition]:
        """HOL types of the name that the file or its dependencies make."""
        return self._find(self._type_index, name, file_path)

    def type_arity(self, hol_type: Definition) -> int | None:
        """How many arguments the type takes, or None when the source does not
        say. For define_type, the number of its type variables: the names in
        its constructors' argument types that no type has, where it is made."""
        if hol_type.type_parameters is None:
            return hol_type.type_arity
        return sum(1 for name in hol_type.type_parameters
                   if not self.find_types(name, hol_type.get_file_path()))

    def has_type_constructor(self, types: Iterable[Definition]) -> bool:
        """Whether one of the types takes arguments, or might (its arity is
        unknown), so that its name after an operand in a type applies it to
        the operand (`num list`). As HOL Light's parser, which takes a name
        there as a constructor only if its arity is above 0."""
        return any(self.type_arity(t) != 0 for t in types)

    def is_type_constructor(self, name: str, file_path: str) -> bool:
        """Whether a type of the name the file sees is a type constructor (has_type_constructor)."""
        return self.has_type_constructor(self.find_types(name, file_path))

    def find_all_by_name(self, name: str,
                         deps: set[str] | None = None) -> tuple[list[Definition], list[Module]]:
        """Definitions and modules of the unqualified name, in deps when given."""
        def in_deps(item: Definition | Module) -> bool:
            return deps is None or item.get_file_path() in deps

        return (
            [d for d in self._definition_index.get(name, []) if in_deps(d)],
            [m for m in self._module_index.get(name, []) if in_deps(m)],
        )

    def find_definitions_and_modules(self, word: str, file_path: str,
                                     offset: int) -> tuple[list[Definition], set[Module]]:
        """Definitions and modules the word names at the offset in the file:
        only those the file or its dependencies define, in the global module
        or an open one."""
        deps = self.all_dependencies(file_path)
        open_modules = self.all_open_modules(file_path, offset, deps)
        names = word.split(".")
        name = names[-1] if len(names) > 1 else word
        if len(names) > 1:
            name_modules = self.resolve_module_name(
                ".".join(names[:-1]), open_modules, deps
            )
        else:
            name_modules = open_modules
        return (
            self.find_definitions(name, deps, len(names) == 1, name_modules),
            self.resolve_module_name(word, open_modules, deps),
        )

    def index_base_hol_light_files(self, hol_path: str, custom: CustomCommands) -> None:
        """Index the core HOL Light files once. The HOL Light path is fixed
        for the process, so a later call reuses the first. Raises ValueError
        when hol_path is not a HOL Light directory."""
        if not self._base_hol_light_indexed:
            self._do_index_base_hol_light_files(hol_path, custom)
            self._base_hol_light_indexed = True

    def _do_index_base_hol_light_files(self, hol_path: str, custom: CustomCommands) -> None:
        if DEBUG:
            logger.error("Indexing Base HOL Light files: %s", hol_path)
        if not hol_path:
            raise ValueError("No HOL Light directory: pass --hol-path, set $HOL_LIGHT_DIR, "
                             "or set the hol-light path setting")
        if not util.file_exists(os.path.join(hol_path, "hol.ml"), False):
            raise ValueError(f"Not a HOL Light directory (no hol.ml): {hol_path}")
        entries = [entry for entry in util.read_dir(hol_path)
                   if entry.is_file() and entry.name.endswith(".ml") and not HOL_LIGHT_BASE_SKIP.match(entry.name)]
        # Infixes first: a file may define a constant another file declares infix.
        self._infixes = frozenset(name for entry in entries
                                  for name in declared_infixes(util.read_text(entry.path)))
        for entry in entries:
            file_path = os.path.join(hol_path, entry.name)
            # Add before indexing the file.
            self._base_hol_light_files.add(file_path)
            indexed, _ = self.index_file(file_path, hol_path, None, custom)
            if indexed and DEBUG:
                logger.error("Indexed: %s", file_path)
        if DEBUG:
            logger.error("Done indexing HOL Light base files")

    def index_document_with_dependencies(self, document: TextDoc, hol_path: str, root_paths: list[str],
                                         full_index: bool, custom: CustomCommands) -> list[Dependency]:
        """Index the document and its dependencies. Returns the unresolved
        dependencies of the document and of its indexed dependencies."""
        # Index HOL Light files first (no-op when already indexed).
        self.index_base_hol_light_files(hol_path, custom)
        doc_path = document.path
        if DEBUG:
            logger.error("Indexing: %s", doc_path)
        parsed = self._parsed_documents.get(doc_path)
        # Requests between edits index the same text: parsing it again is most
        # of a request's time in a large file.
        text_key = _text_key(document.text)
        if (parsed is not None and parsed.text_key == text_key
                and parsed.custom == custom and parsed.infixes == self._infixes):
            result = parsed.result
        else:
            result = parse_text(document.text, doc_path, custom, self._infixes)
            self._parsed_documents[doc_path] = _ParsedDocument(text_key, custom, self._infixes, result)
        doc_dep_names = {dep.name: dep for dep in result.dependencies}
        old_file = self._file_index.get(doc_path)
        old_names = [dep.name for dep in old_file.dependencies] if old_file is not None else []
        old_load_paths = [path for _, path in old_file.load_path_updates] if old_file is not None else []
        same_load_paths = old_load_paths == [path for _, path in result.load_path_updates]
        # An extra load not indexed yet (its file was just created, say) is
        # indexed like a new `needs`, below.
        extra_known = all(path in self._file_index for path in self._extra_paths(doc_path))
        if (not full_index and same_load_paths and extra_known
                and not util.difference(doc_dep_names.keys(), old_names)):
            # No full indexing, no new dependency names, and no change to the
            # load path: update the index without resolving dependencies.
            file = self._file_index.get(doc_path)
            deps = self._with_extra(doc_path, (
                [
                    Dependency(doc_dep_names[dep.name], dep.path)
                    for dep in file.dependencies
                    # Extra loads are added again, first.
                    if dep.name in doc_dep_names and not dep.extra
                ]
                if file is not None
                else []
            ))
            self._add_to_index(doc_path, result, deps, None, document.astral_lines)
            return [dep for dep in deps if not dep.is_resolved]
        if DEBUG:
            logger.error(
                "Indexing %s dependencies of %s", "all" if full_index else "new", doc_path
            )
        doc_file = self._file_index.get(doc_path)
        old_paths = util.filter_map(
            doc_file.dependencies if doc_file is not None else [], lambda dep: dep.path
        )
        doc_deps = self._with_extra(doc_path, _resolve_dependencies(
            result.dependencies,
            hol_path,
            os.path.dirname(doc_path),
            root_paths,
        ))
        unresolved = [dep for dep in doc_deps if not dep.is_resolved]
        # A cyclic dependency on this document indexes it twice; cyclic
        # dependencies should be removed instead.
        self._add_to_index(doc_path, result, doc_deps, None, document.astral_lines)
        visited = {doc_path}
        new_paths = util.filter_map(doc_deps, lambda dep: dep.path)
        queue = list(new_paths) if full_index else util.difference(new_paths, old_paths)
        while queue:
            dep_path = queue.pop()
            if dep_path in visited:
                continue
            visited.add(dep_path)
            # old_paths is computed before index_file is called.
            known_file = self._file_index.get(dep_path)
            known_deps = known_file.dependencies if known_file is not None else []
            old_paths = util.filter_map(known_deps, lambda dep: dep.path)
            indexed, deps = self.index_file(dep_path, hol_path, root_paths, custom)
            if indexed and DEBUG:
                logger.error("Indexed: %s", dep_path)
            unresolved.extend(dep for dep in deps if not dep.is_resolved)
            new_paths = util.filter_map(deps, lambda dep: dep.path)
            queue.extend(new_paths if full_index else util.difference(new_paths, old_paths))
        return unresolved
