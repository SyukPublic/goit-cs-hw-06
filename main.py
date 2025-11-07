# -*- coding: utf-8 -*-"

"""
Web Application
"""

from __future__ import annotations

import dataclasses
import datetime
import dotenv
import logging
import mimetypes
import os
import pathlib
import signal
import socket
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from multiprocessing import Process, Event, Queue
from pymongo import MongoClient
from pymongo.errors import PyMongoError, ConnectionFailure
from threading import Thread


# ======================================================  CONFIG  ======================================================


dotenv_config = dotenv.dotenv_values(".env")
config: dict[str, str | int | pathlib.Path] = {
    "base_html_path": pathlib.Path(__file__).parent / "html",
    "base_assets_path": pathlib.Path(__file__).parent / "html" / "assets",
    "http_host": os.getenv('HTTP_HOST', default=dotenv_config["HTTP_HOST"]),
    "http_port": int(os.getenv('HTTP_PORT', default=dotenv_config["HTTP_PORT"])),
    "socket_host": os.getenv('SOCKET_HOST', default=dotenv_config["SOCKET_HOST"]),
    "socket_port": int(os.getenv('SOCKET_PORT', default=dotenv_config["SOCKET_PORT"])),
    "socket_chunk_size": int(os.getenv('SOCKET_CHUNK_SIZE', default=dotenv_config["SOCKET_CHUNK_SIZE"])),
    "socket_max_workers": int(os.getenv('SOCKET_MAX_WORKERS', default=dotenv_config["SOCKET_MAX_WORKERS"])),
    "mongodb_uri": os.getenv(
        'MONGODB_URI',
        default="{schema}://{username}:{password}@{host}{port}/?authSource={authsource}".format(
            schema=dotenv_config['MONGODB_SCHEMA'],
            username=dotenv_config['MONGODB_USERNAME'],
            password=dotenv_config['MONGODB_PASSWORD'],
            host=dotenv_config['MONGODB_HOST'],
            port=":{port}".format(port=int(dotenv_config['MONGODB_PORT'])) if dotenv_config['MONGODB_PORT'] else '',
            authsource=dotenv_config['MONGODB_AUTHSOURCE'],
        ),
    ),
    "mongodb_dbname": os.getenv('MONGODB_DBNAME', default=dotenv_config['MONGODB_DBNAME']),
    "mongodb_select_timeout": int(os.getenv('MONGODB_SELECT_TIMEOUT', default=dotenv_config['MONGODB_SELECT_TIMEOUT'])),
}

# ==================================================  MONGO DB WRITER  =================================================


