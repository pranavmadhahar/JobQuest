import json
import pytest

from unittest.mock import patch

from scripts.provider_http import (
    build_auth_headers,
    classify_http_status,
    get_secret,
    request_json,
    urllib_transport,
)


def test_get_secret_returns_configured_value():
    assert get_secret(
        "TEST_API_KEY",
        {"TEST_API_KEY": "secret-123"},
    ) == "secret-123"


def test_get_secret_rejects_missing_or_empty_value():
    for environment in ({}, {"TEST_API_KEY": ""}, {"TEST_API_KEY": " "}):
        try:
            get_secret("TEST_API_KEY", environment)
        except ValueError:
            pass
        else:
            raise AssertionError("Expected missing credential rejection")


def test_auth_headers_support_bearer():
    assert build_auth_headers("secret") == {
        "Authorization": "Bearer secret"
    }


def test_auth_headers_support_api_key():
    assert build_auth_headers(
        "secret",
        mode="api_key",
        header_name="X-Custom-Key",
    ) == {"X-Custom-Key": "secret"}


def test_auth_headers_reject_invalid_configuration():
    for arguments in (
        {"api_key": ""},
        {"api_key": "secret", "mode": "unsupported"},
        {"api_key": "secret", "mode": "api_key", "header_name": ""},
    ):
        try:
            build_auth_headers(**arguments)
        except ValueError:
            pass
        else:
            raise AssertionError("Expected authentication validation error")


def test_classify_http_status():
    expected = {
        400: ("invalid_request", False),
        401: ("authentication_error", False),
        403: ("access_denied", False),
        408: ("timeout", True),
        429: ("rate_limited", False),
        500: ("provider_error", True),
        503: ("provider_error", True),
    }

    for status, (category, retryable) in expected.items():
        result = classify_http_status(status)
        assert result["category"] == category
        assert result["retryable"] is retryable


def test_request_json_success():
    calls = []

    def transport(url, payload, timeout, **kwargs):
        calls.append({
            "url": url,
            "payload": payload,
            "timeout": timeout,
            **kwargs,
        })
        return 200, {}, b'{"jobs": []}'

    result = request_json(
        url="https://example.test/jobs",
        payload={"query": "manager"},
        timeout=10,
        transport=transport,
        headers={"Authorization": "Bearer test"},
    )

    assert result["ok"] is True
    assert result["data"] == {"jobs": []}
    assert result["error"] is None
    assert len(calls) == 1
    assert calls[0]["headers"] == {"Authorization": "Bearer test"}


def test_request_json_http_error():
    def transport(url, payload, timeout, **kwargs):
        return 429, {"Retry-After": "60"}, b'{}'

    result = request_json(
        url="https://example.test/jobs",
        payload=None,
        timeout=10,
        transport=transport,
    )

    assert result["ok"] is False
    assert result["error"]["category"] == "rate_limited"
    assert result["error"]["retry_after_seconds"] == 60


def test_request_json_timeout():
    def transport(url, payload, timeout, **kwargs):
        raise TimeoutError

    result = request_json(
        url="https://example.test/jobs",
        payload=None,
        timeout=10,
        transport=transport,
    )

    assert result["error"]["category"] == "timeout"
    assert result["error"]["retryable"] is True


def test_request_json_network_error():
    def transport(url, payload, timeout, **kwargs):
        raise ConnectionError

    result = request_json(
        url="https://example.test/jobs",
        payload=None,
        timeout=10,
        transport=transport,
    )

    assert result["error"]["category"] == "network_error"


def test_request_json_malformed_json():
    def transport(url, payload, timeout, **kwargs):
        return 200, {}, b"not-json"

    result = request_json(
        url="https://example.test/jobs",
        payload=None,
        timeout=10,
        transport=transport,
    )

    assert result["error"]["category"] == "response_error"


def test_request_json_requires_explicit_transport():
    with pytest.raises(
        ValueError,
        match="An explicit HTTP transport is required",
    ):
        request_json(
            url="https://example.com/api",
            payload={},
            transport=None,
            timeout=30,
        )


def test_urllib_transport_builds_get_request():
    response = patch("scripts.provider_http.urlopen").start()

    try:
        mocked_response = response.return_value.__enter__.return_value
        mocked_response.status = 200
        mocked_response.headers = {"Content-Type": "application/json"}
        mocked_response.read.return_value = b'{"ok": true}'

        status, headers, body = urllib_transport(
            "https://example.test/jobs",
            {"query": "manager"},
            10,
            method="GET",
        )

        request = response.call_args.args[0]

        assert request.full_url == (
            "https://example.test/jobs?query=manager"
        )
        assert request.get_method() == "GET"
        assert status == 200
        assert body == b'{"ok": true}'

    finally:
        patch.stopall()


def test_urllib_transport_builds_post_request():
    with patch("scripts.provider_http.urlopen") as mocked_urlopen:
        mocked_response = mocked_urlopen.return_value.__enter__.return_value
        mocked_response.status = 200
        mocked_response.headers = {}
        mocked_response.read.return_value = b'{}'

        urllib_transport(
            "https://example.test/jobs",
            {"query": "manager"},
            10,
            method="POST",
        )

        request = mocked_urlopen.call_args.args[0]

        assert request.get_method() == "POST"
        assert json.loads(request.data) == {"query": "manager"}
        assert request.get_header("Content-type") == "application/json"
