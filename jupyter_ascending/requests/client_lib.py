from typing import TypeVar, Union

import attr
import time
import requests

from ..jsonrpc_utils import Ok
from ..jsonrpc_utils import parse, request

from jupyter_ascending._environment import EXECUTE_HOST_URL
from jupyter_ascending.handlers.server_extension import perform_notebook_request
from jupyter_ascending.json_requests import JsonBaseRequest, SyncRequest, GetStatusRequest, InterruptRequest

GenericJsonRequest = TypeVar("GenericJsonRequest", bound=JsonBaseRequest)

_IDEMPOTENT_REQUESTS = (SyncRequest, GetStatusRequest, InterruptRequest)


class RequestFailure(Exception):
    pass


def request_notebook_command(json_request: GenericJsonRequest,
                             max_tries: int = 5,
                             retry_delay: float = 0.5) -> None:
    """This is a command to be used by the client libraries to send a command to this server.

    It calls unpacks the JsonRequest and calls `perform_notebook_request` defined above."""
    json = request(
        perform_notebook_request.__name__,
        params=dict(
            command_name=type(json_request).__name__,
            notebook_path=json_request.file_name,
            data=attr.asdict(json_request),
        ),
    )

    end = time.monotonic() + 15.0
    error: Union[Exception, None] = None
    timeout = 7.0

    for attempt in range(max_tries + 1):
        remaining_time = end - time.monotonic()
        if remaining_time <= 0.0:
            break

        try:
            attempt_timeout = min(timeout, remaining_time)
            response = requests.post(EXECUTE_HOST_URL,
                                     json=json,
                                     timeout=attempt_timeout)
            response.raise_for_status()
            result = parse(response.json())

            if isinstance(result, Ok):
                return

            error_msg = f"JSONRPC request returned as failure: {result.message}"
            raise RequestFailure(error_msg)

        except requests.exceptions.ConnectionError as e:
            error = RequestFailure(
                "Unable to connect to server. Perhaps notebook is not running?"
            )

        except requests.exceptions.Timeout as e:
            raise RequestFailure(
                "Request timed out. Perhaps notebook is not running?") from e

        except requests.exceptions.HTTPError as e:
            if e.response.status_code < 500:
                raise RequestFailure(
                    "Unable to process request. Is jupyter-ascending installed in the server's python environment? Perhaps something else is running on this port?"
                ) from e
            elif e.response.status_code >= 500:
                if not isinstance(json_request, _IDEMPOTENT_REQUESTS):
                    raise RequestFailure(
                        f"Server error (HTTP {e.response.status_code}); not retrying because request is not idempotent."
                    )
                error = RequestFailure(
                    f"Server error (HTTP {e.response.status_code}), retrying..."
                )

        if attempt < max_tries:
            remaining_time = end - time.monotonic()
            if remaining_time <= retry_delay:
                break
            time.sleep(retry_delay)

    raise error or RequestFailure(
        "Request failed after multiple attempts, but no exception was raised.")
