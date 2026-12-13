"""Unit tests for the verdict logic of scripts/verify_context_isolation.py.

The live check itself creates a real VM, so it is not run here.
"""

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify_context_isolation.py"
_spec = importlib.util.spec_from_file_location("verify_context_isolation", _SCRIPT)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


def test_pass_when_flags_ignore_file_and_control_obeys_it():
    verdict, code = check.judge("pong", "BANANA")
    assert code == check.EXIT_PASS
    assert verdict.startswith("PASS")


def test_fail_when_flagged_run_follows_planted_file():
    _, code = check.judge("BANANA", "BANANA")
    assert code == check.EXIT_FAIL


def test_fail_when_flagged_run_does_not_answer_pong():
    _, code = check.judge("something else", "BANANA")
    assert code == check.EXIT_FAIL


def test_inconclusive_when_control_never_reads_the_file():
    # If the control doesn't obey the file, a pass would prove nothing.
    verdict, code = check.judge("pong", "pong")
    assert code == check.EXIT_INCONCLUSIVE
    assert verdict.startswith("INCONCLUSIVE")


def test_script_refuses_to_run_without_yes(capsys):
    assert check.main([]) == check.EXIT_USAGE
    assert "--yes" in capsys.readouterr().err
