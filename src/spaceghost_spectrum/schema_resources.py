"""Acesso somente leitura aos JSON Schemas distribuídos com o SpaceGhost-Spectrum.

Evita duplicação no repositório: o empacotamento mapeia `schemas/` diretamente para
`spaceghost_spectrum/schemas/` no wheel, mantendo os arquivos canônicos em `schemas/`.
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

CANONICAL_SCHEMA_FILES: tuple[str, ...] = (
    "analysis.v1.schema.json",
    "candidates.v1.schema.json",
    "quality.v1.schema.json",
    "spectrum.v1.schema.json",
)


def _fallback_repo_schemas_dir() -> Path:
    """Retorna o diretório `schemas/` na raiz do repositório em instalações editáveis."""
    return Path(__file__).resolve().parents[2] / "schemas"


def read_schema_bytes(schema_name: str) -> bytes:
    """Lê os bytes exatos de um JSON Schema distribuído com o pacote."""
    if schema_name not in CANONICAL_SCHEMA_FILES:
        available = ", ".join(CANONICAL_SCHEMA_FILES)
        raise FileNotFoundError(
            f"Schema desconhecido: {schema_name!r}. Disponíveis: {available}"
        )

    packaged = resources.files("spaceghost_spectrum").joinpath("schemas", schema_name)
    if packaged.is_file():
        return packaged.read_bytes()

    fallback = _fallback_repo_schemas_dir() / schema_name
    if fallback.is_file():
        return fallback.read_bytes()

    raise FileNotFoundError(
        f"Schema {schema_name!r} não encontrado no pacote instalado nem em {fallback}."
    )


def load_schema_json(schema_name: str) -> dict[str, Any]:
    """Carrega e decodifica um JSON Schema distribuído como dicionário Python."""
    data = json.loads(read_schema_bytes(schema_name).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Schema {schema_name!r} não contém um objeto JSON válido.")
    return data


def list_available_schemas() -> tuple[str, ...]:
    """Retorna os nomes dos schemas canônicos efetivamente acessíveis no ambiente atual."""
    found: list[str] = []
    for name in CANONICAL_SCHEMA_FILES:
        try:
            read_schema_bytes(name)
        except FileNotFoundError:
            continue
        found.append(name)
    return tuple(found)
