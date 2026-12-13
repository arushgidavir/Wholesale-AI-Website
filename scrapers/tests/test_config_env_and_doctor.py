from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from scrapers.cli import cmd_doctor
from scrapers.env import load_scrapers_env, parse_env_line
from scrapers.models import CountyConfig, CountyConfigError
from scrapers.pipeline import find_county, iter_county_config_paths, load_counties

VALID_LOCAL_YAML = """\
name: Local County
state: CA
fips_code: "06065"
platform: local_csv
file_path: scrapers/data/fake.csv
data_types:
  - tax_delinquent
active: true
"""

PDF_LIST_YAML = """\
name: PDF County
state: CA
fips_code: "06065"
platform: pdf_list
file_path: scrapers/data/fake.pdf
data_types:
  - tax_defaulted_power_to_sell
pdf_layout:
  record_type: tax_defaulted_power_to_sell
  parcel_number_regex: '\\b\\d{3}-\\d{3}-\\d{3}\\b'
  columns:
    fields: [parcel_number, owner_name, address, amount, tax_year]
active: false
"""

BAD_URL_YAML = """\
name: Broken County
state: CA
fips_code: "06066"
platform: csv_download
data_types:
  - tax_delinquent
active: true
"""

DRAFT_YAML = """\
name: Draft County
state: CA
fips_code: "06067"
platform: csv_download
base_url: https://example.gov/draft.csv
active: false
"""


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def test_local_file_config_does_not_require_base_url(tmp_path: Path) -> None:
    path = tmp_path / "local.yaml"
    _write(path, VALID_LOCAL_YAML)
    config = CountyConfig.from_yaml(path)
    assert config.base_url == ""
    assert config.platform == "local_csv"


def test_pdf_list_config_loads_without_base_url_and_reads_layout(tmp_path: Path) -> None:
    path = tmp_path / "pdf.yaml"
    _write(path, PDF_LIST_YAML)
    config = CountyConfig.from_yaml(path)
    assert config.platform == "pdf_list"
    assert config.base_url == ""
    assert config.pdf_layout["record_type"] == "tax_defaulted_power_to_sell"
    assert config.pdf_layout["columns"]["fields"][0] == "parcel_number"


def test_url_platform_missing_base_url_names_file_and_field(tmp_path: Path) -> None:
    path = tmp_path / "broken.yaml"
    _write(path, BAD_URL_YAML)
    with pytest.raises(CountyConfigError) as excinfo:
        CountyConfig.from_yaml(path)
    message = str(excinfo.value)
    assert "broken.yaml" in message
    assert "base_url" in message
    assert "csv_download" in message


def test_load_counties_skips_bad_files_and_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write(tmp_path / "good.yaml", VALID_LOCAL_YAML)
    _write(tmp_path / "bad.yaml", BAD_URL_YAML)

    with caplog.at_level(logging.WARNING):
        configs = load_counties(tmp_path)

    assert [c.name for c in configs] == ["Local County"]
    assert any("bad.yaml" in record.message for record in caplog.records)


def test_drafts_are_never_loaded_as_counties(tmp_path: Path) -> None:
    drafts_dir = tmp_path / "drafts"
    drafts_dir.mkdir()
    _write(drafts_dir / "draft.yaml", DRAFT_YAML)
    _write(tmp_path / "good.yaml", VALID_LOCAL_YAML)

    paths = iter_county_config_paths(tmp_path)
    assert all(path.parent.name != "drafts" for path in paths)

    configs = load_counties(tmp_path)
    assert [c.name for c in configs] == ["Local County"]


def test_find_county_raises_clear_error_for_broken_target(tmp_path: Path) -> None:
    _write(tmp_path / "riverside_ca.yaml", BAD_URL_YAML)
    with pytest.raises(CountyConfigError) as excinfo:
        find_county("riverside_ca", tmp_path)
    assert "base_url" in str(excinfo.value)

    with pytest.raises(CountyConfigError) as excinfo:
        find_county("Broken County", tmp_path)
    assert "base_url" in str(excinfo.value)


def test_find_county_ignores_unrelated_broken_file(tmp_path: Path) -> None:
    _write(tmp_path / "good.yaml", VALID_LOCAL_YAML)
    _write(tmp_path / "bad.yaml", BAD_URL_YAML)
    config = find_county("Local County", tmp_path)
    assert config is not None
    assert config.name == "Local County"


