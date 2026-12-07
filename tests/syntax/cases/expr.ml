(* Syntax cases. Let-bindings, parameters, binding operators, and the expressions that
   hide or end an item (manual: expr.html).
   The format is in tests/README.md, "Syntax cases". *)

(* case: let.rec *)
let rec f x = g x and g x = f x
(* expect: f g *)

(* case: let.and *)
let a = 1 and b = 2
(* expect: a b *)

(* case: let.params *)
let f x y = x + y
(* expect: f *)

(* case: let.return-type *)
let f x : int = x
(* expect: f *)

(* case: let.coercion *)
let f x :> [ `A | `B ] = x
(* expect: f *)

(* case: let.return-type-coercion *)
let f x : [ `A ] :> [ `A | `B ] = x
(* expect: f *)

(* case: parameter.unit *)
let f () = 1
(* expect: f *)

(* case: parameter.label *)
let f ~x = x
(* expect: f *)

(* case: parameter.label-paren *)
let f ~(x) = x
(* expect: f *)

(* case: parameter.label-typed *)
let f ~(x : int) = x
(* expect: f *)

(* case: parameter.label-pattern *)
let f ~x:(a, b) = a + b
(* expect: f *)

(* case: parameter.optional *)
let f ?x () = x
(* expect: f *)

(* case: parameter.optional-default *)
let f ?(x = 1) () = x
(* expect: f *)

(* case: parameter.optional-typed-default *)
let f ?(x : int = 1) () = x
(* expect: f *)

(* case: parameter.optional-pattern *)
let f ?x:y () = y
(* expect: f *)

(* case: parameter.optional-pattern-default *)
let f ?x:((a, b) = (1, 2)) () = a + b
(* expect: f *)

(* case: parameter.locally-abstract *)
let f (type t) (x : t) = x
(* expect: f *)

(* case: parameter.locally-abstract-many *)
let f (type a b) (x : a) (y : b) = x
(* expect: f *)

(* case: parameter.module *)
(* known: a `(module X : S)` parameter is not read, and starts a module definition *)
let f (module X : S with type t = int) = X.x
(* expect: f *)

(* case: items.separators-leading *)
;; ;; let x = 1
(* expect: x *)

(* case: items.expression *)
;; print_endline "a";;
let x = 1 ;; x + 1 ;; let y = 2
(* expect: x y *)

(* case: items.expression-let-open *)
let x = 1 ;; let open List in let z = length [] in ignore z ;; let y = 2
(* expect: x y *)

(* case: items.expression-let-module *)
(* known: the module of a `let module` item is read as a module of the file, with its values *)
let x = 1 ;; let module M = struct let z = 1 end in M.z ;; let y = 2
(* expect: x y *)

(* case: items.expression-let-exception *)
let x = 1 ;; let exception E in raise E ;; let y = 2
(* expect: x y *)

(* case: items.no-separators *)
let f x =
  match x with
  | _ -> 0
let g = 1
(* expect: f g *)

(* case: items.let-in-first-column *)
let f =
let y = 1 in
y
let g = 2
(* expect: f g *)

(* case: items.indented-item *)
  let a = 1
  let b = 2
(* expect: a b *)

(* case: expr.match *)
let f x = match x with
  | A -> 1
  | B -> let y = 2 in y
let g = 3
(* expect: f g *)

(* case: expr.function *)
let f = function A -> 1 | B -> 2
(* expect: f *)

(* case: expr.fun *)
let f = fun x -> fun y -> x
(* expect: f *)

(* case: expr.try *)
let x = try 1 with _ -> 2
(* expect: x *)

(* case: expr.let-in *)
let x = let a = 1 in let b = 2 in a + b
let y = 3
(* expect: x y *)

(* case: expr.let-in-and *)
let x = let a = 1 and b = 2 in a + b and y = 3
(* expect: x y *)

(* case: expr.let-rec-in *)
let x = let rec f n = if n = 0 then 0 else f (n - 1) in f 3
(* expect: x *)

(* case: expr.let-open *)
let x = let open List in length []
(* expect: x *)

(* case: expr.let-module *)
(* known: `let module M = struct ... end in` is read as a module of the file, with its values *)
let x = let module M = struct let z = 1 end in M.z
let y = 2
(* expect: x y *)

(* case: expr.let-exception *)
let x = let exception E in 1
(* expect: x *)

(* case: expr.local-open *)
let a = List.(length [])
let b = M.[ 1 ]
let c = M.[| 1 |]
let d = M.{ f = 1 }
(* expect: a b c d *)

(* case: expr.begin-end *)
let x = begin
let z = 1 in z
end
let y = 2
(* expect: x y *)

(* case: expr.sequence expr.if expr.while expr.for *)
let f () =
  for i = 1 to 2 do print_int i done;
  while false do () done;
  if true then () else ()
(* expect: f *)

(* case: expr.assert-lazy *)
let x = lazy (assert true)
(* expect: x *)

(* case: expr.record *)
let r = { f = 1; g = 2 }
let s = { r with f = 3 }
(* expect: r s *)

(* case: expr.field-assign *)
let f r = r.x <- 1; r.(0) <- 2; r.[0]
(* expect: f *)

(* case: expr.object *)
let o = object val x = 1 method m = x end
(* expect: o *)

(* case: expr.object-method-call *)
let m = o#m
(* expect: m *)

(* case: expr.new *)
let o = new c
(* expect: o *)

(* case: expr.first-class-module *)
(* known: `(module M : S)` in an expression is read as a module definition, which warns *)
let m = (module M : S)
(* expect: m *)

(* case: expr.coerce *)
let y = (x : t :> u)
(* expect: y *)

(* case: letop.define *)
let ( let* ) o f = Option.bind o f
let ( and* ) a b = (a, b)
(* expect: let* and* *)

(* case: letop.use *)
let x = let* a = Some 1 and* b = Some 2 in Some (a + b)
let y = 3
(* expect: x y *)

(* case: letop.pun *)
let x = let+ a and+ b in a + b
(* expect: x *)

(* case: expr.effect-handler *)
let run f = match f () with
  | effect Yield, k -> Effect.Deep.continue k ()
  | v -> v
(* expect: run *)

(* case: expr.constant expr.tuple expr.constructor expr.tag expr.cons expr.list expr.array expr.prefix expr.infix expr.field expr.paren *)
let x = (1, 'c', "s", 1.0, true, (), [], [||], Some 1, `A 2, 1 :: [2], [1; 2], [| 1 |], !r, -1, -.1., (1 + 2) * 3, r.f, r.M.f)
(* expect: x *)
