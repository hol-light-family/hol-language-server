(* Syntax cases. Names, type expressions and patterns (manual: names.html, types.html,
   patterns.html).
   The format is in tests/README.md, "Syntax cases". *)

(* case: patterns.var *)
let x = 1
(* expect: x *)

(* case: patterns.any *)
let _ = 1
let y = 2
(* expect: y *)

(* case: patterns.unit *)
let () = ()
let y = 2
(* expect: y *)

(* case: patterns.constant *)
(* known: a constant pattern warns *)
let 1 = 1
let y = 2
(* expect: y *)

(* case: patterns.char-range *)
(* known: a character range pattern warns *)
let 'a' .. 'z' = 'b'
let y = 2
(* expect: y *)

(* case: patterns.alias *)
(* known: the name after `as` is not recorded *)
let (a, b) as p = (1, 2)
(* expect: a b p *)

(* case: patterns.paren *)
let (x) = 1
(* expect: x *)

(* case: patterns.constraint *)
let (x : int) = 1
(* expect: x *)

(* case: patterns.or *)
(* known: a backquote opens a HOL term, so the or-pattern of tags is not read *)
let (`A x | `B x) = `A 1
(* expect: x *)

(* case: patterns.constructor *)
(* known: HOL Light names values in capitals (`let MY_TAC (asl, w) = ...`), so a constructor pattern is read as a function named by the constructor *)
let Some x = Some 1
(* expect: x *)

(* case: patterns.constructor-qualified *)
(* known: HOL Light names values in capitals, so a constructor pattern is read as a function named by the constructor *)
let M.C z = M.C 1
(* expect: z *)

(* case: patterns.constructor-tuple *)
(* known: HOL Light names values in capitals, so a constructor pattern is read as a function named by the constructor *)
let Some (a, b) = Some (1, 2)
(* expect: a b *)

(* case: patterns.constructor-type +hol *)
(* known: `C (type a) (x : a)` is not read; HOL Light reads it as a function `C` *)
let C (type a) (x : a) = c
(* expect: C *)

(* case: patterns.tag *)
(* known: a backquote opens a HOL term, so a polymorphic variant tag is not read *)
let `A x = `A 1
(* expect: x *)

(* case: patterns.typeconstr *)
(* known: `#t` patterns are not read *)
let (#t as v) = `A
(* expect: v *)

(* case: patterns.tuple *)
let a, b, c = 1, 2, 3
(* expect: a b c *)

(* case: patterns.record *)
let { f; g = h } = r
(* expect: f h *)

(* case: patterns.record-wildcard *)
let { f; _ } = r
(* expect: f *)

(* case: patterns.record-typed *)
let { f : int; g } = r
(* expect: f g *)

(* case: patterns.record-qualified *)
let { M.f = x; _ } = r
(* expect: x *)

(* case: patterns.list *)
let [a; b] = [1; 2]
(* expect: a b *)

(* case: patterns.list-trailing *)
let [a;] = [1]
(* expect: a *)

(* case: patterns.cons *)
let a :: rest = [1]
(* expect: a rest *)

(* case: patterns.array *)
let [| a; b |] = [| 1; 2 |]
(* expect: a b *)

(* case: patterns.lazy *)
(* known: `lazy` is read as the name *)
let lazy x = lazy 1
(* expect: x *)

(* case: patterns.local-open *)
(* known: `M.(p)` is read as a name `M.` *)
let M.(C w) = M.(C 1)
(* expect: w *)

(* case: patterns.local-open-list *)
(* known: `M.[p]` is read as a name `M.` *)
let M.[w] = [1]
(* expect: w *)

(* case: patterns.labeled-tuple *)
(* known: labeled tuple patterns `~x, ~y` are not read *)
let ~x, ~y = ~x:1, ~y:2
(* expect: x y *)

(* case: patterns.module *)
(* known: a `(module X : S)` parameter is not read, and starts a module definition *)
let f (module X : S) = X.x
(* expect: f *)

(* case: patterns.exception *)
let f g = match g () with exception Not_found -> 0 | v -> v
(* expect: f *)

(* case: patterns.effect *)
let f g = match g () with effect (E n), k -> continue k n | v -> v
(* expect: f *)

(* case: names.value-path *)
let x = List.length []
let y = Stdlib.( + ) 1 2
(* expect: x y *)

(* case: types.var types.arrow *)
let f : 'a -> 'a = fun x -> x
(* expect: f *)

(* case: types.any *)
let x : _ list = []
(* expect: x *)

(* case: types.arrow-labeled *)
let f : x:int -> ?y:int -> unit -> int = fun ~x ?(y = 0) () -> x + y
(* expect: f *)

(* case: types.tuple *)
let p : int * string = (1, "a")
(* expect: p *)

(* case: types.constr-app *)
let l : (int, string) Hashtbl.t = Hashtbl.create 1
(* expect: l *)

(* case: types.extended-path names.extended-module-path *)
let s : Set.Make(String).t = S.empty
(* expect: s *)

(* case: types.alias *)
(* known: `as 'a` in a type is not read *)
let f : ('a -> 'a as 'b) = fun x -> x
(* expect: f *)

(* case: types.poly-variant *)
(* known: a backquote opens a HOL term, so a polymorphic variant tag hides the code up to the next backquote *)
let v : [ `A | `B of int ] = `A
let w : [> `A ] = `A
let u : [< `A | `B > `A ] = `A
(* expect: v w u *)

(* case: types.object *)
let m : < m : int; .. > -> int = fun o -> o#m
(* expect: m *)

(* case: types.class *)
let f : #c -> unit = fun _ -> ()
(* expect: f *)

(* case: types.poly let.poly *)
let id : 'a. 'a -> 'a = fun x -> x
(* expect: id *)

(* case: types.locally-abstract *)
let f : type a. a list -> int = fun l -> List.length l
(* expect: f *)

(* case: types.package *)
(* known: `(module S)` in a type is read as a module definition, which warns *)
let m : (module S) option = None
(* expect: m *)

(* case: types.paren *)
let f : (int -> int) list = []
(* expect: f *)