def write_data_to_db(data: dict[str, str]) -> None:
    """
    Write data to MongoDB

    :param data: Received data as dictionary
    """
    logger = logging.getLogger("mongodb.writer")

    try:
        with MongoClient(config["mongodb_uri"], serverSelectionTimeoutMS=config["mongodb_select_timeout"]) as client:
            # Connection check
            client.admin.command("ping")
            logger.info("Connection to MongoDB established")

            db = client[config["mongodb_dbname"]]
            collection = db["messages"]

            # Add datetime to the data
            data.update(date=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
            # Write message data
            result = collection.insert_one(data)
            logger.info(f"Message written with an _id: {result.inserted_id}")
    except ConnectionFailure:
        logger.error("Failed to connect to MongoDB")
    except PyMongoError as e:
        logger.error(f"MongoDB error: {e}")
    except Exception as e:
        logger.error(f"Unexpected error: {e}")
    finally:
        logger.info("Connection to MongoDB closed")

# ====================================================  HTTP SERVER  ===================================================


class HttpHandler(BaseHTTPRequestHandler):

    # Logger initialization: Shared logger for all instances
    logger = logging.getLogger("http.server")

    def log_message(self, format_str: str, *args) -> None:
        """
        Logs an arbitrary message
        """
        self.__class__.logger.info(F"{self.client_address[0]} - - {format_str % args}")

    def log_error(self, format_str: str, *args) -> None:
        """
        Logs an arbitrary error message
        """
        self.__class__.logger.error(F"{self.client_address[0]} - - {format_str % args}")

    def do_POST(self) -> None:
        """
        Processing a POST HTTP request
        """
        route = urllib.parse.urlparse(self.path).path
        match route:
            case "/message":
                data = self.rfile.read(int(self.headers['Content-Length']))
                # Send data to UDP Server
                try:
                    client_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    client_socket.sendto(data, (config["socket_host"], config["socket_port"]))
                    client_socket.close()
                except socket.error as e:
                    self.log_error(f"Failed to send data to UDP Server: {e}")
                except Exception as e:
                    self.log_error(str(e))

                self.send_response(302)
                self.send_header('Location', '/')
                self.end_headers()
            case _:
                self.send_html_file('error.html', 404)

    def do_GET(self):
        """
        Processing a GET HTTP request
        """
        route = urllib.parse.urlparse(self.path).path
        match route:
            case "/":
                self.send_html_file('index.html')
            case "/message":
                self.send_html_file('message.html')
            case _:
                asset_file = config["base_assets_path"].joinpath(route[1:])
                if asset_file.exists():
                    self.send_static(asset_file)
                else:
                    self.send_html_file('error.html', 404)

    def send_html_file(self, filename: str, status: int = 200) -> None:
        """
        Sending the contents of the given HTML file in response to the request.

        :param filename: HTML file name
        :param status: HTTP status
        """
        self.send_response(status)
        self.send_header('Content-type', 'text/html')
        self.end_headers()
        with open(config["base_html_path"] / filename, 'rb') as fd:
            self.wfile.write(fd.read())

    def send_static(self, filename: pathlib.Path) -> None:
        """
        Sending the contents of the given asset file in response to the request.

        :param filename: Asset file name
        """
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
    """
    Run HTTP server until stop event is set.

    :param stop_event: Stop server event
    :param ready_queue: Server ready queue
    """

    if sys.platform != 'win32':
        signal.signal(signal.SIGINT, signal.SIG_IGN)

    logger_init(name=__name__)
    logger = logging.getLogger("http.server")

    httpd = ThreadingHTTPServer((config["http_host"], config["http_port"]), HttpHandler)  # noqa
    bind_host, bind_port = httpd.server_address  # type: ignore[assignment]
    logger.info(f"HTTP Server started on http://{bind_host}:{bind_port}")
    ready_queue.put((bind_host, bind_port))

    def _is_httpd_alive() -> bool:
        """
        Check whether the server can still accept connections.
        """
        return (
            not getattr(httpd, "_BaseServer__shutdown_request", False)
            and hasattr(httpd, "socket")
            and not getattr(httpd.socket, "_closed", True)
        )

    def _stop_watcher():
        """
        Stop event watcher. Shutdown HTTP server if stop event received.
        """
        stop_event.wait()
        logger.warning("Stop signal received, stopping the HTTP Server...")
        if _is_httpd_alive():
            httpd.shutdown()

    watcher = Thread(target=_stop_watcher, name="stop-watcher", daemon=True)
    watcher.start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.warning("Keyboard Interrupt received")
    except Exception as e:
        logger.error(e)
    finally:
        logger.info("Stopping the HTTP Server...")
        if _is_httpd_alive():
            httpd.server_close()
        logger.info("HTTP Server stopped")

# ====================================================  UDP SERVER  ====================================================


def handle_datagram(data: bytes, addr: tuple[str, int]) -> None:
    """
    Handler for a single UDP message (in the thread pool).

    :param data: Received data
    :param addr: Sender address
    """
    logger = logging.getLogger("udp.server")
    try:
        logger.info(f"Processing message from {addr}")
        form_data_dict: dict[str, list[str]] = urllib.parse.parse_qs(data.decode('utf-8'))
        data_dict: dict[str, str] = {key:value[0] if len(value) > 0 else '' for key, value in form_data_dict.items()}
        logger.info(f"Received: {"; ".join([f"{key}={value}" for key, value in data_dict.items()])}")
        write_data_to_db(data_dict)
    except Exception as e:
        logger.error(e)


def run_udp_server(stop_event: Event, ready_queue: Queue) -> None:  # noqa
    """
    Run UDP server until stop_event is set.

    :param stop_event: Stop server event
    :param ready_queue: Server ready queue
    """

    if sys.platform != 'win32':
        signal.signal(signal.SIGINT, signal.SIG_IGN)

    logger_init(name=__name__)
    logger = logging.getLogger("udp.server")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as socketd:
        try:
            # Don’t block for too long — so we have a chance to check the stop_event
            socketd.settimeout(0.5)
            socketd.bind((config["socket_host"], config["socket_port"]))
            bind_host, bind_port = socketd.getsockname()
            logger.info(f"UDP Server started on udp://{bind_host}:{bind_port}/")
            ready_queue.put((bind_host, bind_port))

            # Thread pool for message processing
            with ThreadPoolExecutor(max_workers=config["socket_max_workers"], thread_name_prefix="udp-worker") as pool:
                while not stop_event.is_set():
                    try:
                        data, addr = socketd.recvfrom(config["socket_chunk_size"])
                    except socket.timeout:
                        # Proceed to checking the stop_event
                        continue
                    except OSError:
                        # Socket closed or error occurred - terminating
                        break
                    # Processing a single message
                    pool.submit(handle_datagram, data, addr)
        except KeyboardInterrupt:
            logger.warning("Keyboard Interrupt received")
        except Exception as e:
            logger.error(e)
        finally:
            logger.info("UDP the HTTP Server...")

    logger.info("UDP Server stopped")

# ==================================================  PROCESS HANDLER  =================================================


@dataclasses.dataclass
class ServerProcessHandler:
    """
    Wrapper to manage the child server process.
    """
    process: Process
    stop_event: Event  # noqa
    schema: str
    address: tuple[str, int]

    @property
    def url(self) -> str:
        """
        Return server process URL
        """
        host, port = self.address
        return f"{self.schema}://{host}:{port}"

    def stop(self, timeout: float = 10.0) -> None:
        """
        Signal server process to stop and wait for process to exit.

        :param timeout: wait timeout in seconds
        """
        if self.process.is_alive():
            self.stop_event.set()
            self.process.join(timeout=timeout)
        # hard kill as a last resort
        if self.process.is_alive():
            self.process.kill()
            self.process.join()

    def wait(self, timeout: float | None = None) -> int:
        """
        Block until the server process exits. Return its exitcode.

        :param timeout: wait timeout in seconds
        """
        self.process.join(timeout=timeout)
        return self.process.exitcode if self.process.exitcode is not None else 0

    # Context Manager
    def __enter__(self) -> ServerProcessHandler:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        # Always try to stop the server gracefully
        self.stop()


def http_server() -> ServerProcessHandler:
    """
    Start a threaded HTTP server in a separate process.

    :return: Process handler wrapper
    """
    ready_queue: Queue = Queue(maxsize=1)
    stop_event = Event()

    process = Process(target=run_http_server, args=(stop_event, ready_queue), name="http-server", daemon=False)
    process.start()

    # wait until child reports address
    bind_host, bind_port = ready_queue.get()

    return ServerProcessHandler(process=process, stop_event=stop_event, schema="http", address=(bind_host, bind_port))


def socket_server() -> ServerProcessHandler:
    """
    Start a threaded UDP server in a separate process.

    :return: Process handler wrapper
    """
    ready_queue: Queue = Queue(maxsize=1)
    stop_event = Event()

    process = Process(target=run_udp_server, args=(stop_event, ready_queue), name="udp-server", daemon=False)
    process.start()

    # wait until child reports address
    bind_host, bind_port = ready_queue.get()

    return ServerProcessHandler(process=process, stop_event=stop_event, schema="udp", address=(bind_host, bind_port))

# ===================================================  LOGGER HELPER  ==================================================


def logger_init(name: str | None = None) -> logging.Logger:
    """
    Initialization of the console logger.

    :return: logger instance
    """
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(
        logging.Formatter("%(asctime)s %(processName)s %(threadName)s %(levelname)s %(message)s")
    )
    logging.basicConfig(level=logging.INFO, handlers=[console_handler])
    return logging.getLogger(name or __name__)

# ==================================================  PROCESS RUNNER  ==================================================


def main() -> None:
    logger_init(name=__name__)
    logger = logging.getLogger("main.app")

    socketd_handler = socket_server()
    logger.info(f"Serving SOCKET at {socketd_handler.url} (PID={socketd_handler.process.pid})")

    httpd_handler = http_server()
    logger.info(f"Serving HTTP at {httpd_handler.url} (PID={httpd_handler.process.pid})")

    # Graceful shutdown on Ctrl+C / SIGTERM: forward to child
    def _shutdown_handler(signum, frame):
        logger.warning(f"Signal {signum} received, stopping server...")
        httpd_handler.stop()
        socketd_handler.stop()

    # SIGINT always exists; SIGTERM may be absent on Windows
    signal.signal(signal.SIGINT, _shutdown_handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown_handler)

    # The parent process is blocked until the child process finishes.
    # It will be unblocked when the server stops on its own or is stopped by a signal.
    with socketd_handler:
        with httpd_handler:
            exit_code = httpd_handler.wait()
            logger.info(f"Child HTTP Server exited with code {exit_code}")
        logger.info(f"Child SOCKET Server exited with code {exit_code}")

    logger.info("Main App closed")


if __name__ == "__main__":
    main()
