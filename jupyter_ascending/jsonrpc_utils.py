import uuid
import orjson as json

from typing import Any, Callable, Optional, Union
from loguru import logger


class Result:
    pass


class Success(Result):

    def __init__(self, result: Any = None):
        self.result = result


class Error(Result):

    def __init__(self, code: int, message: str, data: Any = None):
        self.code = code
        self.message = message
        self.data = data


class JsonRpcError:

    def __init__(self, code: int, message: str, data: Any, id: Any):
        self.code = code
        self.message = message
        self.data = data
        self.id = id


class Ok:

    def __init__(self, result: Any, id: Any):
        self.result = result
        self.id = id


class ServerMethods:
    """
    Wrapper to make some things a bit nicer around jsonrpcserver.methods.Methods
    """

    def __init__(self):
        self.items = {}

    def add(self, f: Callable) -> Callable:
        self.items[f.__name__] = f
        return f

    def __getitem__(self, method_name: str) -> Callable:
        return self.items[method_name]

    def __contains__(self, method_name: str) -> bool:
        return method_name in self.items


_default_methods = ServerMethods()


def method(func: Callable) -> Callable:
    """Decorator to register a function as a JSON-RPC method."""
    return _default_methods.add(func)


def _encode_result(res: Any, req_id: Any) -> str:
    if isinstance(res, Success):
        return json.dumps({
            "jsonrpc": "2.0",
            "result": res.result,
            "id": req_id
        }).decode("utf-8")
    elif isinstance(res, Error):
        return _error_response(res.code, res.message, req_id, res.data)
    else:
        return json.dumps({
            "jsonrpc": "2.0",
            "result": res,
            "id": req_id
        }).decode("utf-8")


def _parse_request(request_str: str, method_dict: ServerMethods):

    try:
        req = json.loads(request_str)
    except json.JSONDecodeError:
        err = _error_response(-32700, "Parse error")
        return None, err

    if not isinstance(req, dict):
        err = _error_response(-32600, "Invalid Request", None)
        return None, err

    req_id = req.get("id")

    params = req.get("params", [])
    if params is None:
        params = []

    method_name = req.get("method")
    if not isinstance(method_name, str) or method_name not in method_dict:
        err = _error_response(-32601, "Method not found", req_id)
        return None, err

    func = method_dict[method_name]

    return (func, params, req_id, method_name), None


def _error_response(code: int,
                    message: str,
                    req_id: Any = None,
                    data: Any = None) -> str:
    return json.dumps({
        "jsonrpc": "2.0",
        "error": {
            "code": code,
            "message": message,
            "data": data if data is not None else None,
        },
        "id": req_id
    }).decode("utf-8")


def dispatch(request_str: str, methods: Optional[ServerMethods] = None) -> str:
    method_dict = methods if methods is not None else _default_methods
    parsed, err = _parse_request(request_str, method_dict)

    if err is not None:
        return err

    func, params, req_id, method_name = parsed
    try:
        if isinstance(params, dict):
            res = func(**params)
        elif isinstance(params, list):
            res = func(*params)
        else:
            res = func(params)
        return _encode_result(res, req_id)

    except Exception as e:
        logger.opt(
            exception=True).error(f"Error in method '{method_name}': {e}")
        return _error_response(-32603, "Internal error", req_id, str(e))


async def async_dispatch(request_str: str,
                         methods: Optional[ServerMethods] = None) -> str:
    method_dict = methods if methods is not None else _default_methods
    parsed, err = _parse_request(request_str, method_dict)

    if err is not None:
        return err

    func, params, req_id, method_name = parsed
    try:
        if isinstance(params, dict):
            res = await func(**params)
        elif isinstance(params, list):
            res = await func(*params)
        else:
            res = await func(params)
        return _encode_result(res, req_id)

    except Exception as e:
        logger.opt(
            exception=True).error(f"Error in method '{method_name}': {e}")
        return _error_response(-32603, "Internal error", req_id, str(e))


def request(method_name: str, params: Any = None) -> dict[str, Any]:
    """Builds a JOSN-RPC request payload."""
    req = {"jsonrpc": "2.0", "method": method_name, "id": str(uuid.uuid4())}
    if params is not None:
        req["params"] = params
    return req


def parse(response_dict: dict[str, Any]) -> Union[Ok, JsonRpcError]:
    """Parse a JSON-RPC request payload into an Ok or JsonRpcError"""
    if "error" in response_dict:
        err = response_dict["error"]
        return JsonRpcError(err.get("code"), err.get("message"),
                            err.get("data"), response_dict.get("id"))
    return Ok(response_dict.get("result"), response_dict.get("id"))
