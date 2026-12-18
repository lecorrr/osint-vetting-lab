from pathlib import Path

import pytest
from typer.testing import CliRunner

from vetlab import __version__
from vetlab.cli import app, main

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.output.strip() == f"vetlab {__version__}"


def test_the_world_is_written_and_its_register_file_can_be_profiled(tmp_path: Path) -> None:
    written = runner.invoke(app, ["world", "write", str(tmp_path)])
    assert written.exit_code == 0
    assert {p.name for p in tmp_path.iterdir()} == {"targets.simple.csv", "UO.zip"}
    profile = runner.invoke(app, ["inspect-edr", str(tmp_path / "UO.zip"), "--limit", "50"])
    assert profile.exit_code == 0
    assert "[registration]" in profile.output
    assert "Дата: 99.99.9999" in profile.output  # digits hidden, the shape shown
    assert "ОСТАПЧУК" not in profile.output  # no names


def test_a_missing_setting_is_reported_by_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETLAB_DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["vetlab", "db", "upgrade"])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == 1
    assert "VETLAB_DATABASE_URL" in capsys.readouterr().err


def test_an_import_of_a_missing_file_fails_cleanly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("VETLAB_DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/none")
    monkeypatch.setattr("sys.argv", ["vetlab", "import", "edr", str(tmp_path / "absent.zip")])
    with pytest.raises(SystemExit):
        main()
    assert "is not a file" in capsys.readouterr().err


def test_the_capture_service_needs_its_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETLAB_CAPTURE_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["vetlab", "capture-service"])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == 1
    assert "configuration" in capsys.readouterr().err


def test_the_capture_service_serves_its_app(monkeypatch: pytest.MonkeyPatch) -> None:
    served: list[tuple[object, str, int]] = []
    monkeypatch.setenv("VETLAB_CAPTURE_TOKEN", "t" * 32)
    monkeypatch.setattr(
        "vetlab.cli.uvicorn.run", lambda app, host, port: served.append((app, host, port))
    )
    result = runner.invoke(app, ["capture-service", "--host", "0.0.0.0", "--port", "8100"])  # noqa: S104
    assert result.exit_code == 0, result.output
    [(served_app, host, port)] = served
    assert (host, port) == ("0.0.0.0", 8100)  # noqa: S104
    assert served_app.title == "vetlab capture service"  # type: ignore[attr-defined]
