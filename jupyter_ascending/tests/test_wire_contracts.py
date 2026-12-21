from unittest import mock

import orjson
import pytest

from jupyter_ascending.handlers import jupyter_notebook
from jupyter_ascending.notebook.data_types import JupyterCell
from jupyter_ascending.json_requests import ExecuteRequest, SyncRequest

from jupyter_ascending.jsonrpc_utils import (Error, Success, Ok, JsonRpcError,
                                             ServerMethods, dispatch,
                                             async_dispatch, parse, request)


def _dumps(payload: dict):
    return orjson.dumps(payload).decode("utf-8")


def _parse_raw(raw_response: str):
    return parse(orjson.loads(raw_response))


def test_jupyter_cell_from_dict_evolution():
    cell = JupyterCell.from_dict({
        "cell_type": "markdown",
        "index": 0,
        "source": ["# Hello"],
        "attachments": {
            "img.png": "base64data"
        },
        "metadata": {
            "collapsed": False
        },
        "future_v5_fields": 123,
    })
    assert cell.cell_type == "markdown"
    assert cell.index == 0
    assert cell.source == ("# Hello", )
    assert cell.output is None  # backward compatibility

    with pytest.raises(TypeError):
        JupyterCell.from_dict({
            "index": 0,
            "source": ["x = 1"]
        })  # missing cell_type


def test_sync_wire_boundary_allowlist_and_tolerance():
    jupyter_notebook._merge_complete_event.clear()
    comm = mock.MagicMock()
    comm.send.side_effect = lambda _: jupyter_notebook._merge_complete_event.set(
    )

    jupyter_result = {
        "cells": [{
            "cell_type": "markdown",
            "source": "# Hello",
            "metadata": {
                "foo": "bar"
            },
            "outputs": [],
            "attachments": {
                "img.png": "huge"
            },
            "future_key": True
        }]
    }
    jupyter_notebook.update_cell_contents(comm, jupyter_result)

    sent_payload = comm.send.call_args[0][0]
    assert sent_payload["command"] == "start_sync_notebook"
    assert set(sent_payload["cells"][0].keys()) == {
        "index", "cell_type", "source", "output"
    }

    merge_comm = mock.MagicMock()
    jupyter_notebook.merge_notebooks(
        merge_comm, {
            "javascript_cells": [{
                "cell_type": "code",
                "source": "x = 1"
            }],
            "new_notebook": [{
                "index": 0,
                "cell_type": "code",
                "source": "x = 1",
                "attachments": {
                    "img.png": "data"
                },
                "future_v5_fields": 99,
            }]
        })
    sent_commands = [
        call.args[0]["command"] for call in merge_comm.send.call_args_list
    ]
    assert sent_commands[-1] == "finish_merge"


@pytest.mark.asyncio
async def test_dispatch_and_async_dispatch_success_and_error():
    sync_methods = ServerMethods()
    async_methods = ServerMethods()

    @sync_methods.add
    def add(a, b):
        return Success(a + b)

    @sync_methods.add
    def fail_app():
        return Error(42, "Application error", {"reason": "bad input"})

    @async_methods.add
    async def add(a, b):
        return Success(a + b)

    @async_methods.add
    async def fail_app():
        return Error(42, "Application error", {"reason": "bad input"})

    dict_req = _dumps(request("add", params={"a": 2, "b": 3}))
    list_req = _dumps(request("add", params=[2, 3]))
    err_req = _dumps(request("fail_app"))

    for req_str in (dict_req, list_req):
        sync_res = _parse_raw(dispatch(req_str, methods=sync_methods))
        async_res = _parse_raw(await async_dispatch(req_str,
                                                    methods=async_methods))
        assert isinstance(sync_res, Ok) and sync_res.result == 5
        assert isinstance(async_res, Ok) and async_res.result == 5

    sync_err = _parse_raw(dispatch(err_req, methods=sync_methods))
    async_err = _parse_raw(await async_dispatch(err_req,
                                                methods=async_methods))
    for res in (sync_err, async_err):
        assert isinstance(res, JsonRpcError)
        assert res.code == 42
        assert res.message == "Application error"
        assert res.data == {"reason": "bad input"}


@pytest.mark.asyncio
async def test_dispatch_and_async_dispatch_wire_errors():
    sync_methods = ServerMethods()
    async_methods = ServerMethods()

    @sync_methods.add
    def boom():
        raise RuntimeError("Boom!")

    @async_methods.add
    async def boom():
        raise RuntimeError("Boom!")

    case = [
        ("{bad json", -32700, None, None),
        ("[1, 2, 3]", -32600, None, None),
        (_dumps({
            "jsonrpc": "2.0",
            "method": "nope",
            "id": "req-1"
        }), -32601, "req-1", None),
        (_dumps({
            "jsonrpc": "2.0",
            "method": "boom",
            "id": "req-2"
        }), -32603, "req-2", "Boom!"),
    ]

    for raw_req, expected_code, expected_id, expected_data in case:
        sync_res = _parse_raw(dispatch(raw_req, methods=sync_methods))
        async_res = _parse_raw(await async_dispatch(raw_req,
                                                    methods=async_methods))
        for res in (sync_res, async_res):
            assert isinstance(res, JsonRpcError)
            assert res.code == expected_code
            assert res.id == expected_id
            assert res.data == expected_data


def test_json_request_from_dict_evolution():
    sync_req = SyncRequest.from_dict({
        "file_name": "notebook.py",
        "contents": "x = 1",
        "sync_id": "future_field-123",
    })
    assert sync_req == SyncRequest(file_name="notebook.py", contents="x = 1")

    exec_req = ExecuteRequest.from_dict({
        "file_name": "notebook.py",
        "cell_index": 2,
    })
    assert exec_req == ExecuteRequest(
        file_name="notebook.py",
        cell_index=2,
        contents=None,
    )

    with pytest.raises(TypeError):
        ExecuteRequest.from_dict({"file_name": "notebook.py"})