def test_parse_env_line_handles_quotes_and_trailing_spaces() -> None:
    assert parse_env_line('FAKE_DOUBLE="double value"   ') == ("FAKE_DOUBLE", "double value")
    assert parse_env_line("FAKE_SINGLE='single value'") == ("FAKE_SINGLE", "single value")
    assert parse_env_line("FAKE_PLAIN=plain value   ") == ("FAKE_PLAIN", "plain value")
    assert parse_env_line("FAKE_COMMENT=value # note") == ("FAKE_COMMENT", "value")
    assert parse_env_line("export FAKE_EXPORT=exported") == ("FAKE_EXPORT", "exported")
    assert parse_env_line("# comment") is None
    assert parse_env_line("not a pair") is None


def test_env_loader_does_not_override_shell_and_keeps_empty_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_path = tmp_path / ".env"
    _write(
        env_path,
        "\n".join(
            [
                "# fake values only",
                'FAKE_QUOTED="quoted value"   ',
                "FAKE_SINGLE='single value'",
                "FAKE_TRAILING=plain value   ",
                "FAKE_EMPTY=",
                "export FAKE_EXPORT=exported",
                "",
            ]
        ),
    )
    monkeypatch.setenv("FAKE_TRAILING", "from-shell")
    for key in ("FAKE_QUOTED", "FAKE_SINGLE", "FAKE_EMPTY", "FAKE_EXPORT"):
        monkeypatch.delenv(key, raising=False)

    load_scrapers_env(env_path)

    assert os.environ["FAKE_QUOTED"] == "quoted value"
    assert os.environ["FAKE_SINGLE"] == "single value"
    assert os.environ["FAKE_TRAILING"] == "from-shell"
    assert os.environ["FAKE_EMPTY"] == ""
    assert os.environ["FAKE_EXPORT"] == "exported"


class _FakeResponse:
    data: list[dict[str, object]] = []


class _FakeQuery:
    def select(self, *args: object, **kwargs: object) -> "_FakeQuery":
        return self

    def limit(self, *args: object, **kwargs: object) -> "_FakeQuery":
        return self

    def execute(self) -> _FakeResponse:
        return _FakeResponse()


class _FakeClient:
    def table(self, name: str) -> _FakeQuery:
        return _FakeQuery()


def test_doctor_passes_and_never_prints_secret_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_url = "https://fake-project.example"
    fake_key = "fake-service-role-secret-value"
    env_path = tmp_path / ".env"
    _write(
        env_path,
        f"SUPABASE_URL={fake_url}\nSUPABASE_SERVICE_ROLE_KEY={fake_key}\nSEARCH_API_KEY=\n",
    )
    counties_dir = tmp_path / "counties"
    counties_dir.mkdir()
    _write(counties_dir / "good.yaml", VALID_LOCAL_YAML)

    for name in (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SEARCH_API_KEY",
        "NEXT_PUBLIC_SUPABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("scrapers.cli._is_git_ignored", lambda path, root: True)

    exit_code = cmd_doctor(
        env_path=env_path,
        counties_dir=counties_dir,
        repo_root=tmp_path,
        client_factory=lambda: _FakeClient(),
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "SUPABASE_URL is set" in output
    assert "SUPABASE_SERVICE_ROLE_KEY is set" in output
    assert "Supabase connection: harmless read succeeded" in output
    assert fake_url not in output
    assert fake_key not in output


def test_doctor_reports_missing_env_and_variables(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SEARCH_API_KEY",
        "NEXT_PUBLIC_SUPABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("scrapers.cli._is_git_ignored", lambda path, root: True)

    counties_dir = tmp_path / "counties"
    counties_dir.mkdir()
    _write(counties_dir / "bad.yaml", BAD_URL_YAML)

    exit_code = cmd_doctor(
        env_path=tmp_path / "missing.env",
        counties_dir=counties_dir,
        repo_root=tmp_path,
        client_factory=lambda: _FakeClient(),
    )

    output = capsys.readouterr().out
    assert exit_code == 1
    assert "[FAIL]" in output
    assert "copy scrapers/.env.example" in output
    assert "base_url" in output
