"""Static lookup over HOL Light sources. The servers are thin layers over it."""

import logging
import os
import re
import string
from collections.abc import Callable

from hol_language_server_core import util
from hol_language_server_core.config import Settings, expand_root_paths, read_extra_dependencies
from hol_language_server_core.database import Database, Dependency
from hol_language_server_core.parser import (OCAML_KEYWORDS, DEFINITION_TYPE_NAMES, Definition, DefinitionType,
                                             Module, Token, TokenType, skip_comments)
from hol_language_server_core.service.results import (Completion, DefinitionTarget, MissingLoad, Reference,
                                                      SourceInfo, SymbolInfo, definition_symbol, module_symbol)
from hol_language_server_core.service.scope import bound_names, local_binding
from hol_language_server_core.service.terms import bound_in_term, hol_word_at, in_open_binder, term_type_names
from hol_language_server_core.service.tokens import REFERENCE_RE, enclosing_token, is_name_start
from hol_language_server_core.text import Position, Range, TextDoc, location

logger = logging.getLogger(__name__)

# `let`, `let rec`, `and`, `fun`, `module`, or `module type`, then names
# only up to the word being typed, in tuples or lists if any: the position
# declares a name. A finished keyword ends the run, so `let open M in x` uses x.
_NOT_KEYWORD = r"(?!(?:" + "|".join(sorted(OCAML_KEYWORDS)) + r")(?![\w']))"
_PATTERN_GAP = r"[\s()\[\],;]+"
_BINDER_SITE_RE = re.compile(
    r"\b(?:let(?:\s+rec)?|and|fun|module(?:\s+type)?)" + _PATTERN_GAP
    + r"(?:" + _NOT_KEYWORD + r"[A-Za-z0-9_']+" + _PATTERN_GAP + r")*[A-Za-z0-9_']*$"
)


