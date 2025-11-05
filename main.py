# -*- coding: utf-8 -*-"

"""
Web Application
"""

import dataclasses
import logging
import mimetypes
import pathlib
import signal
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from multiprocessing import Process, Event, Queue
from threading import Thread


from logger import logger_init


HTTP_HOST = ""
HTTP_PORT = 3000
BASE_HTML_PATH = pathlib.Path(__file__).parent / "html"
BASE_ASSETS_PATH = pathlib.Path(__file__).parent / "html" / "assets"


class HttpHandler(BaseHTTPRequestHandler):

    # Logger initialization: Shared logger for all instances
    logger = logging.getLogger("http.server")

    def log_message(self, format_str: str, *args) -> None:
        self.__class__.logger.info(F"{self.client_address[0]} - - {format_str % args}")

    def log_error(self, format_str: str, *args) -> None:
        self.__class__.logger.error(F"{self.client_address[0]} - - {format_str % args}")

    def do_POST(self):
        data = self.rfile.read(int(self.headers['Content-Length']))
        data_dict = urllib.parse.parse_qs(data.decode())
        self.log_message(
            f"FORM DATA: {"; ".join([f"{key}={value[0] if len(value) > 0 else ''}" for key, value in data_dict.items()])}"
        )
        self.send_response(302)
        self.send_header('Location', '/')
        self.end_headers()

    def do_GET(self):
        route = urllib.parse.urlparse(self.path).path
        match route:
            case "/":
                self.send_html_file('index.html')
            case "/message.html":
                self.send_html_file('message.html')
            case _:
                asset_file = BASE_ASSETS_PATH.joinpath(route[1:])
                if asset_file.exists():
                    self.send_static(asset_file)
                else:
                    self.send_html_file('error.html', 404)

    def send_html_file(self, filename, status=200):
        self.send_response(status)
        self.send_header('Content-type', 'text/html')
        self.end_headers()
        with open(BASE_HTML_PATH / filename, 'rb') as fd:
            self.wfile.write(fd.read())

    def send_static(self, filename: pathlib.Path) -> None:
        self.send_response(200)
        mt = mimetypes.guess_type(self.path)
        if mt:
            self.send_header("Content-type", mt[0])
        else:
            self.send_header("Content-type", 'text/plain')
        self.end_headers()
        with open(filename, 'rb') as file:
            self.wfile.write(file.read())


def run_http_server(stop_event: Event, ready_queue: Queue) -> None:  # noqa

    logger_init(name=__name__)
    logger = logging.getLogger("http.server")

    httpd = ThreadingHTTPServer((HTTP_HOST, HTTP_PORT), HttpHandler)  # noqa
    bind_host, bind_port = httpd.server_address  # type: ignore[assignment]
    logger.info(f"HTTP Server started on http://{bind_host}:{bind_port}")
    ready_queue.put((bind_host, bind_port))

    def _stop_watcher():
        stop_event.wait()
        logger.info("Stop signal received, stopping the HTTP Server...")
        httpd.shutdown()

    watcher = Thread(target=_stop_watcher, name="stop-watcher", daemon=True)
    watcher.start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("Keyboard Interrupt received")
    except Exception as e:
        logger.error(e)
    finally:
        logger.info("Stopping the HTTP Server...")
        httpd.server_close()
        logger.info("HTTP Server stopped")


@dataclasses.dataclass
class ServerProcessHandler:
    """
    Wrapper to manage the child server process.
    """
    process: Process
    stop_event: Event  # noqa
    address: tuple[str, int]

    def stop(self, timeout: float = 10.0) -> None:
        """Signal server to stop and wait for process to exit."""
        if self.process.is_alive():
            self.stop_event.set()
            self.process.join(timeout=timeout)
        if self.process.is_alive():  # hard kill as a last resort
            self.process.kill()
            self.process.join()

    def wait(self, timeout: float | None = None) -> int:
        """Block until the server process exits; return its exitcode."""
        self.process.join(timeout=timeout)
        return self.process.exitcode if self.process.exitcode is not None else 0


def http_server() -> ServerProcessHandler:
    ready_queue: Queue = Queue(maxsize=1)
    stop_event = Event()

    process = Process(target=run_http_server, args=(stop_event, ready_queue), name="http-server", daemon=False)
    process.start()

    # wait until child reports address
    bind_host, bind_port = ready_queue.get()

    return ServerProcessHandler(process=process, stop_event=stop_event, address=(bind_host, bind_port))

if __name__ == "__main__":
    logger_init(name=__name__)
    logger = logging.getLogger("main.app")

    httpd_handler = http_server()
    # Graceful shutdown on Ctrl+C / SIGTERM: forward to child
    def _shutdown_handler(signum, frame):
        print(f"\nSignal {signum} received, stopping server...")
        httpd_handler.stop()

    # SIGINT always exists; SIGTERM may be absent on Windows
    signal.signal(signal.SIGINT, _shutdown_handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown_handler)

    # The parent process is blocked until the child process finishes.
    # It will be unblocked when the server stops on its own or is stopped by a signal.
    exit_code = httpd_handler.wait()
    logger.info(f"Child server exited with code {exit_code}")

    logger.info("Main App closed")
