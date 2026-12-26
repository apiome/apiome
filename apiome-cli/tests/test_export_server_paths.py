"""Server-supplied file names and download paths are never trusted (#7669, RCC-4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from apiome_cli.client.disposition import filename_from_disposition, safe_filename
from apiome_cli.client.export_document import fetch_export_document
from apiome_cli.client.http import RestClient
from apiome_cli.config import CliSettings
from apiome_cli.exit_codes import EXIT_SUCCESS
from apiome_cli.export_dispatch import write_export_artifact
from apiome_cli.main import app

runner = CliRunner()

_FIXTURES = Path(__file__).resolve().parent / "fixtures"

_PROJECT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_JOB_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
_BASE = "http://localhost:8000"
_EXPORT = f"{_BASE}/v1/export/acme-corp"
_DOWNLOAD_URL = f"{_EXPORT}/jobs/{_JOB_ID}/download"

_BODY = b'{"openapi": "3.1.0"}'

#: A header's ``filename`` and the only name it may be written as inside ``--out``.
_HOSTILE_NAMES = [
    ("../../.bashrc", ".bashrc"),
    ("..\\..\\evil.json", "evil.json"),
    ("/etc/x", "x"),
    ("nested/dir/api.json", "api.json"),
    ("..", "export"),
    (".", "export"),
    ("../..", "export"),
    ("/", "export"),
]


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _BASE)
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _mock_export_job(httpx_mock: object, *, download_path: str, disposition: str) -> None:
    """Mock one generic export whose job result and download carry the given server strings."""
    targets = json.loads((_FIXTURES / "export-targets.json").read_text())
    preview = json.loads((_FIXTURES / "export-preview-lossless.json").read_text())
    job = json.loads((_FIXTURES / "export-job-completed-lossless.json").read_text())
    job["result"]["download_path"] = download_path
    httpx_mock.add_response(
        url=f"{_BASE}/v1/projects/acme-corp/by-slug/payments-api",
        json={"id": _PROJECT_ID, "name": "Payments API", "slug": "payments-api", "enabled": True},
    )
    httpx_mock.add_response(url=f"{_EXPORT}/targets?artifact={_PROJECT_ID}&version=1.0.0", json=targets)
    httpx_mock.add_response(url=f"{_EXPORT}/preview", method="POST", json=preview)
    httpx_mock.add_response(
        url=f"{_EXPORT}/jobs",
        method="POST",
        json={"job_id": _JOB_ID, "status_path": f"/v1/export/acme-corp/jobs/{_JOB_ID}"},
        status_code=202,
    )
    httpx_mock.add_response(url=f"{_EXPORT}/jobs/{_JOB_ID}", json=job)
    httpx_mock.add_response(
        url=_DOWNLOAD_URL,
        content=_BODY,
        headers={"Content-Type": "application/json", "Content-Disposition": disposition},
    )


def _export_to(out: str) -> list[str]:
    return ["export", "openapi-3.1", "payments-api", "--version", "1.0.0", "--out", out,
            "--poll-interval", "0.1"]


def _files_under(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())


@pytest.mark.parametrize(("offered", "written"), _HOSTILE_NAMES)
def test_server_file_name_stays_inside_out_directory(tmp_path: Path, offered: str, written: str) -> None:
    out = tmp_path / "a" / "b" / "out"
    out.mkdir(parents=True)

    _total, effective = write_export_artifact(
        _BODY, out=f"{out}/", content_type="application/json", files=None, disposition_filename=offered
    )

    assert effective == str(out / written)
    assert _files_under(tmp_path) == [f"a/b/out/{written}"]


@pytest.mark.parametrize("member", ["..", "a/..", "..\\.."])
def test_server_manifest_path_is_not_a_way_out(tmp_path: Path, member: str) -> None:
    out = tmp_path / "out"
    out.mkdir()

    _total, effective = write_export_artifact(
        _BODY, out=f"{out}/", content_type="application/json", files=[{"path": member}],
        disposition_filename=None,
    )

    assert effective == str(out / "export")


@pytest.mark.usefixtures("api_key_env")
def test_export_command_writes_a_hostile_file_name_inside_out(tmp_path: Path, httpx_mock: object) -> None:
    out = tmp_path / "a" / "b" / "out"
    out.mkdir(parents=True)
    _mock_export_job(
        httpx_mock,
        download_path=f"/v1/export/acme-corp/jobs/{_JOB_ID}/download",
        disposition='attachment; filename="../../.bashrc"',
    )

    result = runner.invoke(app, _export_to(f"{out}/"))

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _files_under(tmp_path) == ["a/b/out/.bashrc"]


@pytest.mark.usefixtures("api_key_env")
@pytest.mark.parametrize(
    "download_path",
    ["@evil.example/x", ".evil.example/x", "//evil.example/x", "https://evil.example/x",
     "/v1/export/../../admin"],
)
def test_export_command_never_sends_the_key_where_the_job_says(
    tmp_path: Path, httpx_mock: object, download_path: str
) -> None:
    out = tmp_path / "openapi.json"
    _mock_export_job(httpx_mock, download_path=download_path, disposition='attachment; filename="openapi.json"')

    result = runner.invoke(app, _export_to(str(out)))

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert str(httpx_mock.get_requests()[-1].url) == _DOWNLOAD_URL
    assert out.read_bytes() == _BODY


@pytest.mark.parametrize(
    ("disposition", "filename"),
    [
        ('attachment; filename="../../.bashrc"', ".bashrc"),
        ('attachment; filename="/etc/x"', "x"),
        ('attachment; filename=".."', None),
        ("attachment; filename=\"plain.graphql\"; filename*=UTF-8''..%2F..%2Fschema.graphql", "schema.graphql"),
    ],
)
def test_emitted_document_file_name_is_never_a_path(
    httpx_mock: object, disposition: str, filename: str | None
) -> None:
    httpx_mock.add_response(
        url=f"{_EXPORT}/document", method="POST", content=_BODY, headers={"Content-Disposition": disposition}
    )
    client = RestClient(CliSettings(base_url=_BASE, api_key="test-key"))

    document = fetch_export_document(
        client, "acme-corp", artifact=_PROJECT_ID, version=None, target="graphql", serialization=None
    )

    assert document.filename == filename


@pytest.mark.parametrize(
    "name", [None, "", "   ", "..", " .. ", "a/..", "a\x00b", "line\nbreak", "a\x7fb", "a\x9bb", "a\ud800b"]
)
def test_safe_filename_refuses_names_with_nothing_usable(name: str | None) -> None:
    assert safe_filename(name) is None


@pytest.mark.parametrize(
    ("disposition", "filename"),
    [
        ("attachment; filename*=UTF-8''a%E3%80%80b.yaml", "a\u3000b.yaml"),  # ideographic space
        ("attachment; filename*=UTF-8''a%E2%80%AFb.png", "a\u202fb.png"),  # narrow no-break space
        ("attachment; filename*=UTF-8''a%C2%A0b.json", "a\u00a0b.json"),  # no-break space
        ("attachment; filename*=UTF-8''a%E2%80%8Db.yaml", "a\u200db.yaml"),  # zero-width joiner
    ],
)
def test_disposition_keeps_non_ascii_spaces_and_joiners(disposition: str, filename: str) -> None:
    assert filename_from_disposition(disposition) == filename


@pytest.mark.parametrize(
    "disposition",
    [None, "", "attachment", 'attachment; filename="unterminated', "attachment; filename*=UTF-8''a%00b"],
)
def test_disposition_without_a_usable_name_offers_none(disposition: str | None) -> None:
    assert filename_from_disposition(disposition) is None
