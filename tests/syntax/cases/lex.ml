(* Syntax cases. Lexical conventions: blanks, comments, identifiers, literals and
   operators (manual: lex.html).
   The format is in tests/README.md, "Syntax cases". *)

(* case: lex.comment.nested *)
(* a (* b *) c *) let x = 1
(* expect: x *)

(* case: lex.comment.doc *)
(** A doc comment. *)
let x = 1
(* expect: x *)

(* case: lex.comment.string *)
(* known: a string inside a comment does not hide a comment end in it, and its closing quote then opens a string *)
(* "*)" *) let x = 1
let y = 2
(* expect: x y *)

(* case: lex.comment.quoted-string *)
(* known: a quoted string inside a comment does not hide a comment end in it *)
(* {|*)|} *) let x = 1
let y = 2
(* expect: x y *)

(* case: lex.comment.char *)
(* '"' *) let x = 1
(* expect: x *)

(* case: lex.comment.unclosed-in-string *)
let s = "(*"
let y = 2
(* expect: s y *)

(* case: lex.blank.crlf +crlf *)
let x = 1
let y = 2
(* expect: x y *)

(* case: lex.blank.tab *)
let	x =	1
let y = 2
(* expect: x y *)

(* case: lex.ident.underscore-prime-digit +hol *)
(* known: `_x` is read as a value name; HOL Light reads a name starting with `_` as a constructor *)
let _x = 1 and x' = 2 and x_1 = 3
(* expect: x' x_1 *)

(* case: lex.ident.latin1 +hol *)
(* known: a name starting with a Latin-1 letter loses that letter, so `été` is read as `té`; HOL Light reads `été` as a constructor *)
let été = 1
let caféine = 2
(* expect: caféine *)

(* case: lex.ident.raw *)
(* known: raw identifiers such as `\#match` are not read *)
let \#match = 1
let after = 0
(* expect: match after *)

(* case: lex.int *)
let a = 0x1F and b = 0o17 and c = 0b101 and d = 1_000 and e = 1l and f = 2L and g = 3n
(* expect: a b c d e f g *)

(* case: lex.float *)
let a = 1. and b = 1.5e-3 and c = 0x1p4 and d = 1_0.0_1
(* expect: a b c d *)

(* case: lex.char *)
let a = 'x' and b = '\'' and c = '\\' and d = '\065' and e = '\x41' and f = '\o101' and g = ' '
(* expect: a b c d e f g *)

(* case: lex.char.quotes *)
let a = '"' and b = '`' and c = '('
(* expect: a b c *)

(* case: lex.char.typevar *)
let f (x : 'a) (y : 'b) = x
let g = 1
(* expect: f g *)

(* case: lex.string.escapes *)
let s = "a\"b\\" and t = "\u{1F600}" and u = "line\
   continued"
(* expect: s t u *)

(* case: lex.string.code-inside *)
let s = "let y = 1;; (* x"
let z = 2
(* expect: s z *)

(* case: lex.string.multiline *)
let s = "a
let y = 1
"
let z = 2
(* expect: s z *)

(* case: lex.string.quoted *)
let s = {|a " b (* c|}
let t = 1
(* expect: s t *)

(* case: lex.string.quoted-id *)
let s = {foo|a |} " |foo}
let t = 1
(* expect: s t *)

(* case: lex.operator.infix *)
let ( <+> ) a b = a + b and ( |>> ) x f = f x
(* expect: <+> |>> *)

(* case: lex.operator.prefix *)
let ( !! ) x = x and ( ~~ ) x = x
(* expect: !! ~~ *)

(* case: lex.operator.star *)
let ( * ) a b = a and ( ** ) a b = a and ( *. ) a b = a
(* expect: * ** *. *)

(* case: lex.operator.keyword *)
let ( mod ) a b = a and ( lsl ) a b = a and ( or ) a b = a
(* expect: mod lsl or *)

(* case: lex.operator.hash *)
let ( ## ) a b = a
(* expect: ## *)

(* case: lex.linenum *)
# 10 "other.ml"
let x = 1
(* expect: x *)

(* case: lex.ident.keyword-prime *)
module M = struct
  let end' = 1
  let y = end'
end
let z = 2
(* expect: M.end' M.y z *)
(* expect module: M *)

(* case: lex.ident.keyword-inside *)
let letter = 1
let module_name = 2
let x = letter
(* expect: letter module_name x *)
