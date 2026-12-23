"""Testes de distribuição, empacotamento, recursos de schemas e metadados (SG-REL-001)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from spaceghost_spectrum import __version__
from spaceghost_spectrum.cli import build_parser
from spaceghost_spectrum.schema_resources import (
    CANONICAL_SCHEMA_FILES,
    list_available_schemas,
    load_schema_json,
    read_schema_bytes,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_packaged_schemas_match_canonical_files_byte_for_byte() -> None:
    """Confirma que todos os 4 schemas canônicos estão acessíveis e idênticos byte a byte."""
    assert list_available_schemas() == CANONICAL_SCHEMA_FILES
    canonical_dir = REPO_ROOT / "schemas"
    for schema_name in CANONICAL_SCHEMA_FILES:
        expected = (canonical_dir / schema_name).read_bytes()
        actual = read_schema_bytes(schema_name)
        assert hashlib.sha256(actual).hexdigest() == hashlib.sha256(expected).hexdigest()
        doc = load_schema_json(schema_name)
        assert "$schema" in doc or "properties" in doc


def test_read_schema_bytes_rejects_unknown_schema() -> None:
    """Nomes desconhecidos ou tentativas de traversal devem falhar explicitamente."""
    with pytest.raises(FileNotFoundError):
        read_schema_bytes("unknown.schema.json")
    with pytest.raises(FileNotFoundError):
        read_schema_bytes("../pyproject.toml")


def test_cli_metadata_and_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """Valida descrição atualizada da CLI e opção --version coerente com o pacote."""
    parser = build_parser()
    assert parser.description is not None
    assert "analysis/1" in parser.description
    assert "incremento SG-001, dados sintéticos" not in parser.description

    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["--version"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


def test_pyproject_metadata_preserves_version_and_no_unauthorized_license() -> None:
    """Confirma versão 0.1.0, URLs oficiais e ausência de licença não autorizada."""
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.1.0"' in pyproject_text
    assert 'requires-python = ">=3.10,<3.11"' in pyproject_text
    assert "https://github.com/Led-ds/spaceghost-spectrum-Python" in pyproject_text
    assert "(incremento SG-001)" not in pyproject_text
    # Nenhuma licença pode ser escolhida sem autorização formal do mantenedor
    assert not any(
        line.strip().startswith("license") for line in pyproject_text.splitlines()
    )
