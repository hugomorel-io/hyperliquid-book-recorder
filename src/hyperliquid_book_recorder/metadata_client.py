from collections.abc import Callable, Mapping
from contextlib import closing
from enum import StrEnum
from http import HTTPMethod, HTTPStatus
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit

import msgspec

from hyperliquid_book_recorder.exchange_metadata import (
    ExchangeMetadata,
    PerpetualsMetadata,
    SpotMetadata,
)
from hyperliquid_book_recorder.settings import MetadataSettings

type PostJson = Callable[[str, bytes, float], bytes]


class InfoRequestType(StrEnum):
    PERPETUALS_METADATA = "meta"
    SPOT_METADATA = "spotMeta"


class InfoRequest(msgspec.Struct, frozen=True):
    type: InfoRequestType


class UrlScheme(StrEnum):
    HTTPS = "https"
    HTTP = "http"


CONNECTION_TYPE_BY_SCHEME: Mapping[str, type[HTTPConnection]] = {
    UrlScheme.HTTPS: HTTPSConnection,
    UrlScheme.HTTP: HTTPConnection,
}
JSON_REQUEST_HEADERS = {"Content-Type": "application/json"}


class MetadataRequestError(RuntimeError):
    pass


def fetch_exchange_metadata(settings: MetadataSettings, post_json: PostJson) -> ExchangeMetadata:
    def answer_to(request_type: InfoRequestType) -> bytes:
        request = msgspec.json.encode(InfoRequest(request_type))
        return post_json(settings.info_url, request, settings.request_timeout_seconds)

    return ExchangeMetadata(
        perpetuals=msgspec.json.decode(
            answer_to(InfoRequestType.PERPETUALS_METADATA), type=PerpetualsMetadata
        ),
        spot=msgspec.json.decode(answer_to(InfoRequestType.SPOT_METADATA), type=SpotMetadata),
    )


def post_json_over_http(url: str, body: bytes, timeout_seconds: float) -> bytes:
    address = urlsplit(url)
    connection = CONNECTION_TYPE_BY_SCHEME[address.scheme](address.netloc, timeout=timeout_seconds)
    with closing(connection):
        connection.request(HTTPMethod.POST, address.path, body, JSON_REQUEST_HEADERS)
        response = connection.getresponse()
        answer = response.read()
    if response.status != HTTPStatus.OK:
        raise MetadataRequestError(f"{url} answered {response.status} to {body!r}")
    return answer
