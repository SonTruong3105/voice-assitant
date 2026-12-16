import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "bench_generalization",
    _ROOT / "scripts" / "bench_generalization.py",
)
bench = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(bench)


def test_generator_covers_all_tools_and_is_deterministic():
    first = bench.generate_cases(seed=123, cases_per_tool=3)
    second = bench.generate_cases(seed=123, cases_per_tool=3)
    other_seed = bench.generate_cases(seed=456, cases_per_tool=3)

    assert first == second
    assert [case["prompt"] for case in first] != [case["prompt"] for case in other_seed]
    assert len({case["prompt"] for case in first}) == len(first)

    expected_tools = {
        case["expected_tool"]
        for case in first
        if case["expected_tool"] is not None
    }
    assert expected_tools == set(bench.TOOL_TEMPLATES)
    assert len(bench.TOOL_TEMPLATES) == 45
    assert len(expected_tools) == 45
    assert any(case["group"] == "chat" for case in first)

    multi_cases = [case for case in first if case["group"] == "multi_tool"]
    assert multi_cases
    assert all(
        isinstance(case.get("expected_tools"), list)
        and 2 <= len(case["expected_tools"]) <= 3
        for case in multi_cases
    )
    assert len(bench.MULTI_TOOL_TEMPLATES) >= 6
