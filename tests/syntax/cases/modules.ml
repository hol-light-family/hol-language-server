(* Syntax cases. Module items, module expressions and types, attributes and extension
   nodes (manual: modules.html, modtypes.html, attributes.html,
   extensionnodes.html, and the extension pages).
   The format is in tests/README.md, "Syntax cases". *)

(* case: module.struct *)
module M = struct let x = 1 end
(* expect: M.x *)
(* expect module: M *)

(* case: module.nested *)
module M = struct
  let x = 1
  module N = struct
    let y = 2
  end
  let z = 3
end
let w = 4
(* expect: M.x M.N.y M.z w *)
(* expect module: M M.N *)

(* case: module.struct-separators *)
module M = struct let x = 1;; let y = 2;; end;;
let after = 0
(* expect: M.x M.y after *)
(* expect module: M *)

(* case: module.struct-begin-end *)
module M = struct
  let x = begin 1 end
  let y = 2
end
(* expect: M.x M.y *)
(* expect module: M *)

(* case: module.struct-sig-inside *)
module M = struct
  module type S = sig val x : int end
  let y = 1
end
let z = 2
(* expect: M.y z *)
(* expect module: M *)

(* case: module.struct-object-inside *)
(* known: the `end` of an `object` inside a struct closes the module *)
module M = struct
  let o = object method m = 1 end
  let y = 1
end
let z = 2
(* expect: M.o M.y z *)
(* expect module: M *)

(* case: module.struct-class-inside *)
(* known: the `end` of an `object` inside a struct closes the module *)
module M = struct
  class c = object end
  let y = 1
end
let z = 2
(* expect: M.y z *)
(* expect module: M *)

(* case: module.alias *)
module L = List
let after = 0
(* expect: after *)

(* case: module.functor-sugar *)
module F (X : S) = struct let y = X.x end
(* expect: F.y *)
(* expect module: F *)

(* case: module.functor-many *)
(* known: a functor with more than one parameter is not read *)
module F (X : S) (Y : S) = struct let z = 1 end
(* expect: F.z *)
(* expect module: F *)

(* case: module.functor-expr *)
module F = functor (X : S) -> struct let y = 1 end
(* expect: F.y *)
(* expect module: F *)

(* case: module.functor-generative *)
(* known: a generative functor `module G () = ...` is not read *)
module G () = struct let y = 1 end
(* expect: G.y *)
(* expect module: G *)

(* case: module.functor-result-type *)
module F (X : S) : T = struct let y = 1 end
(* expect: F.y *)
(* expect module: F *)

(* case: module.apply *)
module N = Set.Make (String)
let after = 0
(* expect: after *)

(* case: module.apply-struct *)
(* known: `F (struct ... end)` is read as the body of the module being defined *)
module N = F (struct let x = 1 end)
let after = 0
(* expect: after *)

(* case: module.apply-generative *)
(* known: applying a generative functor, `G ()`, warns *)
module N = G ()
let after = 0
(* expect: after *)

(* case: module.constraint-in-definition *)
module M : S = struct let x = 1 end
(* expect: M.x *)
(* expect module: M *)

(* case: module.constraint-in-expression *)
module M = (struct let x = 1 end : S)
(* expect: M.x *)
(* expect module: M *)

(* case: module.unpack *)
(* known: `(val m : S)` warns *)
module M = (val m : S)
let after = 0
(* expect: after *)

(* case: module.rec *)
(* known: `module rec` is not read *)
module rec A : sig val x : int end = struct let x = 1 end
and B : sig val y : int end = struct let y = 2 end
(* expect: A.x B.y *)
(* expect module: A B *)

(* case: module.attribute *)
module M = struct let x = 1 end [@@deprecated "no"]
let after = 0
(* expect: M.x after *)
(* expect module: M *)

(* case: modtype.sig *)
module type S = sig val x : int type t end
let after = 0
(* expect: after *)

(* case: modtype.sig-separators *)
module type S = sig val x : int;; val y : int end
let after = 0
(* expect: after *)

(* case: modtype.sig-nested *)
module type S = sig
  module M : sig val x : int end
  val y : int
end
let after = 0
(* expect: after *)

