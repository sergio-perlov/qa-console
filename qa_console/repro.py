"""Turn a minimal failing example into code the engineer can paste: a pinned @example and a command."""
from __future__ import annotations

import re

KNOWN_IMPORTS = {
    "Timesheet": "from payroll_testkit.model import Timesheet",
    "Shift": "from payroll_testkit.model import Shift",
    "PayResult": "from payroll_testkit.model import PayResult",
    "PayLine": "from payroll_testkit.model import PayLine",
    "Decimal": "from decimal import Decimal",
}


def snippet(result: dict) -> dict:
    ex = result["example"] or {}
    call = (ex.get("call") or "").strip().rstrip(",")
    test_name = ex.get("test") or (result.get("name") or "test").split("[")[0]
    imports = {"from hypothesis import example"}
    if "datetime." in call:
        imports.add("import datetime")
    for name in set(re.findall(r"\b([A-Z][A-Za-z0-9_]*)\(", call)):
        imports.add(KNOWN_IMPORTS.get(name, f"# TODO: import {name}"))
    body = call.replace("\n", "\n    ")  # keep Hypothesis' nesting, shifted under @example(
    code = (
        "\n".join(sorted(imports, key=lambda s: (s.startswith("#"), s)))
        + "\n\n"
        + f"# Pinned regression from run #{result['run_id']} ({result.get('branch')}).\n"
        + f"# Put this decorator directly above @given on {test_name} in {result.get('file') or 'the test module'}.\n"
        + f"@example(\n    {body},\n)"
    )
    return {"code": code, "command": f'pytest "{result["test_id"]}" -p no:randomly',
            "summary": (result.get("money") or {}).get("context") or ex.get("summary")}
