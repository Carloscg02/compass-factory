"""The renewal of the token of the server: what it accepts, what it tries and what it changes."""

import importlib.util
from pathlib import Path
from subprocess import CompletedProcess

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/renew_github_token.py"
spec = importlib.util.spec_from_file_location("renew_github_token", SCRIPT)
renew = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renew)

SHA = "a" * 40


@pytest.fixture
def home(tmp_path):
    (tmp_path / "kband/releases" / SHA).mkdir(parents=True)
    (tmp_path / "kband/current").symlink_to(tmp_path / "kband/releases" / SHA)
    (tmp_path / "repos/tienda").mkdir(parents=True)
    return tmp_path


def github(**refused):
    """A server where everything works, except what is refused."""

    def run(*cmd, cwd=None):
        line = " ".join(cmd)
        for part, error in refused.items():
            if part.replace("_", " ") in line:
                return CompletedProcess(cmd, 1, "", error)
        if "get-url" in line:
            return CompletedProcess(cmd, 0, "https://github.com/ana/tienda.git\n", "")
        if "/pulls" in line:
            return CompletedProcess(cmd, 1, "", "gh: Validation Failed (HTTP 422)")
        if "/runs?" in line:
            return CompletedProcess(cmd, 0, '{"workflow_runs": [{"id": 7}]}', "")
        header = "Github-Authentication-Token-Expiration: 2027-01-30 13:13:00 UTC\n"
        return CompletedProcess(cmd, 0, header, "")

    return run


def failed(run, home):
    return [what for what, good, _ in renew.try_token(run, home) if not good]


def test_a_good_token_passes_and_says_when_it_expires(home):
    tried = list(renew.try_token(github(), home))
    assert all(good for _, good, _ in tried)
    assert "caduca el 2027-01-30 13:13:00 UTC" in [what for what, _, _ in tried]
    assert "tienda: puede abrir PR" in [what for what, _, _ in tried]


def test_a_dead_token_stops_at_once(home):
    tried = list(renew.try_token(github(user="gh: Bad credentials (HTTP 401)"), home))
    assert [(what, good) for what, good, _ in tried] == [("GitHub reconoce el token", False)]


@pytest.mark.parametrize(
    ("refused", "what"),
    [
        ({"run_download": "HTTP 403"}, "descarga el paquete de la entrega"),
        ({"git_push": "403"}, "tienda: puede subir ramas"),
        ({"pulls": "Resource not accessible (HTTP 403)"}, "tienda: puede abrir PR"),
    ],
)
def test_each_missing_permission_is_named(home, refused, what):
    assert failed(github(**refused), home) == [what]


def test_only_the_line_of_the_token_changes(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\nGH_TOKEN=old\nMY_GH_TOKEN=other\n")
    renew.replace_token(env, "new")
    assert env.read_text() == "A=1\nGH_TOKEN=new\nMY_GH_TOKEN=other\n"
    assert env.stat().st_mode & 0o777 == 0o600
    assert list(tmp_path.iterdir()) == [env]


@pytest.mark.parametrize("text", ["A=1\n", "GH_TOKEN=a\nGH_TOKEN=b\n"])
def test_an_unexpected_file_is_left_alone(tmp_path, text):
    env = tmp_path / ".env"
    env.write_text(text)
    with pytest.raises(ValueError, match="GH_TOKEN"):
        renew.replace_token(env, "new")
    assert env.read_text() == text


def test_what_is_not_a_token_never_leaves_the_computer(monkeypatch):
    monkeypatch.setattr("sys.argv", ["renew", "ubuntu@server"])
    monkeypatch.setattr(renew.getpass, "getpass", lambda _: "ghp_classic")
    monkeypatch.setattr(renew.subprocess, "run", lambda *a, **k: pytest.fail("It called ssh"))
    with pytest.raises(SystemExit, match="No se ha cambiado nada"):
        renew.main()


def test_the_token_goes_by_standard_input_and_not_in_the_command(monkeypatch):
    token, calls = "github_pat_" + "A" * 30, []
    monkeypatch.setattr("sys.argv", ["renew", "ubuntu@server", "-i", "key"])
    monkeypatch.setattr(renew.getpass, "getpass", lambda _: token)

    def run(cmd, **options):
        calls.append((cmd, options["input"]))
        return CompletedProcess(cmd, 0)

    monkeypatch.setattr(renew.subprocess, "run", run)
    with pytest.raises(SystemExit) as end:
        renew.main()
    [(cmd, sent)] = calls
    assert end.value.code == 0 and sent == token + "\n"
    assert not any(token in part for part in cmd)
