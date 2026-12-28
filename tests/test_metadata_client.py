import threading
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from captured_metadata import CAPTURED_METADATA, RAW_PERPETUALS_METADATA, RAW_SPOT_METADATA

from hyperliquid_book_recorder.metadata_client import (
    MetadataRequestError,
    fetch_exchange_metadata,
    post_json_over_http,
)
from hyperliquid_book_recorder.settings import MetadataSettings

INFO_URL = "https://exchange.example/info"
TIMEOUT_SECONDS = 2.5
ANSWER_BY_REQUEST = {
    b'{"type":"meta"}': RAW_PERPETUALS_METADATA,
    b'{"type":"spotMeta"}': RAW_SPOT_METADATA,
}


class RecordedPosts:
    def __init__(self) -> None:
        self.posts: list[tuple[str, bytes, float]] = []

    def __call__(self, url: str, body: bytes, timeout_seconds: float) -> bytes:
        self.posts.append((url, body, timeout_seconds))
        return ANSWER_BY_REQUEST[body]


def test_metadata_is_fetched_with_one_request_for_perpetuals_and_one_for_spot() -> None:
    post_json = RecordedPosts()

    metadata = fetch_exchange_metadata(MetadataSettings(INFO_URL, TIMEOUT_SECONDS), post_json)

    assert metadata == CAPTURED_METADATA
    assert post_json.posts == [
        (INFO_URL, b'{"type":"meta"}', TIMEOUT_SECONDS),
        (INFO_URL, b'{"type":"spotMeta"}', TIMEOUT_SECONDS),
    ]


class EchoingInfoEndpoint(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        status = HTTPStatus.OK if self.path == "/info" else HTTPStatus.NOT_FOUND
        answer = f"{self.headers['Content-Type']} {body.decode()}".encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)


@contextmanager
def local_info_endpoint() -> Iterator[str]:
    with HTTPServer(("127.0.0.1", 0), EchoingInfoEndpoint) as server, ExitStack() as cleanup:
        serving = threading.Thread(target=server.serve_forever)
        serving.start()
        cleanup.callback(serving.join)
        cleanup.callback(server.shutdown)
        yield f"http://127.0.0.1:{server.server_port}"


def test_json_is_posted_to_the_path_of_the_url_and_the_answer_returned() -> None:
    with local_info_endpoint() as address:
        answer = post_json_over_http(f"{address}/info", b'{"type":"meta"}', TIMEOUT_SECONDS)

    assert answer == b'application/json {"type":"meta"}'


def test_answer_other_than_ok_is_an_error() -> None:
    with (
        local_info_endpoint() as address,
        pytest.raises(MetadataRequestError, match="/missing answered 404"),
    ):
        post_json_over_http(f"{address}/missing", b'{"type":"meta"}', TIMEOUT_SECONDS)
