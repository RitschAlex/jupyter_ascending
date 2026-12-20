from pathlib import Path
from typing import Any
from typing import Dict
from typing import Optional

from loguru import logger
from asyncio import TimeoutError
from aiohttp import ClientSession, ClientTimeout, ClientConnectorError

from ..jsonrpc_utils import parse, request, method
from ..jsonrpc_utils import async_dispatch as dispatch
from ..jsonrpc_utils import Ok, Error, Success, Result

from jupyter_ascending._environment import SYNC_EXTENSION
from jupyter_ascending.errors import UnableToFindNotebookException
from jupyter_ascending.functional import get_matching_tail_tokens

from jupyter_server.utils import url_path_join
from jupyter_server.auth.decorator import allow_unauthenticated
from jupyter_server.base.handlers import JupyterHandler as IPythonHandler

_REGISTERED_SERVERS: Dict[str, int] = {}


def _clear_registered_servers():
    global _REGISTERED_SERVERS

    _REGISTERED_SERVERS = {}


class JupyterAscendingHandler(IPythonHandler):

    def check_xsrf_cookie(self):
        """Disable XSRF cookie checking on this request type"""
        return

    def check_origin(self):
        """Disable origin checking on this request type"""
        return True

    @allow_unauthenticated
    async def post(self) -> None:
        """We receive commands as HTTP POST requests.

        NOTE: authentication is disabled on this endpoint!!!

        It is critical that this doesn't block the main server thread,
        or you'll get a deadlock in the notebook kernel thread as it processes
        this request. Thus the usage of `asyncio`.
        """
        request = self.request.body.decode()
        response = await dispatch(request)
        logger.info("Got Response:\n\t\t{}", response)
        self.write(str(response))


def load_extension(nb_server_app):
    """
    Called when the extension is loaded.

    Args:
        nb_server_app (NotebookWebApplication): handle to the Notebook webserver instance.
    """
    web_app = nb_server_app.web_app
    host_pattern = ".*$"
    route_pattern = url_path_join(web_app.settings["base_url"],
                                  "/jupyter_ascending")
    web_app.add_handlers(host_pattern,
                         [(route_pattern, JupyterAscendingHandler)])


@method
async def register_notebook_server(notebook_path: str,
                                   port_number: int) -> Result:
    logger.info("Registering notebook {notebook} on port {port}",
                notebook=notebook_path,
                port=port_number)

    _REGISTERED_SERVERS[notebook_path] = port_number

    logger.debug("Updated notebook mappings: {}", _REGISTERED_SERVERS)
    return Success()


@method
async def perform_notebook_request(notebook_path: str, command_name: str,
                                   data: Dict[str, Any]) -> Result:
    """Receives a command from the client library, picks the notebook that matches
    the filepath, and forwards the command along to that notebook."""

    logger.debug("Performing notebook request... ")
    try:
        registered_name, notebook_port = _find_notebook_server(notebook_path)
        notebook_server = _make_url(notebook_port)

    except UnableToFindNotebookException as e:
        message = f"""\
Unable to find a paired notebook for {notebook_path} in registered notebooks: {_REGISTERED_SERVERS}.
Either a properly named notebook (ending in .{SYNC_EXTENSION}.ipynb) is not running, or it didn't register properly for some reason.

Exception details:
{e}"""

        logger.warning(message)
        return Error(1, message)

    timeout = ClientTimeout(total=6.0)
    try:
        async with ClientSession() as session:
            json = request(command_name, params=dict(data=data))
            async with session.post(notebook_server,
                                    json=json,
                                    timeout=timeout) as response:
                response = parse(await response.json())

        if not isinstance(response, Ok):
            message = f"Notebook server at {notebook_server} returned an error: {response.message}"
            logger.warning(message)
            return Error(1, message)

        return Success()

    except ClientConnectorError as e:
        # Dead port, compare and delete
        if _REGISTERED_SERVERS.get(registered_name) == notebook_port:
            _REGISTERED_SERVERS.pop(registered_name, None)
            logger.warning(
                "Notebook server at {} is dead, removing from registered servers",
                notebook_server)
        return Error(
            1,
            f"Unable to connect to notebook server at {notebook_server}: {e}")

    except TimeoutError as e:
        message = f"Timeout while trying to connect to notebook server at {notebook_server}: {e}"
        logger.warning(message)
        return Error(1, message)


def _make_url(notebook_port: int):
    return f"http://localhost:{notebook_port}/nbclassic"


def _find_notebook_server(notebook_str: str) -> tuple[str, int]:
    """Get the URL to the server running on the Jupyter notebook that best matches this filename."""
    # Normalize to notebook path
    notebook_str = notebook_str.replace(f".{SYNC_EXTENSION}.py",
                                        f".{SYNC_EXTENSION}.ipynb")
    logger.debug("Finding server for notebook_str, script_path: {}",
                 notebook_str)

    notebook_path = Path(notebook_str)

    def get_score_for_name(registered_name: str) -> int:
        """
        Note that it is matching on parts of a path

        Returns the consecutive count of matching parts of a path, from the end toward the start.

        registered ['tmp', 'notebooks', 'myfile.py']
        notebook   ['opt', 'notebooks', 'myfile.py']
         -> 2

        registered ['a', 'b', 'c']
        notebook   ['a', 'b', 'd']
         -> 0

        """
        return len(
            get_matching_tail_tokens(notebook_path.parts,
                                     Path(registered_name).parts))

    score_by_name = {
        x: get_score_for_name(x)
        for x in _REGISTERED_SERVERS.keys()
    }

    if len(score_by_name) == 0:
        raise UnableToFindNotebookException(f"No registered notebooks")

    max_score = max(score_by_name.values())

    if max_score <= 0:
        raise UnableToFindNotebookException(
            f"Could not find server for notebook_str: {notebook_str}")

    # Only found one reasonable notebook.
    best_scores = [k for k, v in score_by_name.items() if v == max_score]

    if len(best_scores) == 1:
        notebook_port = _REGISTERED_SERVERS[best_scores[0]]

        logger.debug("Found server at port {}", notebook_port)
        return (best_scores[0], notebook_port)
    else:
        raise UnableToFindNotebookException(
            f"Could not find server for notebook_str: {notebook_str}")


def get_server_for_notebook(notebook_str: str) -> str:
    _, notebook_port = _find_notebook_server(notebook_str)
    return _make_url(notebook_port)
