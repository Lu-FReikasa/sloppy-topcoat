"""Functions bound to saved programs (D115, X3).

A *function* is the name of the built-in program the hub runs for it (``research_report`` for a
thorough research, ``issue_check`` for the check of an issue, ...). The admin may bind a function
to a saved copy; the callers then run the copy, and the hub finishes its result as it finishes the
built-in's (the post-processing belongs to the function, not to the program's name). Without a
binding, or when the bound copy no longer fits, the built-in runs.

A copy *fits* a function when it takes the same inputs (names and types) and still writes the
text variable the hub reads from it (``draft``). Rights do not change with a binding: the copy runs
for the same person, under the same ceiling, picks and pool, and whatever it proposes goes through
the same click (D15, D83).
"""

from typing import Any

from topcoat_hub.blocks import builtin
from topcoat_hub.blocks import program as prog

BINDINGS_KEY = "program_bindings"  # hub_settings: {function: saved program name}
CUSTOM_KEY = "block_programs"  # hub_settings: {name: program} (the saved programs)
# the functions an admin may bind (X3: the research report and the issue programs whose
# result is one text); issue_fix and issue_steps follow with the output schemas of X2 step 2
BINDABLE = ("research_report", "issue_check", "issue_investigate", "issue_plan")
RESULT = "draft"  # the variable the hub reads from every bindable function's run
RESULT_TYPE = "text"


def check_fits(function: str, program: dict[str, Any]) -> None:
    """Raise :class:`prog.ProgramError` naming why ``program`` cannot stand in for ``function``."""
    if function not in BINDABLE:
        raise prog.ProgramError(f"{function!r} cannot be bound; these can: {', '.join(BINDABLE)}")
    shipped = builtin.PROGRAMS[function]
    variables = prog.variables(program)  # raises when the program is not valid
    if dict(program.get("inputs") or {}) != dict(shipped["inputs"]):
        wanted = ", ".join(f"{k}: {v}" for k, v in shipped["inputs"].items())
        raise prog.ProgramError(f"{function} takes exactly these inputs: {wanted}")
    if variables.get(RESULT) != RESULT_TYPE:
        raise prog.ProgramError(
            f"{function} must write its result to the {RESULT_TYPE} variable {RESULT!r}"
        )


def resolve(function: str, bindings: Any, saved: Any) -> tuple[dict[str, Any], str | None]:
    """The program to run for ``function`` and, when a binding could not be used, why.

    ``bindings`` and ``saved`` are the stored hub settings (anything else counts as none)."""
    shipped = builtin.PROGRAMS[function]
    name = bindings.get(function) if isinstance(bindings, dict) else None
    if function not in BINDABLE or not isinstance(name, str):
        return shipped, None
    program = saved.get(name) if isinstance(saved, dict) else None
    if not isinstance(program, dict):
        return shipped, f"the bound program {name!r} is gone; the built-in ran"
    try:
        check_fits(function, program)
    except prog.ProgramError as exc:
        return shipped, f"the bound program {name!r} does not fit ({exc}); the built-in ran"
    return prog.validate(program), None


def bound_to(name: str, bindings: Any) -> list[str]:
    """The functions that a saved program serves."""
    if not isinstance(bindings, dict):
        return []
    return [f for f, n in bindings.items() if n == name and f in BINDABLE]