class HolLanguageService:
    def __init__(self, settings: Settings) -> None:
        self.database = Database()
        self._settings = settings
        # Contents of documents open in an editor (they may differ from disk).
        self._overlays: dict[str, TextDoc] = {}
        # The settings the extra dependencies were read with.
        self._extra_key: tuple[str, str, str] | None = None

    @property
    def root_paths(self) -> list[str]:
        return expand_root_paths(self._settings)

    def open_document(self, file_path: str, text: str) -> TextDoc:
        doc = TextDoc(file_path, text)
        self._overlays[file_path] = doc
        return doc

    def close_document(self, file_path: str) -> None:
        self._overlays.pop(file_path, None)

    def get_document(self, file_path: str) -> TextDoc:
        if file_path in self._overlays:
            return self._overlays[file_path]
        return TextDoc(file_path, util.read_text(file_path))

    def astral_lines(self, file_path: str) -> dict[int, str]:
        """The file's lines outside the Basic Multilingual Plane, as indexed,
        so converting indexed positions reads no file."""
        file = self.database.get_file_index(file_path)
        if file is not None:
            return file.astral_lines
        return self.get_document(file_path).astral_lines

    def load_extra_dependencies(self) -> None:
        """Read the extra dependencies file of the settings, when it or the
        directories it is read against changed. Raises ValueError on a bad
        file. Indexing calls it, so a call is needed only to fail early."""
        s = self._settings
        key = (s.extra_dependencies, s.workspace, s.hol_path)
        if key != self._extra_key:
            extra = read_extra_dependencies(s)
            for loader, loads in extra.items():
                for path in loads:
                    if not util.file_exists(path, False):
                        logger.warning("Extra dependency of %s not found: %s", loader, path)
            self.database.set_extra_dependencies(extra)
            self._extra_key = key

    def index(self, file_path: str, full: bool) -> list[Dependency]:
        """Index the file and its dependencies. Returns unresolved ones."""
        self.load_extra_dependencies()
        doc = self.get_document(file_path)
        return self.database.index_document_with_dependencies(
            doc, self._settings.hol_path, self.root_paths, full, self._settings.custom_commands
        )

    def index_workspace(self) -> list[Dependency]:
        """Index every .ml and .hl file under the workspace root, except
        hidden directories and node_modules. A directory or file that cannot
        be read is logged and skipped. Returns the unresolved dependencies.
        Raises ValueError on a bad extra dependencies file, before reading any."""
        self.load_extra_dependencies()
        files: list[str] = []
        # Real paths, so a link back up the tree ends the walk.
        visited: set[str] = set()
        # Walked after the real tree, so a directory reached both ways keeps its real path.
        links: list[str] = []

        def walk(directory: str) -> None:
            real = os.path.realpath(directory)
            if real in visited:
                return
            visited.add(real)
            try:
                entries = util.read_dir(directory)
            except OSError as err:
                logger.warning("Skipping directory %s: %s", directory, err)
                return
            for entry in sorted(entries, key=lambda entry: entry.name):
                if entry.name.startswith(".") or entry.name == "node_modules":
                    continue
                path = os.path.join(directory, entry.name)
                try:
                    if entry.is_dir(follow_symlinks=True):
                        if entry.is_symlink():
                            links.append(path)
                        else:
                            walk(path)
                    elif entry.is_file(follow_symlinks=True) and re.search(
                        r"\.(?:ml|hl)$", entry.name
                    ):
                        files.append(path)
                except OSError as err:
                    # A link to itself, for one.
                    logger.warning("Skipping %s: %s", path, err)

        walk(self._settings.workspace)
        while links:
            walk(links.pop(0))
        files.sort()
        unresolved: list[Dependency] = []
        for file in files:
            try:
                unresolved.extend(self.index(file, False))
            except OSError as err:
                logger.warning("Skipping file %s: %s", file, err)
        return unresolved

    def find_symbols(self, name: str, deps: set[str] | None = None) -> list[SymbolInfo]:
        """Definitions and modules of the name in all indexed files (or the
        given files only). The name may carry module qualifiers. Exact
        full-name matches come first, suffix matches after."""
        names = name.split(".")
        last = names[-1]
        defs, mods = self.database.find_all_by_name(last, deps)

        def qualified(item: Definition | Module) -> bool:
            return (
                len(names) == 1
                or item.full_name == name
                or item.full_name.endswith("." + name)
            )

        symbols = [module_symbol(m) for m in mods if qualified(m)] + [
            definition_symbol(d) for d in defs if qualified(d)
        ]
        if len(names) > 1:
            # Stable: index order within each rank.
            symbols.sort(key=lambda s: s.full_name != name)
        return symbols

    def local_binding(self, doc: TextDoc, word: str, word_range: Range | None) -> int | None:
        """Offset of the local binding (`let ... in`, a parameter, an arm
        variable) that the word at word_range names, else None. Names that
        are top-level definitions are left to the index."""
        if word_range is None or "." in word or not is_name_start(word) or word in OCAML_KEYWORDS:
            return None
        file = self.database.get_file_index(doc.path)
        if file is None:
            return None
        offset = doc.offset_at(word_range.start)
        item = next((d for d in file.definitions
                     if d.source_start is not None and d.source_end is not None
                     and d.source_start <= offset < d.source_end), None)
        if item is None or item.source_start is None:
            return None
        found = local_binding(doc.text, item.source_start, offset, word)
        if found is None or any(d.offset == found for d in file.definitions):
            return None
        return found

    def _constructor_starts_with(self, prefix: str, path: str) -> bool:
        """Whether a type constructor the file sees starts with the prefix."""
        deps = self.database.all_dependencies(path)
        return any(self.database.type_arity(t) != 0
                   for t in self.database.filter_types_by_name(lambda name: name.startswith(prefix), deps))

    def _in_type(self, doc: TextDoc, term: Token, word_start: int, prefix: str | None = None) -> bool:
        """Whether the name starting at word_start, in the term token, is in
        one of the term's types (`x:num`, `` `:num list` ``). With a prefix,
        the name being completed: it may be a type constructor being typed
        (`num li`), if a type constructor starts with the prefix."""
        def is_constructor(name: str, offset: int) -> bool:
            if prefix is not None and offset == word_start:
                return self._constructor_starts_with(prefix, doc.path)
            return self.database.is_type_constructor(name, doc.path)
        spans = term_type_names(doc.text, term.start_pos, term.end_pos, is_constructor)
        return any(start == word_start for start, _ in spans)

    def term_constants(self, doc: TextDoc, position: Position) -> tuple[list[Definition], Range | None] | None:
        """Inside a backquoted term, the HOL constants the name at the
        position names, or in a type of the term, the HOL types; and the
        name's range. A name in a type that no type has is a type variable,
        and names nothing. None outside terms and in an `^` antiquotation,
        which names an OCaml value."""
        if position.line < 0 or position.line >= doc.line_count:
            return None
        offset = doc.offset_at(position)
        region = self._enclosing_token(doc, offset)
        if region is None or region.type != TokenType.term:
            return None
        term = region.start_pos
        line = doc.line_at(position.line)
        span = hol_word_at(line, position.character)
        if span is None:
            return [], None
        begin, end = span
        # `^x`, but not the `^` of a type such as `real^N`.
        if line[begin - 1:begin] == "^" and not re.match(r"[\w']", line[begin - 2:begin - 1]):
            return None
        word_range = Range(position.with_(character=begin), position.with_(character=end))
        word = line[begin:end]
        word_start = offset - position.character + begin
        if self._in_type(doc, region, word_start):
            return self.database.find_types(word, doc.path), word_range
        # A variable the term binds hides a constant of its name.
        if bound_in_term(doc.text, term, word_start, word):
            return [], word_range
        return self.database.find_constants(word, doc.path), word_range

    def hover(self, doc: TextDoc, position: Position) -> tuple[str, Range | None] | None:
        """The statement of the definition at the position, else None.
        None for local names, which have no statement, and in a comment or
        string. Inside a term, the statement of the definition of the HOL constant."""
        region = self._enclosing_token(doc, doc.offset_at(position))
        if region is not None and region.type in (TokenType.comment, TokenType.string):
            return None
        constants = self.term_constants(doc, position)
        if constants is not None:
            found, word_range = constants
            return (found[0].to_string(), word_range) if found else None
        word, word_range = util.get_word_at_position(doc, position)
        if not word:
            return None
        if self.local_binding(doc, word, word_range) is not None:
            return None
        defs, mods = self.database.find_definitions_and_modules(
            word, doc.path, doc.offset_at(position)
        )
        if defs:
            return defs[0].to_string(), word_range
        mod = next(iter(mods), None)
        if mod is not None:
            return mod.to_string(), word_range
        return None

    def definition(self, doc: TextDoc, position: Position) -> list[DefinitionTarget]:
        """Go to Definition: the file named by a `needs` string; inside a term,
        the HOL constants the name names; else the definitions and modules
        the word at the position names. Nothing else in a comment or string."""
        if position.line < 0 or position.line >= doc.line_count:
            return []
        region = self._enclosing_token(doc, doc.offset_at(position))
        if region is not None and region.type == TokenType.comment:
            return []
        imports = ["needs", "loads", "loadt", *self._settings.custom_commands.imports]
        line = doc.line_at(position.line)
        for m in re.finditer(r'\b(?:' + "|".join(imports) + r')\s*"(.*?)"', line):
            text = m.group(0)
            first = m.start() + text.find('"')
            last = m.start() + text.rfind('"')
            # The string the import opens: not text in a term, or in another string.
            opens_region = region is None or region.start_pos == doc.offset_at(position.with_(character=first))
            if first <= position.character <= last and opens_region:
                dep = self.database.find_dependency(doc.path, m.group(1))
                loc = dep.get_location() if dep is not None else None
                if loc is None:
                    return []
                return [DefinitionTarget(loc.path, loc.range)]
        if region is not None and region.type == TokenType.string:
            return []
        constants = self.term_constants(doc, position)
        if constants is not None:
            return [DefinitionTarget(loc.path, loc.range) for loc in (c.get_location() for c in constants[0])]
        word, word_range = util.get_word_at_position(doc, position)
        if not word:
            return []
        local = self.local_binding(doc, word, word_range)
        if local is not None:
            loc = location(doc.path, doc.position_at(local))
            return [DefinitionTarget(loc.path, loc.range)]
        defs, mods = self.database.find_definitions_and_modules(
            word, doc.path, doc.offset_at(position)
        )
        return [
            DefinitionTarget(loc.path, loc.range)
            for loc in (found.get_location() for found in [*defs, *mods])
        ]

    def completion(self, doc: TextDoc, position: Position) -> list[Completion]:
        """Names, module members, or import paths completing the position."""
        if position.line < 0 or position.line >= doc.line_count:
            return []
        region = self._enclosing_token(doc, doc.offset_at(position))
        if region is not None:
            if region.type == TokenType.comment:
                return []
            if region.type == TokenType.string:
                return self._completion_file_names(doc, position, region)
            terms = self._completion_terms(doc, position, region)
            if terms is not None:
                return terms
            # An `^` antiquotation names an OCaml value: complete names.
        if self._at_binder_position(doc, position):
            return []
        word, word_range = util.get_word_at_position(doc, position)
        if not word or word_range is None or util.is_operator_word(word):
            return []
        typed = word[:position.character - word_range.start.character]
        if not typed:
            # At the start of the word nothing is typed yet: no prefix to filter on.
            return []
        deps = self.database.all_dependencies(doc.path)
        open_modules = self.database.all_open_modules(doc.path, doc.offset_at(position), deps)
        if "." in typed:
            return self._completion_qualified(word, word_range, position, deps, open_modules)
        return self._completion_names(word, word_range, position, deps, open_modules)

    def _definition_completion(self, definition: Definition, qualified: bool,
                               edit_range: Range | None = None) -> Completion:
        return Completion(
            label=definition.full_name if qualified else definition.name,
            kind=DEFINITION_TYPE_NAMES[definition.def_type],
            documentation=definition.to_string() if definition.def_type != DefinitionType.other else None,
            edit_range=edit_range,
        )

    def _module_completion(self, module: Module, qualified: bool,
                           edit_range: Range | None = None) -> Completion:
        return Completion(
            label=module.full_name if qualified else module.name,
            kind="module",
            documentation=module.to_string(),
            commit_characters=["."],
            edit_range=edit_range,
        )

    def _enclosing_token(self, doc: TextDoc, offset: int) -> Token | None:
        """The comment, string, or term holding the offset."""
        file = self.database.get_file_index(doc.path)
        # Top-level items start outside all three: lex from the last one.
        start = max((d.source_start for d in file.definitions
                     if d.source_start is not None and d.source_start <= offset), default=0) if file else 0
        return enclosing_token(doc.text, start, offset)

    def _completion_terms(self, doc: TextDoc, position: Position, region: Token) -> list[Completion] | None:
        """Constants starting with the name at the position in the term
        token, or types in a type of the term; None in an `^` antiquotation,
        which names an OCaml value. A variable the term binds completes to
        nothing."""
        term = region.start_pos
        offset = doc.offset_at(position)
        line = doc.line_at(position.line)
        span = hol_word_at(line, position.character)
        if span is None and position.character > 0:
            # Typing just before a bracket, `(fib|)`: the name ending at the cursor.
            before = hol_word_at(line, position.character - 1)
            span = before if before is not None and before[1] == position.character else None
        if span is None:
            return []
        begin, end = span
        # `^x`, but not the `^` of a type such as `real^N`.
        if line[begin - 1:begin] == "^" and not re.match(r"[\w']", line[begin - 2:begin - 1]):
            return None
        prefix = line[begin:position.character]
        if not prefix:
            return []
        word_start = offset - position.character + begin
        deps = self.database.all_dependencies(doc.path)
        edit_range = Range(position.with_(character=begin), position.with_(character=end))
        if self._in_type(doc, region, word_start, prefix):
            types = self.database.filter_types_by_name(lambda name: name.startswith(prefix), deps)
            return [self._definition_completion(found, False, edit_range) for found in types]
        # A variable the term binds hides the constants, and so does one
        # being named, before the binder's dot.
        if bound_in_term(doc.text, term, word_start, line[begin:end]) or in_open_binder(doc.text, term, word_start):
            return []
        found = self.database.filter_constants_by_name(lambda name: name.startswith(prefix), deps)
        return [self._definition_completion(constant, False, edit_range) for constant in found]

    def _at_binder_position(self, doc: TextDoc, position: Position) -> bool:
        """Whether the position declares a name instead of using one: the
        line up to the cursor ends in a `_BINDER_SITE_RE` match."""
        before = doc.line_at(position.line)[:position.character]
        return _BINDER_SITE_RE.search(before) is not None

    def _completion_edit_range(self, word: str, word_range: Range, position: Position,
                               edit_start: int) -> Range:
        """The span an accepted completion replaces, from edit_start over the rest of the name part."""
        edit_end = position.character
        for char in word[edit_end - word_range.start.character:]:
            # The edit covers the rest of the name too, stopping at a dot.
            if char not in string.ascii_letters + string.digits + "_'":
                break
            edit_end += 1
        return Range(position.with_(character=edit_start), position.with_(character=edit_end))

    def _completion_names(self, word: str, word_range: Range, position: Position,
                          deps: set[str], open_modules: set[Module]) -> list[Completion]:
        """Definitions and modules in deps whose names start with the typed prefix."""
        prefix = word[:position.character - word_range.start.character]
        edit_range = self._completion_edit_range(word, word_range, position, word_range.start.character)
        defs, mods = self.database.filter_by_name(lambda name: name.startswith(prefix), deps)
        items = [self._module_completion(mod, mod.parent is not None and mod.parent not in open_modules,
                                         edit_range)
                 for mod in mods]
        items.extend(self._definition_completion(defn, defn.module is not None and defn.module not in open_modules,
                                                 edit_range)
                     for defn in defs)
        return items

    def _completion_qualified(self, word: str, word_range: Range, position: Position,
                              deps: set[str], open_modules: set[Module]) -> list[Completion]:
        """Members of the modules the dotted word names, starting with its last segment."""
        typed = word[:position.character - word_range.start.character]
        head, _, prefix = typed.rpartition(".")
        modules = sorted(self.database.resolve_module_name(head, open_modules, deps),
                         key=lambda mod: (mod.get_file_path(), mod.start))
        edit_range = self._completion_edit_range(word, word_range, position,
                                                  position.character - len(prefix))
        defs, _ = self.database.filter_by_name(lambda name: name.startswith(prefix), deps)
        items: list[Completion] = []
        for module in modules:
            items.extend(self._definition_completion(defn, False, edit_range)
                         for defn in defs if defn.module is module)
            items.extend(self._module_completion(mod, False, edit_range)
                         for mod in module.modules if mod.name.startswith(prefix))
        return items

    def _completion_file_names(self, doc: TextDoc, position: Position, string: Token) -> list[Completion]:
        """Files and folders completing the string the position is in, when
        an import opens it on the cursor's line; else nothing."""
        imports = ["needs", "loads", "loadt", *self._settings.custom_commands.imports]
        quote = doc.position_at(string.start_pos)
        line = doc.line_at(position.line)
        command = re.search(r"\b(" + "|".join(imports) + r")\s*$", line[:quote.character])
        if quote.line != position.line or command is None:
            return []
        prefix = line[quote.character + 1:position.character]
        directory, _, name_prefix = prefix.rpartition("/")
        name_start = position.character - len(name_prefix)
        name_end = position.character
        # The edit covers the rest of the path segment too.
        while name_end < len(line) and line[name_end] not in "/\"":
            name_end += 1
        edit_range = Range(position.with_(character=name_start), position.with_(character=name_end))
        items: list[Completion] = []
        searched: set[str] = set()
        # `loads` resolves under the HOL Light directory only.
        if command.group(1) == "loads":
            bases = [self._settings.hol_path]
        else:
            bases = self.database.search_dirs(doc.path, string.start_pos, self._settings.hol_path, self.root_paths)
        for base in bases:
            search_dir = os.path.abspath(os.path.join(base, directory))
            if search_dir in searched:
                # Two search directories over one list it once.
                continue
            searched.add(search_dir)
            try:
                entries = util.read_dir(os.path.join(base, directory))
            except OSError:
                # A path that does not exist completes to nothing.
                continue
            for entry in entries:
                if entry.name.startswith(".") or not entry.name.startswith(name_prefix):
                    continue
                # A link to a folder completes as a folder.
                is_dir = entry.is_dir()
                if not is_dir and not entry.name.endswith((".ml", ".hl")):
                    continue
                items.append(Completion(label=entry.name, kind="folder" if is_dir else "file",
                                        sort_text=" " + entry.name,
                                        commit_characters=["/"] if is_dir else None,
                                        edit_range=edit_range))
        return items

    def missing_loads(self, file_path: str) -> dict[str, list[MissingLoad]]:
        """For the file and every file it sees, the loads in it that cannot be
        found (an empty list when there are none)."""
        missing: dict[str, list[MissingLoad]] = {}
        for path in sorted({file_path} | self.database.all_dependencies(file_path)):
            file = self.database.get_file_index(path)
            if file is not None:
                missing[path] = [MissingLoad(dep.name, dep.range)
                                 for dep in file.dependencies if not dep.is_resolved and not dep.extra]
        return missing

    def document_symbols(self, file_path: str) -> list[SymbolInfo]:
        """Definitions and modules of the file, in position order."""
        file = self.database.get_file_index(file_path)
        if file is None:
            return []
        symbols = [module_symbol(m) for m in file.modules] + [
            definition_symbol(d) for d in file.definitions
        ]
        return sorted(symbols, key=lambda s: (s.position.line, s.position.character))

    def search_symbols(self, predicate: Callable[[str], bool],
                       deps: set[str] | None = None) -> list[SymbolInfo]:
        """Definitions and modules whose names satisfy the predicate."""
        defs, mods = self.database.filter_by_name(predicate, deps)
        return [module_symbol(m) for m in mods] + [definition_symbol(d) for d in defs]

    def source(self, symbol: SymbolInfo) -> SourceInfo | None:
        """Document and offsets of the item defining the symbol. The document
        is read once; callers slice what they show from it."""
        if symbol.source_start is None or symbol.source_end is None:
            return None
        return SourceInfo(self.get_document(symbol.path), symbol.source_start, symbol.source_end)

    def references(self, doc: TextDoc, start: int, end: int,
                   exclude: SymbolInfo | None = None) -> list[Reference]:
        """Names used in text[start, end) of the document (outside comments,
        strings, and HOL terms) which name indexed definitions, in order of
        first use. Names bound in the range itself (parameters, `let ... in`,
        `fun`, match patterns) are left out."""
        text = doc.text
        seen = bound_names(text, start, end)
        result: list[Reference] = []

        def is_excluded(symbol: SymbolInfo) -> bool:
            return (
                exclude is not None
                and symbol.path == exclude.path
                and symbol.offset == exclude.offset
            )

        pos = start
        while True:
            m = REFERENCE_RE.search(text, pos)
            if m is None or m.start() >= end:
                break
            word = m.group(0)
            pos = m.end()
            if word == "(*":
                pos = skip_comments(text, m.start())
                continue
            if not is_name_start(word):
                continue
            if word in OCAML_KEYWORDS or word in seen:
                continue
            seen.add(word)
            defs, _ = self.database.find_definitions_and_modules(word, doc.path, m.start())
            symbols = [s for s in (definition_symbol(d) for d in defs) if not is_excluded(s)]
            if symbols:
                result.append(Reference(word, symbols))
        return result


def resolve_path(file_path: str, workspace: str) -> str:
    if os.path.isabs(file_path):
        return os.path.normpath(file_path)
    return os.path.normpath(os.path.join(workspace or os.getcwd(), file_path))
