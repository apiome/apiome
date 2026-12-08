"""``app.embedding.get_embedding``: reading Ollama's ``/api/embed`` answer (#7889).

The service is best-effort, so every failure is ``None`` rather than an exception.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.error import URLError

import pytest

from app.embedding import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL, get_embedding


def _response(body: bytes, status: int = 200) -> MagicMock:
    """A stand-in for the context manager ``urlopen`` returns.

    Args:
        body: The raw response body.
        status: The HTTP status.

    Returns:
        A mock that enters to a response with that status and body.
    """
    response = MagicMock(status=status, reason="reason")
    response.read.return_value = body
    response.__enter__.return_value = response
    return response


def _embed(**urlopen: Any):
    """Run ``get_embedding`` with ``urlopen`` mocked.

    Args:
        **urlopen: ``return_value`` or ``side_effect`` for the ``urlopen`` mock.

    Returns:
        The result and the mock, to read the request it was sent.
    """
    with patch("app.embedding.urlopen", **urlopen) as mocked:
        return get_embedding("hello"), mocked


def test_the_first_vector_is_returned_as_floats() -> None:
    vector, mocked = _embed(return_value=_response(b'{"embeddings": [[1, 0.5]]}'))
    assert vector == [1.0, 0.5]
    assert json.loads(mocked.call_args.args[0].data) == {
        "model": EMBEDDING_MODEL,
        "input": "hello",
        "dimensions": EMBEDDING_DIMENSIONS,
        "truncate": True,
    }


@pytest.mark.parametrize(
    "response",
    [
        _response(b'{"embeddings": [[1.0]]}', status=503),
        _response(b"not json"),
        _response(b"{}"),
        _response(b'{"embeddings": []}'),
        _response(b'{"embeddings": ["nope"]}'),
    ],
    ids=["non-200", "invalid-json", "no-embeddings", "empty-embeddings", "not-a-vector"],
)
def test_an_unusable_answer_is_none(response: MagicMock) -> None:
    assert _embed(return_value=response)[0] is None


def test_an_unreachable_service_is_none() -> None:
    assert _embed(side_effect=URLError("refused"))[0] is None
