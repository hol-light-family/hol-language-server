(* Uses base.ml, which only extra_dependencies.json loads before it. *)

let middle_value = base_value + 1;;
(* goto: = base_value +2 => base_value = 1 @extra_dependencies/base.ml *)
