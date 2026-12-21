# Configuration

The flags of the language server `hol-language-server`. Setup: [README](../README.md).

- `--hol-path`: the HOL Light directory.
  - Must hold `hol.ml`. Without it the server stops and says why.
  - Default: `$HOL_LIGHT_DIR`.
- `--workspace`: the root of your project.
  - Default: the current directory. The language server uses the editor's open folder instead.
  - For s2n-bignum, whose proofs write `needs "arm/proofs/base.ml"`, use the s2n-bignum checkout.
- `--root`: a directory where `needs "..."` paths are searched. Repeat it for several.
  - Default: `.`, `{hol}`, `{workspace}`, tried in that order.
    - `.` is the directory of the file that has the `needs`.
    - `{hol}` is replaced by the HOL Light directory.
    - `{workspace}` is replaced by the workspace.
  - The first directory that has the file wins.
  - `loads "..."` paths ignore this list. They are always under the HOL Light directory.
  - Any other `{...}`, one whose value is not set, or an empty path stops the server.
- `--load-path`: a directory searched after the `--root` ones, like an entry of `load_path` in HOL Light. Repeat it for several.
  - Default: `$HOLLIGHT_LOAD_PATH`, split at `:` (`;` on Windows), as HOL Light does. Giving the flag replaces it.
  - An initial `$/` is the HOL Light directory, and `$$` a real `$`. A relative directory is relative to the directory the server runs in; `.` is the directory of the file that has the `needs`.
  - `loads "..."` paths ignore it too.
- `--custom-import`, `--custom-theorem`, `--custom-definition`: your project's own command names. Repeat each for several.
  - Use them when a project wraps the built-in commands, for example `let my_prove (t, tac) = prove (t, tac)`.
  - `--custom-import NAME`: `NAME "file.ml"` loads a file, like `needs`. It is searched the same way as `needs`.
  - `--custom-theorem NAME`: `let X = NAME ...` is a theorem with a statement, like `prove`.
  - `--custom-definition NAME`: `let X = NAME ...` is a constant definition, like `new_definition`.
  - Without them, these definitions are read as plain values with no statement, and those loads are not followed.
  - Each name must be a plain OCaml name (letters, digits, `_`, `'`). Anything else stops the server.
- `--extra-dependencies FILE`: a JSON file of loads that the sources do not write.
  - Use it when a file uses definitions from files it never loads, because a build script loads them first. Flyspeck, for one, loads its files from a list in `build/build.hl`.
  - The file is a JSON object from a file to the files it loads, in order: `{"b.ml": ["a.ml"]}` reads `b.ml` as if it began with `needs "a.ml";;`.
  - Loads are followed: with `{"b.ml": ["a.ml"], "c.ml": ["b.ml"]}`, `c.ml` sees `a.ml` too. A load order is a chain, each file naming the one before it.
  - Names, and the file itself, are relative to the workspace. An initial `$/` is the HOL Light directory. A load of a file that does not exist is left out, with a line in the server log.
  - A file that cannot be read, or is not such an object, stops the server.
  - Default: none. The core HOL Light files read without it.
- `--no-index-workspace`: do not read every `.ml`/`.hl` file of the workspace at startup.
  - By default they are all read. A directory or file that cannot be read is skipped, with a line in the server log. Links to directories are followed, and a directory reached twice is read once, under its real path if it has one in the workspace.
  - Reading them matters: a file can use definitions it never loads itself, because the file that loads it loaded them first. Those are found only when the loading file was read.
