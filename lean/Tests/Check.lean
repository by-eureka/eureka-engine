import EurekaEngine.Check

open Lean EurekaEngine

namespace Tests

def checkOptions : IO Unit := do
  let args := Json.mkObj [
    ("verbosity", toJson 2),
    ("delab_options", Json.mkObj [("pp.explicit", toJson false)]),
    ("global_options", Json.mkObj [("maxRecDepth", toJson 512)]),
    ("run_env_linters", toJson true), ("ignore_imports", toJson false)]
  let .ok configured ← (CommonArgs.parse args).run | throw <| IO.userError "valid check options rejected"
  let cfg := configured.toConfig none
  unless cfg.runEnvLinters && !cfg.ignoreImports && maxRecDepth.get cfg.globalOptions == 512 do
    throw <| IO.userError "check did not pass frontend options through"
  let .ok defaults ← (CommonArgs.parse (Json.mkObj [])).run | throw <| IO.userError "missing defaults"
  unless defaults.timeoutSeconds == 120 && defaults.ignoreImports && !defaults.runEnvLinters do
    throw <| IO.userError "default check settings changed"
  for (verbosity, binders, fullNames) in [(0, false, false), (1, true, false), (2, true, true)] do
    let opts := ({ defaults with verbosity } : CommonArgs).ppOptions
    unless opts.getBool `pp.funBinderTypes false == binders && opts.getBool `pp.fullNames false == fullNames do
      throw <| IO.userError s!"incorrect pretty-printer preset at verbosity {verbosity}"
  unless !(configured.ppOptions.getBool `pp.explicit true) && configured.ppOptions.getBool `pp.fullNames false do
    throw <| IO.userError "explicit printer override must take precedence over verbosity"

def deadlines : IO Unit := do
  for (seconds, expected) in [(120.0, "120.0"), (2.5, "2.5"), (0.007, "0.007"),
      (0.0704, "0.07"), (0.0001, "0.0"), (1.9999, "2.0"), (9.9994, "9.999")] do
    let actual := formatSeconds seconds
    unless actual == expected do
      throw <| IO.userError s!"timeout {seconds}: expected {expected}, got {actual}"
end Tests
