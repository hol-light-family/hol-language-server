(* Loaded after middle.ml, which is loaded after base.ml: both are seen,
   and the module base.ml opens stays open. *)

let top_value = middle_value + base_value;;
(* goto: = middle_value +2 => middle_value = @extra_dependencies/middle.ml *)
(* goto: + base_value +2 => base_value = 1 @extra_dependencies/base.ml *)

let TOP = `base_const = 1`;;
(* goto: `base_const +1 => base_const = 1 @extra_dependencies/base.ml *)
