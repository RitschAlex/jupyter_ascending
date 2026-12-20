import os
from unittest import mock

import pytest
import aiohttp
import requests
import asyncio

from jupyter_ascending.handlers import server_extension
from jupyter_ascending.json_requests import ExecuteRequest, SyncRequest
from jupyter_ascending.jsonrpc_utils import Error
from jupyter_ascending.requests.client_lib import RequestFailure, request_notebook_command


def _mock_session(*, post_error=None, json_result=None):
    post_cm = mock.MagicMock()
    if post_error is not None:
        post_cm.__aenter__ = mock.AsyncMock(side_effect=post_error)
    else:
        resp = mock.MagicMock()
        resp.json = mock.AsyncMock(return_value=json_result)
        post_cm.__aenter__ = mock.AsyncMock(return_value=resp)
    post_cm.__aexit__ = mock.AsyncMock(return_value=None)

    session = mock.MagicMock()
    session.post.return_value = post_cm

    session_cm = mock.MagicMock()
    session_cm.__aenter__ = mock.AsyncMock(return_value=session)
    session_cm.__aexit__ = mock.AsyncMock(return_value=None)
    return session_cm


def _http_response(status_code=200, json_body=None):
    resp = mock.MagicMock(status_code=status_code)
    resp.json.return_value = json_body or {}
    if status_code >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(response=resp)
    return resp


@pytest.mark.asyncio
async def test_dead_port_evicts_stale_registration():
    server_extension._clear_registered_servers()
    nb = "/tmp/nb.sync.ipynb"
    await server_extension.register_notebook_server(nb, 1111)

    err = aiohttp.ClientConnectorError(mock.MagicMock(),
                                       OSError("Connection refused"))
    with mock.patch(
            "jupyter_ascending.handlers.server_extension.ClientSession",
            return_value=_mock_session(post_error=err)):
        result = await server_extension.perform_notebook_request(
            nb, "SyncRequest", {})

    assert isinstance(result, Error)
    assert nb not in server_extension._REGISTERED_SERVERS


@pytest.mark.asyncio
async def test_dead_port_compare_and_delete_preserves_newer_port():
    server_extension._clear_registered_servers()
    nb = "/tmp/nb.sync.ipynb"
    await server_extension.register_notebook_server(nb, 1111)

    async def fail_after_reregistration():
        await server_extension.register_notebook_server(nb, 2222)
        raise aiohttp.ClientConnectorError(mock.MagicMock(),
                                           OSError("Connection refused"))

    with mock.patch(
            "jupyter_ascending.handlers.server_extension.ClientSession",
            return_value=_mock_session(post_error=fail_after_reregistration)):
        result = await server_extension.perform_notebook_request(
            nb, "SyncRequest", {})

    assert isinstance(result, Error)
    assert server_extension._REGISTERED_SERVERS[nb] == 2222


@pytest.mark.asyncio
async def test_timeout_keeps_registration():
    server_extension._clear_registered_servers()
    nb = "/tmp/nb.sync.ipynb"
    await server_extension.register_notebook_server(nb, 1111)

    with mock.patch(
            "jupyter_ascending.handlers.server_extension.ClientSession",
            return_value=_mock_session(post_error=asyncio.TimeoutError())):
        result = await server_extension.perform_notebook_request(
            nb, "SyncRequest", {})

    assert isinstance(result, Error)
    assert server_extension._REGISTERED_SERVERS[nb] == 1111


@pytest.mark.asyncio
async def test_kernel_jsonrpc_error_not_allowed():
    server_extension._clear_registered_servers()
    nb = "/tmp/nb.sync.ipynb"
    await server_extension.register_notebook_server(nb, 1111)

    error_body = {
        "jsonrpc": "2.0",
        "error": {
            "code": -32603,
            "message": "boom"
        },
        "id": "1"
    }

    with mock.patch(
            "jupyter_ascending.handlers.server_extension.ClientSession",
            return_value=_mock_session(json_result=error_body)):
        result = await server_extension.perform_notebook_request(
            nb, "SyncRequest", {})

    assert isinstance(result, Error)


def test_jsonrpc_error_fails_fast():
    error_body = _http_response(
        200, {
            "jsonrpc": "2.0",
            "error": {
                "code": -32603,
                "message": "kernel timed out"
            },
            "id": "1"
        })
    with mock.patch("jupyter_ascending.requests.client_lib.requests.post",
                    return_value=error_body) as mock_post:
        with pytest.raises(RequestFailure):
            request_notebook_command(SyncRequest(file_name="a.sync.py",
                                                 contents="x=1"),
                                     retry_delay=0)

        assert mock_post.call_count == 1


def test_5xx_retries_idempotent_but_not_non_idempotent():
    ok_response = _http_response(200, {
        "jsonrpc": "2.0",
        "result": None,
        "id": "1"
    })

    with mock.patch("jupyter_ascending.requests.client_lib.requests.post",
                    side_effect=[
                        _http_response(503),
                        ok_response,
                    ]) as mock_post:
        request_notebook_command(SyncRequest(file_name="a.sync.py",
                                             contents="x=1"),
                                 retry_delay=0)
        assert mock_post.call_count == 2

    with mock.patch("jupyter_ascending.requests.client_lib.requests.post",
                    return_value=_http_response(503)) as mock_post:
        with pytest.raises(RequestFailure):
            request_notebook_command(ExecuteRequest(file_name="a.sync.py",
                                                    cell_index=0,
                                                    contents=""),
                                     retry_delay=0)
    assert mock_post.call_count == 1


def test_monotonic_deadline_caps_timeout_and_skips_sleep():
    with (
            mock.patch("jupyter_ascending.requests.client_lib.time.monotonic",
                       side_effect=[0.0, 13.0, 14.8]),
            mock.patch("jupyter_ascending.requests.client_lib.time.sleep") as
            mock_sleep,
            mock.patch(
                "jupyter_ascending.requests.client_lib.requests.post",
                side_effect=requests.exceptions.ConnectionError("down"),
            ) as mock_post,
    ):
        with pytest.raises(RequestFailure):
            request_notebook_command(SyncRequest(file_name="a.sync.py",
                                                 contents="x=1"),
                                     retry_delay=0.5)

    assert mock_post.call_count == 1
    assert mock_post.call_args[1]["timeout"] == pytest.approx(2.0)
    mock_sleep.assert_not_called()
