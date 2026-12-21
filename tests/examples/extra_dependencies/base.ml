(* Loaded before middle.ml by extra_dependencies.json, not by a `needs`. *)

module Base = struct
  let base_value = 1;;
end;;

open Base;;

let BASE_DEF = new_definition `base_const = 1`;;
