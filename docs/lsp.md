# Language server

The language server `hol-language-server` gives an editor lookups over HOL Light source files. Setup: [README](../README.md).

## What it does

- Hover: shows what the word under the cursor is.
  - A theorem or definition: its statement.
  - Any other value: its name, and its type when the source writes one.
  - A module: its name.
  - A local name (see below): nothing.
  - Inside a term (between backquotes), a HOL constant: the statement of the definition that introduces it, also while the closing backquote is still missing. A variable: nothing.
  - In a type inside a term (see "Types in terms" under Go to Definition), a HOL type: the command that makes it, such as `define_type "colour = Red | Green"`. A type variable: nothing.
  - In a comment or a string: nothing. A string may span lines, or be a quoted string such as `{|...|}` or `{id|...|id}`.
  - It does not show the HOL Light `Help/` pages.
- Go to Definition: jumps to where a name is defined.
  - Works for definitions and modules.
  - A module a loaded file opens stays open for the files loaded after it, in load order.
  - Works for local names: a `let ... in` name, a function parameter, or a variable of a `match`, `function` or `try` arm. It jumps to the binding in scope, not to a top-level definition with the same name.
    - Scope is found by a heuristic over brackets, `let ... in`, and arms, not the full OCaml grammar.
    - Patterns longer than 40 tokens are not read, so their names are not found as local.
    - A constructor in a pattern, such as `Some` in `Some x`, counts as a bound name.
    - Local names are found only inside a top-level definition, not in a bare expression such as `e;;`.
  - Inside a term (between backquotes), it works for HOL constants, not OCaml names, also while the closing backquote is still missing. It jumps to the constant in the term of the definition that introduces it, such as `fib` in `let FIB = define `fib 0 = 0 /\ ...``. A variable in a term goes nowhere. An antiquotation such as `^t` names an OCaml value and is looked up as one.
    - A name bound by `!`, `?`, `?!`, `\`, `@`, or the words `forall`, `exists`, `existsunique` or `lambda` is a variable in the binder and its body, even when a constant has that name: `Q1` in `!Q1. Q1 = 2` goes nowhere, and hover shows nothing. The body ends at the bracket that closes around the binder, or at the `;` of a list the binder is an element of. Other binding forms, such as `let ... in` or `{x | ...}` inside a term, are not read.
    - Constants are read from `define`, `new_definition`, `new_basic_definition`, `new_recursive_definition`, `new_inductive_definition`, and custom definition commands: the head of each clause's left side, or of each rule's conclusion.
    - An infix head, as in `x IN s = ...`, is found when it is a symbol, is declared with `parse_as_infix` in the same file or a core HOL Light file, or the name before it is bound by `!` or `forall`. Otherwise the name before it is taken.
    - Not read: constructors of `define_type`, `new_specification`, and constants named through an overloaded interface: `inv` finds nothing, and `+` finds every definition written with `+`.
    - Terms in Unicode syntax are not read.
    - Types in terms: a name in a type goes to the command that makes the type, not to a constant: `real` in `\x:real^3. f x` goes to `define_quotient_type "real"` in `realax.ml`, not to the constant `real` of `Multivariate/complex_algebra.ml`.
      - A type is the one after a `:` (`x:num`, `(f:A->bool)`, the universe `(:real^N)`), or a whole type quotation, a term starting with `:` (`` `:num list` ``). It is read as HOL Light's parser reads it: the operators `->`, `+`, `#` and `^`, brackets, and type constructors after their arguments (`num list`, `(A,B)prod`, `(N)list`).
      - A name in a type that no type has is a type variable, and goes nowhere: `N` in `real^N`, unless the file or what it loads makes a type `N`. A name after an operand is a type constructor only if it names a type that takes arguments, as in HOL Light; otherwise the type ends before it, and the name is a variable: `y` in `!x:num y. ...`, and also `bool` in `!x:num bool. bool`, since `bool` takes none. How many arguments a type takes is read from `new_type` and `the_type_constants`; for `define_type`, `define_record_type`, `define_auto_record_type` and `parse_inductive_type_specification`, it is the number of names in the constructors' argument types that no type has (`A` in `list = NIL | CONS A list`); an abbreviation takes none. `new_type_definition`, `new_basic_type_definition` and `define_quotient_type` do not say, so their types are taken as constructors there. As in HOL Light, an operand takes one constructor: `num list list` needs brackets, `(num list)list`.
      - Types are read from `new_type`, `new_type_definition`, `new_basic_type_definition`, `define_quotient_type`, `new_type_abbrev`, the clauses of `define_type`, `define_record_type`, `define_auto_record_type` and `parse_inductive_type_specification` (several, split at `;`, skipping HOL Light's `//` comments as its lexer does: a `//` token to the end of the line of the string's value), and the kernel's `the_type_constants` (`bool`, `fun`), when the name is written as a string there. A numeral in a type is a type too, and only `1` is made by a command.
  - On `needs "..."`, it opens the file named. See "Load path" below for where it is searched.
  - In a comment or any other string: nothing, also on a commented-out `needs`. A quoted string does not name a file to load: `needs {|a.ml|}` is not followed.
