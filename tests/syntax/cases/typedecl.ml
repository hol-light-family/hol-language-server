(* Syntax cases. Type and exception definitions, `external`, and classes (manual:
   typedecl.html, classes.html).
   The format is in tests/README.md, "Syntax cases". *)

(* case: type.abstract *)
type t
let after = 0
(* expect: after *)

(* case: type.variant *)
type t = A | B of int | C of int * string
let after = 0
(* expect: after *)

(* case: type.variant-leading-bar *)
type t =
  | A
  | B of int
let after = 0
(* expect: after *)

(* case: type.record *)
type r = { mutable f : int; g : 'a. 'a -> 'a; }
let after = 0
(* expect: after *)

(* case: type.params *)
type ('a, 'b) t = 'a * 'b
let after = 0
(* expect: after *)

(* case: type.variance *)
type +'a t = 'a list and -'a u = 'a -> unit and !'a v = V of 'a and +!'a w = W of 'a
let after = 0
(* expect: after *)

(* case: type.nonrec *)
type nonrec t = t list
let after = 0
(* expect: after *)

(* case: type.and *)
type t = A of u and u = B of t
let after = 0
(* expect: after *)

(* case: type.constraint *)
type 'a t = 'a constraint 'a = int
let after = 0
(* expect: after *)

(* case: type.private *)
type t = private int
let after = 0
(* expect: after *)

(* case: type.equation-and-representation *)
type t = M.u = A | B
let after = 0
(* expect: after *)

(* case: type.empty-variant *)
type t = |
let after = 0
(* expect: after *)

(* case: type.gadt *)
type _ t = Int : int t | Pair : 'a t * 'b t -> ('a * 'b) t
let after = 0
(* expect: after *)

(* case: type.extensible *)
type t = ..
type t += A | B of int
let after = 0
(* expect: after *)

(* case: type.extensible-effect *)
type _ Effect.t += Yield : unit Effect.t
let after = 0
(* expect: after *)

(* case: type.inline-record *)
type t = A of { x : int; mutable y : int }
let after = 0
(* expect: after *)

(* case: type.special-constructors *)
type t = [] | (::) of int * t
let after = 0
(* expect: after *)

(* case: type.poly-variant *)
type t = [ `A | `B of int ]
let after = 0
(* expect: after *)

(* case: type.object *)
type t = < m : int; n : string -> unit >
let after = 0
(* expect: after *)

(* case: type.first-column-let *)
type t = A
let x = 1
(* expect: x *)

(* case: exception.decl *)
exception E
exception F of int * string
let after = 0
(* expect: after *)

(* case: exception.alias *)
exception F = E
let after = 0
(* expect: after *)

(* case: exception.inline-record *)
exception G of { x : int }
let after = 0
(* expect: after *)

(* case: external.decl *)
external f : int -> int = "c_f"
external g : int -> int = "c_g" "c_g_native" [@@noalloc]
let after = 0
(* expect: after *)

(* case: class.definition *)
class c = object
  val x = 1
  val mutable y = 2
  method m = x
  method private n = y
  initializer y <- 3
end
let after = 0
(* expect: after *)

(* case: class.params *)
class ['a] c (x : 'a) = object method get = x end
let after = 0
(* expect: after *)

(* case: class.virtual *)
class virtual c = object method virtual m : int val virtual v : int end
let after = 0
(* expect: after *)

(* case: class.and *)
class a = object end and b = object end
let after = 0
(* expect: after *)

(* case: class.inherit *)
class d = object (self) inherit c as super method! m = 2 val! x = 3 end
let after = 0
(* expect: after *)

(* case: class.fun-let *)
class c = fun x -> let y = x in object method m = y end
let after = 0
(* expect: after *)

(* case: class.first-column-let *)
class c = object
method m =
let y = 1 in y
end
let after = 0
(* expect: after *)

(* case: class.type *)
class type ct = object method m : int end
let after = 0
(* expect: after *)

(* case: class.constraint *)
class ['a] c = object constraint 'a = int method m : 'a = 1 end
let after = 0
(* expect: after *)

(* case: class.expression-forms *)
class d = c
class e = [int] p
class f = (c : ct)
class g = c 1
class h = let open M in object end
let after = 0
(* expect: after *)