(* case: modtype.spec.val modtype.spec.external modtype.spec.type modtype.spec.exception modtype.spec.class modtype.spec.class-type modtype.spec.module modtype.spec.module-functor modtype.spec.module-type modtype.spec.open modtype.spec.include modtype.spec.module-rec modtype.spec.module-alias *)
(* known: specifications inside `sig` are read as items: module specifications warn, and `open List` is recorded *)
module type S = sig
  val x : int
  external f : int -> int = "c_f"
  type t = A
  exception E
  class c : object method m : int end
  class type ct = object end
  module M : T
  module F (X : T) : T
  module type U
  module type V = sig end
  open List
  include T
  module rec R : T and Q : T
  module L = List
end
let after = 0
(* expect: after *)

(* case: modtype.spec.substitution *)
module type S = sig
  type t
  type u := t
  module N := List
end
let after = 0
(* expect: after *)

(* case: modtype.path *)
module type T = S
let after = 0
(* expect: after *)

(* case: modtype.functor *)
(* known: functor module types warn *)
module type F = functor (X : S) -> S
let after = 0
(* expect: after *)

(* case: modtype.arrow *)
module type F = S -> S
let after = 0
(* expect: after *)

(* case: modtype.generative *)
(* known: functor module types warn *)
module type G = functor () -> S
let after = 0
(* expect: after *)

(* case: modtype.with-type *)
module type T = S with type t = int and type 'a u = 'a list
let after = 0
(* expect: after *)

(* case: modtype.with-module *)
module type T = S with module M = List
let after = 0
(* expect: after *)

(* case: modtype.with-destructive *)
(* known: `:=` substitutions warn *)
module type T = S with type t := int and module M := List
let after = 0
(* expect: after *)

(* case: modtype.with-module-type *)
(* known: `with module type` constraints warn *)
module type T = S with module type U = V
let after = 0
(* expect: after *)

(* case: modtype.of *)
module type T = module type of List
let after = 0
(* expect: after *)

(* case: modtype.of-in-constraint *)
(* known: `module type of` in a constraint warns *)
module M : module type of List = List
let after = 0
(* expect: after *)

(* case: modtype.paren *)
module type T = (S)
let after = 0
(* expect: after *)

(* case: open.path *)
(* known: an `open` not ended by `;;` hides the `open` on the next line *)
open List
open Stdlib.Printf
let x = 1
(* expect: x *)
(* expect open: List Stdlib.Printf *)

(* case: open.in-module *)
module M = struct
  open List
  let x = 1
end
(* expect: M.x *)
(* expect module: M *)
(* expect open: List *)

(* case: open.bang *)
(* known: `open!` is not read *)
open! List
let x = 1
(* expect: x *)
(* expect open: List *)

(* case: open.struct *)
(* known: `open struct ... end` is recorded as an open of `struct`, and its values are not read *)
open struct let x = 1 end
let y = 2
(* expect: x y *)

(* case: open.functor-application *)
(* known: `open F (X)` is recorded as an open of `F` *)
open Set.Make (String)
let y = 2
(* expect: y *)

(* case: include.path *)
include List
let x = 1
(* expect: x *)
(* expect include: List *)

(* case: include.struct *)
(* known: `include struct ... end` is recorded as an include of `struct`, and its values are not read *)
include struct let x = 1 end
let y = 2
(* expect: x y *)

(* case: include.functor-application *)
(* known: `include F (X)` is recorded as an include of `F` *)
include Set.Make (String)
let y = 2
(* expect: y *)

(* case: attribute.item *)
let x = 1 [@@deprecated "no"]
(* expect: x *)

(* case: attribute.floating *)
[@@@warning "-32"]
let x = 1
(* expect: x *)

(* case: attribute.infix *)
(* known: `let[@attr]` is not read *)
let[@inline] f x = x
(* expect: f *)

(* case: attribute.expression *)
let x = (1 [@foo])
(* expect: x *)

(* case: attribute.type *)
type t = int [@@deriving show]
let after = 0
(* expect: after *)

(* case: extension.item *)
[%%ext let x = 1]
let y = 2
(* expect: y *)

(* case: extension.infix-let *)
(* known: `let%ext` warns *)
let%ext x = 1
let y = 2
(* expect: y *)

(* case: extension.expression *)
let x = [%ext 1]
(* expect: x *)

(* case: extension.quoted *)
(* known: quoted extensions `{%ext|...|}` are not read as quoted strings: a double quote inside one opens a string *)
let x = {%ext|text " (* |}
let y = 2
(* expect: x y *)

(* case: extension.item-quoted *)
{%%ext|let z = 1|}
let y = 2
(* expect: y *)

(* case: module.paren *)
module M = (struct let x = 1 end)
(* expect: M.x *)
(* expect module: M *)
