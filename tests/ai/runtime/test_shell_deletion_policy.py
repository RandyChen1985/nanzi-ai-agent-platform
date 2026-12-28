"""Shell 删除护栏的误报与真实删除行为回归测试。"""

import pytest

from app.services.ai.runtime.shell_deletion_policy import assess_shell_deletion


pytestmark = pytest.mark.no_infrastructure


WEATHER_HEREDOC_COMMAND = """curl -s https://www.weather.com.cn/weather/101010100.shtml | python3 - <<'PY'
# Find weather description
value = 1 if True else 2
print(value)
PY"""


def test_python_heredoc_weather_command_does_not_trigger_deletion_confirmation(tmp_path):
    decision = assess_shell_deletion(WEATHER_HEREDOC_COMMAND, cwd=tmp_path)

    assert decision.action == "pass"


def test_python_delete_call_still_requires_confirmation(tmp_path):
    command = """python3 - <<'PY'
import os
os.remove('report.txt')
PY"""

    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "ask"


def test_python_subprocess_delete_of_protected_root_remains_denied(tmp_path):
    command = """python3 - <<'PY'
import subprocess
subprocess.run(['rm', '-rf', '/'])
PY"""

    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "deny"


def test_shell_delete_of_protected_root_remains_denied(tmp_path):
    decision = assess_shell_deletion("rm -rf /", cwd=tmp_path)

    assert decision.action == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "rm -f /tmp/report-for-today.tmp",
        "rm -f /tmp/use-case-1.csv",
        'rm -f /tmp/a.tmp && echo "cleaned for today"',
        'rm -f "/tmp/日报(1).xlsx"',
        "rm -f '/tmp/a.tmp' && echo '$(not_a_cmd)'",
        'python3 -c "from pathlib import Path; Path(\'/tmp/a.tmp\').unlink()"',
        'python3 -c "import pathlib; pathlib.Path(\'/tmp/a.tmp\').rmdir()"',
        'python3 -u -c "import os; os.remove(path=\'/tmp/a.tmp\')"',
    ],
)
def test_safe_static_deletes_are_not_false_positive_unanalyzable(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is True


@pytest.mark.parametrize(
    "command",
    [
        "echo '$(rm -rf /)'",
        "find ./sub -exec ls -la {} +",
        "echo a | xargs ls",
        'eval "echo hello"',
        'bash -lc "echo $HOME"',
    ],
)
def test_non_deletion_commands_pass(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "pass"


@pytest.mark.parametrize(
    "command",
    [
        "if true; then rm -rf /; fi",
        "if rm -rf /; then echo ok; fi",
        "for x in a; do rm -rf /; done",
        'echo "$(rm -rf /)"',
        'echo "`rm -rf /`"',
        "rm -rf /*/",
        "rm -rf /et*",
        "rm -rf /[e]tc",
        "rm -rf /{etc,var}",
        "rm -rf /tmp/*",
        "find / -exec rm -rf {} +",
        r"find /etc -exec rm -f {} \;",
        "echo a | xargs rm -rf /",
        'bash -lc "rm -rf /"',
        'python3 -c "from pathlib import Path; Path(\'/\').rmdir()"',
        'python3 -c "import os as x; x.system(\'rm -rf /\')"',
        'python3 -c "from os import system; system(\'rm -rf /\')"',
        'python3 -c "from subprocess import run; run([\'rm\', \'-rf\', \'/\'])"',
        'python3 -B -u -c "from shutil import rmtree; rmtree(path=\'/etc\')"',
    ],
)
def test_protected_root_deletions_never_downgrade_from_deny(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /tmp/job_*.tmp",
        "rm -rf ./sub/{a,b}.tmp",
        "find ./sub -exec rm -f {} +",
        r"find ./sub -execdir rm -f {} \;",
        r"find ./sub -ok rm -f {} \;",
        "find ./sub | xargs rm -rf",
        "echo a | xargs -I{} rm -f {}",
        'eval "rm -rf $DIR"',
        'eval "$CMD"',
        'bash -lc "$CMD"',
        'sh -c "$CMD"',
        'python3 -c "subprocess.run(broken("',
    ],
)
def test_dynamic_or_indeterminate_deletions_marked_unanalyzable(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is False
