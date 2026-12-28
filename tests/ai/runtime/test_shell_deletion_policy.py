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


def test_non_executed_heredoc_body_is_not_parsed_as_shell_command(tmp_path):
    command = "cat <<'EOF'\nrm -rf /\nEOF"

    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "pass"


@pytest.mark.parametrize(
    "command",
    [
        "bash -c 'cat' <<'EOF'\nrm -rf /\nEOF",
        "python3 -c 'print(1)' <<'EOF'\nrm -rf /\nEOF",
        "bash script.sh <<'EOF'\nrm -rf /\nEOF",
    ],
)
def test_heredoc_fed_as_stdin_data_is_not_analyzed_as_code(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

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


@pytest.mark.parametrize(
    "command",
    [
        "cd /; rm -rf etc",
        "cd / && rm -rf usr",
        'bash -c "cd /; rm -rf etc"',
        "cd /; find etc -delete",
    ],
)
def test_directory_change_cannot_bypass_protected_root_detection(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "echo ok\nrm -rf /",
        "echo ok\ncd /tmp\nrm -rf /",
        "echo ok # comment\nrm -rf /",
        "echo foo#bar; rm -rf /",
        "echo $((1<<2))\nrm -rf /",
        "(( n = 1 << 2 ))\nrm -rf /",
        "nohup rm -rf /",
        "time rm -rf /",
        "timeout 5 rm -rf /",
        "nice -n 5 rm -rf /",
        "setsid rm -rf /",
        "watch -n1 rm -rf /tmp",
        'builtin eval "rm -rf /"',
        "{ rm -rf /; }",
        "env -i rm -rf /",
        "env -C / rm -rf etc",
        "sudo -D / rm -rf etc",
    ],
)
def test_newlines_wrappers_and_groups_cannot_hide_deletion(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "A=r; B=m; $A$B -rf /",
        "/bin/$(printf rm) -rf /",
        "$(printf rm) -rf /",
    ],
)
def test_dynamic_top_level_command_head_is_unanalyzable(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is False


@pytest.mark.parametrize(
    "command,expected_action",
    [
        ("sh <<'EOF'\nrm -rf /\nEOF", "deny"),
        ("bash <<'EOF'\nrm -rf /\nEOF", "deny"),
        ("echo 'import os; os.remove(\"/etc/passwd\")' | python3", "ask"),
        ("printf 'rm -rf /' | sh", "ask"),
        ("python3 <<< 'import os; os.remove(\"/etc/passwd\")'", "ask"),
    ],
)
def test_interpreter_stdin_and_shell_heredoc_are_not_ignored(
    tmp_path, command, expected_action
):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == expected_action
    if expected_action == "ask":
        assert decision.analyzable is False


def test_quoted_heredoc_like_text_cannot_hide_following_shell_command(tmp_path):
    command = 'echo "foo; python3 <<\'PY\'\n"; rm -rf /\nPY'

    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "deny"


def test_symlink_created_in_same_command_marks_following_glob_delete_unanalyzable(tmp_path):
    decision = assess_shell_deletion("ln -s /etc pwn; rm -rf pwn/*", cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is False


@pytest.mark.parametrize(
    "command",
    [
        "FOO=remove; echo hi",
        "MSG=rm; echo hi",
        "FOO=bar; echo \"rm\"",
    ],
)
def test_assignment_only_segment_does_not_trigger_fake_programmatic_delete(
    tmp_path, command
):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "pass"


def test_assignment_before_static_delete_stays_analyzable(tmp_path):
    decision = assess_shell_deletion("FOO=bar; rm -rf ./tmp/foo", cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is True


@pytest.mark.parametrize(
    "command",
    [
        "echo hi # comment\npython3 <<'PY'\nimport os\nos.remove('/x')\nPY",
        "echo hi \\\n; python3 - <<'PY'\nimport os\nos.remove('/x')\nPY",
        "cat <<EOF # comment\ndata\nEOF\npython3 <<'PY'\nimport os\nos.remove('/x')\nPY",
    ],
)
def test_comment_and_line_continuation_do_not_hide_python_heredoc(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is True


def test_comment_before_heredoc_does_not_parse_data_as_shell_command(tmp_path):
    command = "echo hi # comment\ncat <<EOF\nrm -rf /\nEOF"

    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "pass"


@pytest.mark.parametrize(
    "command",
    [
        "cat <<EOF\n$(rm -rf /)\nEOF",
        "cat <<EOF\n`rm -rf /`\nEOF",
        "cat <<EOF\n'$(rm -rf /)'\nEOF",
        'python3 - <<EOF\nprint("$(rm -rf /)")\nEOF',
    ],
)
def test_unquoted_heredoc_command_substitution_is_analyzed(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "cat <<'EOF'\n$(rm -rf /)\nEOF",
        'cat <<"EOF"\n$(rm -rf /)\nEOF',
        "cat <<\\EOF\n$(rm -rf /)\nEOF",
        "python3 - <<'PY'\nprint(\"$(rm -rf /)\")\nPY",
    ],
)
def test_quoted_heredoc_delimiters_disable_command_expansion(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "pass"


def test_special_tilde_directory_is_not_resolved_as_literal_path():
    cwd = "/app/data/agent_workspaces/u/hash"

    protected = assess_shell_deletion(
        "cd ~+; rm -rf ../../../../../etc",
        cwd=cwd,
    )
    ambiguous = assess_shell_deletion(
        "cd ~+; rm -rf ./scratch",
        cwd=cwd,
    )
    oldpwd = assess_shell_deletion(
        "cd ~-; rm -rf ./scratch",
        cwd=cwd,
    )

    assert protected.action == "deny"
    assert ambiguous.action == "ask"
    assert ambiguous.analyzable is False
    assert oldpwd.action == "ask"
    assert oldpwd.analyzable is False


@pytest.mark.parametrize(
    "command,expected_action",
    [
        ("ruby -e 'FileUtils.rm_rf(\"/etc\")'", "deny"),
        ("php -r 'unlink(\"/etc/passwd\")'", "ask"),
        ("lua -e 'os.remove(\"/etc/passwd\")'", "ask"),
    ],
)
def test_programmatic_delete_interpreters_are_not_ignored(
    tmp_path, command, expected_action
):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == expected_action
    if expected_action == "ask":
        assert decision.analyzable is False


@pytest.mark.parametrize(
    "command",
    [
        "source <(echo 'rm -rf /')",
        ". <(echo 'rm -rf /')",
    ],
)
def test_source_from_process_substitution_is_unanalyzable(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is False


@pytest.mark.parametrize(
    "command",
    [
        "chrt -f 10 rm -rf /",
        "taskset -c 0 rm -rf /",
        "su -c 'rm -rf /'",
        "runuser -u root -- rm -rf /",
    ],
)
def test_scheduler_and_user_switch_wrappers_cannot_hide_deletion(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "deny"
