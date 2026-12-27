from pathlib import Path

import pytest
from captured_messages import connection_records, load_raw_messages

from hyperliquid_book_recorder import cli
from hyperliquid_book_recorder.replay import NoRecordingFilesError
from hyperliquid_book_recorder.settings import load_settings
from hyperliquid_book_recorder.storage import RecordingWriter

DEFAULT_SETTINGS_PATH = Path(__file__).parent.parent / "config" / "default.toml"
PROGRAM_NAME = "hyperliquid-book-recorder"
THIN_BOOK = load_raw_messages("thin_book.jsonl")


def settings_recording_into(directory: Path, settings_path: Path) -> Path:
    default_content = DEFAULT_SETTINGS_PATH.read_text()
    assert 'directory = "recordings"' in default_content
    settings_path.write_text(
        default_content.replace('directory = "recordings"', f'directory = "{directory}"')
    )
    return settings_path


def write_thin_book_recording(settings_path: Path) -> None:
    with RecordingWriter(load_settings(settings_path).storage) as writer:
        writer.write(connection_records(THIN_BOOK))


def run_cli(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> None:
    monkeypatch.setattr("sys.argv", [PROGRAM_NAME, *arguments])
    cli.main()


def test_replay_command_reports_the_recording_of_the_settings_storage_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings_path = settings_recording_into(tmp_path / "recordings", tmp_path / "settings.toml")
    write_thin_book_recording(settings_path)

    run_cli(monkeypatch, "replay", "--settings", str(settings_path))

    output_lines = capsys.readouterr().out.splitlines()
    assert output_lines[0] == "recording files"
    assert f"{len(THIN_BOOK) + 2} records" in output_lines[1]
    assert "  matches                                   7" in output_lines
    assert "  mismatches                                0" in output_lines
    assert "  not compared                              0" in output_lines


def test_replay_command_reads_another_directory_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings_path = settings_recording_into(tmp_path / "recordings", tmp_path / "settings.toml")
    write_thin_book_recording(settings_path)

    run_cli(
        monkeypatch,
        "replay",
        "--settings",
        str(DEFAULT_SETTINGS_PATH),
        "--recording",
        str(tmp_path / "recordings"),
    )

    assert "  l2Book                                    7" in capsys.readouterr().out.splitlines()


def test_replay_command_fails_loudly_without_recording_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_path = settings_recording_into(tmp_path / "empty", tmp_path / "settings.toml")
    (tmp_path / "empty").mkdir()

    with pytest.raises(NoRecordingFilesError):
        run_cli(monkeypatch, "replay", "--settings", str(settings_path))


def test_command_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit):
        run_cli(monkeypatch)
