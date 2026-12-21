(* HOL types made in the project, and used in the types of terms.
   Checked: in a type of a term, after a colon or in a whole type quotation,
   Go to Definition and hover on a name go to the command making the type:
   new_type, new_type_definition, define_type (which makes several, split
   at semicolons), define_auto_record_type and new_type_abbrev. A name no
   type has is a type variable, and goes nowhere. A constant named like a
   type is found outside types only. After an operand, a name is a type
   constructor only if it names a type that takes arguments, or may
   (new_type_definition does not say), as in HOL Light: otherwise, as for
   an abbreviation, it is a variable. In brackets the operand is the same.
   Completion in a type offers types, also while a type constructor is
   being written. *)

new_type("nat",0);;
new_type ("tree", 1);;

let point_tybij = new_type_definition "point" ("mk_point","dest_point") POINT_EXISTS;;

let shape_INDUCT, shape_RECURSION = define_type
  "shape = Circle point nat | Poly (point tree);
   colour = Red | Green";;

new_type_abbrev("segment",`:point#point`);;

let box_INDUCT, box_RECURSION = define_type "box = Box A nat";;

let machine_INDUCT, machine_RECURSION, machine_COMPONENTS = define_auto_record_type
  "machine = { pc: nat;          // the program counter
               trace: nat tree   // Observable events
             }";;

let point = new_definition `point (x:nat) = x`;;

let USES = `!p:point c:colour. Circle p n = Circle p n`;;

(* goto: p:point +2 => point" ( *)
(* goto: c:colour +2 => colour = Red *)
(* hover: c:colour +2 =>
Type `colour`
```
define_type "colour = Red | Green"
``` *)
(* hover: p:point +2 =>
Type `point`
```
new_type_definition "point" ...
``` *)

let MACHINES = `!s:machine. !r:nat machine. T`;;

(* goto: s:machine +2 => machine = { *)
(* goto: r:nat machine +6 => nowhere *)

let TREES = `!t:nat tree u:(N)tree v:N tree. T`;;

(* goto: t:nat tree +2 => nat",0 *)
(* goto: t:nat tree +6 => tree", 1 *)
(* goto: u:(N)tree +3 => nowhere *)
(* goto: u:(N)tree +5 => tree", 1 *)
(* goto: v:N tree +4 => tree", 1 *)
(* hover: t:nat tree +2 =>
Type `nat`
```
new_type("nat",0)
``` *)

let QUOTED = `:segment->bool`;;
let FUNCTIONS = `(f:A->nat) a = n`;;

(* goto: :segment +1 => segment",` *)
(* hover: :segment +1 =>
Type `segment`
```
new_type_abbrev("segment",`:point#point`)
``` *)
(* goto: f:A +2 => nowhere *)
(* goto: A->nat +3 => nat",0 *)

let CONSTANT = `point 1 = 1 /\ !y:nat z. z = y`;;

let VARIABLES = `!x:nat nat. !y:A segment. !z:nat shape. !w:nat box. nat = x`;;

(* goto: x:nat nat +6 => nowhere *)
(* hover: x:nat nat +6 => none *)
(* goto: y:A segment +4 => nowhere *)
(* goto: z:nat shape +6 => nowhere *)
(* goto: w:nat box +6 => box = Box *)
(* goto: point 1 => point (x:nat) = x *)
(* goto: y:nat z +6 => nowhere *)
(* complete: p:po => point:type *)
(* complete: c:col => colour:type *)

let PARTIAL = `LENGTH (l:nat tr) = 0 /\ !m:nat tr. T`;;

(* complete: (l:nat tr => tree:type *)
(* complete: !m:nat tr => tree:type *)
(* complete: = new_definition `poi => point:constant *)
