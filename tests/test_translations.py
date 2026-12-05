"""Keep the translations in sync with strings.json."""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

COMPONENT = Path(__file__).parent.parent / "custom_components" / "pvvx_ota"
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(_flatten(value, path))
        else:
            out[path] = value
    return out


STRINGS = _flatten(json.loads((COMPONENT / "strings.json").read_text()))


@pytest.mark.parametrize(
    "path", sorted((COMPONENT / "translations").glob("*.json")), ids=lambda p: p.stem
)
def test_translation_matches_strings(path: Path) -> None:
    translation = _flatten(json.loads(path.read_text(encoding="utf-8")))
    assert translation.keys() == STRINGS.keys()
    for key, text in translation.items():
        assert text.strip(), key
        assert set(PLACEHOLDER.findall(text)) == set(
            PLACEHOLDER.findall(STRINGS[key])
        ), key
