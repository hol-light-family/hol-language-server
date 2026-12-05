(* What the parser should find in a file, read by the OCaml compiler's own
   parser. Run as a script:

     ocaml -I +compiler-libs ocamlcommon.cma tests/syntax/ocaml_oracle.ml [-pp COMMAND] FILE...

   With `-pp`, each file goes through the preprocessor COMMAND first. For
   HOL Light sources that is HOL Light's camlp5 with pa_j, the output of
   `hol.sh -pp`.

   For each FILE it prints `file FILE`, then one line per item in source
   order, or `error MESSAGE` when OCaml rejects the file:

     definition M.x   a value bound by a structure-level `let`
     module M.N       a module whose body is a `struct`
     open M           `open` of a module path
     include M        `include` of a module path
     load x.ml        `needs`, `loads` or `loadt` applied to a string

   The values of `include struct ... end` and `open struct ... end` belong to
   the enclosing module. Extension nodes ([%%ext ...], let%ext) are skipped:
   their meaning is up to a preprocessor.

   Written against the syntax tree (Parsetree) of OCaml 5.5, which changes
   between releases. It does not compile on 5.2 or 4.14: the `pconst_desc`
   record below is new in 5.3. A later release may break it as well;
   `MINIMUM_OCAML` in ocaml_oracle.py is the version the tests require. *)

open Parsetree

let items : (int * string) list ref = ref []

let emit loc line = items := (loc.Location.loc_start.Lexing.pos_cnum, line) :: !items

let qualify prefix name = if prefix = "" then name else prefix ^ "." ^ name

(* The variables a pattern binds, in source order. An or-pattern binds the
   same names in each branch; the first occurrence is kept. *)
let pattern_vars pat =
  let found = ref [] in
  let super = Ast_iterator.default_iterator in
  let pat_iter self p =
    (match p.ppat_desc with
     | Ppat_var name | Ppat_alias (_, name) -> found := (name.loc, name.txt) :: !found
     | _ -> ());
    match p.ppat_desc with
    | Ppat_extension _ -> ()
    | _ -> super.pat self p
  in
  let iter = { super with pat = pat_iter } in
  iter.pat iter pat;
  let start (loc, _) = loc.Location.loc_start.Lexing.pos_cnum in
  let sorted = List.sort (fun a b -> compare (start a) (start b)) !found in
  let seen = Hashtbl.create 8 in
  List.filter
    (fun (_, name) ->
      let fresh = not (Hashtbl.mem seen name) in
      Hashtbl.replace seen name ();
      fresh)
    sorted

let rec struct_body mexpr =
  match mexpr.pmod_desc with
  | Pmod_structure items -> Some items
  | Pmod_functor (_, body) | Pmod_constraint (body, _) -> struct_body body
  | _ -> None

let longident lid = String.concat "." (Longident.flatten lid)

let rec structure prefix items = List.iter (structure_item prefix) items

and structure_item prefix item =
  match item.pstr_desc with
  | Pstr_value (_, bindings) ->
      List.iter
        (fun vb ->
          List.iter
            (fun (loc, name) -> emit loc ("definition " ^ qualify prefix name))
            (pattern_vars vb.pvb_pat))
        bindings
  | Pstr_module mb -> module_binding prefix mb
  | Pstr_recmodule mbs -> List.iter (module_binding prefix) mbs
  | Pstr_open { popen_expr = { pmod_desc = Pmod_ident lid; _ }; _ } ->
      emit item.pstr_loc ("open " ^ longident lid.txt)
  | Pstr_include { pincl_mod = { pmod_desc = Pmod_ident lid; _ }; _ } ->
      emit item.pstr_loc ("include " ^ longident lid.txt)
  | Pstr_open { popen_expr = { pmod_desc = Pmod_structure items; _ }; _ }
  | Pstr_include { pincl_mod = { pmod_desc = Pmod_structure items; _ }; _ } ->
      structure prefix items
  | Pstr_eval
      ( {
          pexp_desc =
            Pexp_apply
              ( { pexp_desc = Pexp_ident { txt = Longident.Lident ("needs" | "loads" | "loadt"); _ }; _ },
                [ (Asttypes.Nolabel, { pexp_desc = Pexp_constant { pconst_desc = Pconst_string (file, _, _); _ }; _ }) ] );
          _;
        },
        _ ) ->
      emit item.pstr_loc ("load " ^ file)
  | _ -> ()

and module_binding prefix mb =
  match (mb.pmb_name.txt, struct_body mb.pmb_expr) with
  | Some name, Some items ->
      let full = qualify prefix name in
      emit mb.pmb_name.loc ("module " ^ full);
      structure full items
  | _ -> ()

let file path =
  (* Flushed, so that if OCaml dies on this file, the caller sees which one. *)
  print_string ("file " ^ path ^ "\n");
  flush stdout;
  items := [];
  (match Pparse.parse_implementation ~tool_name:"ocaml_oracle" path with
   | ast ->
       structure "" ast;
       List.iter
         (fun (_, line) -> print_string (line ^ "\n"))
         (List.stable_sort (fun (a, _) (b, _) -> compare a b) (List.rev !items))
   | exception exn ->
       let message =
         match Location.error_of_exn exn with
         | Some (`Ok report) -> Format.asprintf "%a" Location.print_report report
         | _ -> Printexc.to_string exn
       in
       print_string ("error " ^ String.concat " " (String.split_on_char '\n' (String.trim message)) ^ "\n"));
  flush stdout

let () =
  let first =
    if Array.length Sys.argv > 2 && Sys.argv.(1) = "-pp" then begin
      Clflags.preprocessor := Some Sys.argv.(2);
      3
    end
    else 1
  in
  for i = first to Array.length Sys.argv - 1 do
    file Sys.argv.(i)
  done