- Completion: suggests what continues the word or path under the cursor.
  At most 200 items; a longer list is marked incomplete, so the editor asks
  again as more is typed. A change on disk to a file already loaded shows
  up at the next hover or Go to Definition, not at completion.
  - A name: definitions and modules in the files read whose name starts with
    what is typed. A member of a module that is not open is suggested with
    its module name (`Kernel.kfun2`). At the start of a word nothing is
    typed yet, so nothing is suggested.
  - After a dot: the definitions and modules of the named module that start
    with the rest (`Utils.Pa` suggests `Pair`).
  - Inside `needs "..."` (also `loads`, `loadt`, and custom imports): the
    `.ml` and `.hl` files and folders under the root paths and the load path
    that start with what is typed, or under the HOL Light directory for `loads`.
    Typing `"` or `/` opens the list.
  - A name being defined: nothing. After `let`, `and`, `fun`, `module`, or
    `module type`, while only names follow it, in tuples or lists if any
    (`let (a, name`), the word declares a name instead of using one. A
    keyword in between ends that, so the name in `let open M in name`
    completes.
  - Inside a term: the HOL constants starting with the name, also while
    the closing backquote is still missing; in a type inside a term, the
    HOL types starting with it, also for a type constructor being written
    after its argument (`l:num li`) when one starts with it. A variable the term binds, or
    one being named before the binder's dot (`!name`, `forall name`), completes to nothing,
    and an `^` antiquotation completes OCaml names instead.
  - In a comment, a string, or on an operator: nothing. Only an uncommented
    import string completes, to file names.
- Symbols.
  - The outline of the open file: every definition and module in it.
  - Search across all files read: names containing the search text, ignoring case, at most 1000 results.
- Warnings on missing files.
  - A `needs`, `loads` or `loadt` (or custom import) whose file cannot be found gets a warning underline on the file name.
  - This covers the open file and every file it loads. Those show in the Problems panel.
  - The underline goes away once the file is found, for example after fixing the name.

## Load path

`load_path` is a runtime value in HOL Light, so the server reads only the simple statements, with string constants:

- `load_path := "dir" :: !load_path;;` and `load_path := ["dir"] @ !load_path;;`: searched before the root paths.
- `load_path := !load_path @ ["dir"];;`: searched after them.
- `load_path := ["dir"];;`: searched first. The root paths stay, so a load the server cannot judge gets no warning.

Such a statement applies to the later loads of the same file (`needs`, `loadt`, and custom imports, not `loads`), in order, and to completion of their paths. It does not reach the files that file loads, or the file that loads it. An initial `$/` is the HOL Light directory and `$$` a real `$`. A relative directory is tried under each root path. Anything else assigned to `load_path`, such as `Filename.concat (!hol_dir) "dir"`, is not read.

Directories from `--load-path` or the `HOLLIGHT_LOAD_PATH` environment variable ([configuration.md](configuration.md)) apply to every file, after the root paths and before what `!load_path @ [...]` adds.

## Settings

- The server takes command-line flags ([configuration.md](configuration.md)).
- An editor can also send settings when it starts the server (the LSP `initializationOptions`). These win over the flags.
  - They may be wrapped as `{"hol-light": {...}}` or sent bare.
  - `path` (text): the HOL Light directory.
  - `rootPaths` (list of text): where `needs` paths are searched. The load path has no setting here: use the flag or the environment variable.
  - `autoIndex` (true/false): read each file as it is opened or edited. Default true.
  - `indexWorkspace` (true/false): read every `.ml`/`.hl` file of the workspace at startup. Default true.
  - `customImports`, `customProveCommands`, `customDefinitions` (lists of text): your project's own command names, the same as `--custom-import`, `--custom-prove-command` and `--custom-definition`. `customTheorems` is the old name of `customProveCommands`, still accepted; when both are given, both lists are taken.
  - `extraDependencies` (text): the JSON file of loads the sources do not write, the same as `--extra-dependencies`.
  - Any other setting, or a value of the wrong type, stops startup with the reason.
- Defaults when nothing is set.
  - HOL Light directory: `$HOL_LIGHT_DIR`.
  - Workspace: the first folder open in the editor (`--workspace` overrides it).
- Startup reads the core HOL Light files, so a missing or wrong HOL Light directory stops it.

## Messages

- A warning pop-up once at startup, for files the workspace loads that cannot be found.
- The server log (stderr, which the editor keeps).
  - Statements the parser could not read.
  - Files that are not valid UTF-8. They are still read, with the bad bytes replaced.
  - Directories and files of the workspace that cannot be read. They are skipped.

## Not provided

- Diagnostics other than missing files, such as type errors.
- Editor commands.
- Anything that needs a running HOL Light, such as sending a statement or tactic to it.
