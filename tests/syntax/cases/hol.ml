(* Syntax cases. HOL Light's own forms, which HOL Light reads through its preprocessor,
   so OCaml is not asked about them.
   The format is in tests/README.md, "Syntax cases". *)

(* case: hol.theorem +hol *)
let ADD_COMM = prove
 (`!m n. m + n = n + m`,
  ARITH_TAC);;
(* expect: ADD_COMM:theorem *)

(* case: hol.theorem-time +hol *)
let ADD_SYM = time prove(`!m n. m + n = n + m`, ARITH_TAC);;
(* expect: ADD_SYM:theorem *)

(* case: hol.theorem-rule +hol *)
let LEMMA = ARITH_RULE `x + 0 = x`;;
let LEMMA2 = REAL_ARITH `&1 + &1 = &2`;;
(* expect: LEMMA:theorem LEMMA2:theorem *)

(* case: hol.definition +hol *)
let DOUBLE = new_definition `DOUBLE n = 2 * n`;;
let HALF = define `HALF n = n DIV 2`;;
let TRIPLE = new_basic_definition `TRIPLE = \n. 3 * n`;;
(* expect: DOUBLE:definition HALF:definition TRIPLE:definition *)

(* case: hol.recursive-definition +hol *)
let FACT = new_recursive_definition num_RECURSION
  `(FACT 0 = 1) /\ (!n. FACT (SUC n) = SUC n * FACT n)`;;
(* expect: FACT:definition *)

(* case: hol.term +hol *)
let t = `x + 1`;;
(* expect: t:term *)

(* case: hol.term-hides-code +hol *)
let t = `a ;; let y (* " b`;;
let z = 1;;
(* expect: t:term z *)

(* case: hol.term-in-string +hol *)
let s = "`";;
let z = 1;;
(* expect: s z *)

(* case: hol.loads +hol *)
needs "arith.ml";;
loads "Library/words.ml";;
loadt "Multivariate/vectors.ml";;
(* expect load: arith.ml Library/words.ml Multivariate/vectors.ml *)

(* case: hol.loads-in-comment-and-string +hol *)
(* needs "a.ml";; *)
let s = "needs \"b.ml\";;";;
needs "real.ml";;
(* expect: s *)
(* expect load: real.ml *)

(* case: hol.uppercase-value +hol *)
let CONJ_TAC' = CONJ_TAC;;
let MY_TAC (asl, w) = ALL_TAC (asl, w);;
(* expect: CONJ_TAC' MY_TAC *)

(* case: hol.operator-value +hol *)
let (THEN') = fun t1 t2 -> t1 THEN t2;;
(* expect: THEN' *)

(* case: hol.kernel-module +hol *)
module Hol = struct
  let mk_type x = x
  let dest_type x = x
end;;
let after = 0;;
(* expect: Hol.mk_type Hol.dest_type after *)
(* expect module: Hol *)

(* case: hol.parse-as-infix +hol *)
parse_as_infix("++", (16, "right"));;
let (++) x y = x + y;;
(* expect: ++ *)

(* case: hol.jrh-lexer-unset +hol *)
(* known: the lexer switches are not read: after `unset_jrh_lexer`, `MY_VALUE` is a constructor, so its `let` defines nothing *)
unset_jrh_lexer;;
module Gr = struct
  module V = struct let create x = x end
end;;
let v = Gr.V.create 1;;
let MY_VALUE = 1;;
set_jrh_lexer;;
let MY_TAC = 2;;
(* expect: Gr.V.create v MY_TAC *)
(* expect module: Gr Gr.V *)

(* case: hol.jrh-lexer-in-comment-and-string +hol *)
(* unset_jrh_lexer;; *)
let s = "unset_jrh_lexer;;";;
let MY_TAC = 1;;
(* expect: s MY_TAC *)

(* case: hol.jrh-lexer-unset-underscore +hol *)
(* known: the lexer switches are not read, and `_x` is read as a value name; HOL Light reads it as a constructor in either mode *)
unset_jrh_lexer;;
let _x = 1 and y = 2;;
set_jrh_lexer;;
(* expect: y *)
