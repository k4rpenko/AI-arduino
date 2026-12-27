import json
import logging
import os
import threading
import time

import serial
from serial.tools import list_ports
from mcp.server.mcpserver import MCPServer
from body import prepare

server = MCPServer("Lumo")
board = None
lock = threading.Lock()


def port():
    if os.getenv("ARDUINO_PORT"):
        return os.environ["ARDUINO_PORT"]
    ports = [p.device for p in list_ports.comports()
             if (p.vid, p.pid) == (0x1A86, 0x7523)]
    if len(ports) != 1:
        raise ValueError("Set ARDUINO_PORT to the Uno COM port")
    return ports[0]


@server.tool()
def arduino(command: dict) -> str:
    """Exchange one newline-delimited message, with no automatic action retries."""
    global board
    with lock:
        try:
            cmd = prepare(command)
            payload = json.dumps(cmd, separators=(",", ":"), allow_nan=False).encode("ascii")
            if board is None:
                if cmd["device"] != "state":
                    return "ERR State required"
                board = serial.Serial(port(), 115200, timeout=1.5, write_timeout=1)
                time.sleep(2.5)
            board.reset_input_buffer()
            board.write(payload + b"\n")
            reply = board.read_until(b"\n", 512)
            if not reply.endswith(b"\n"):
                return "ERR No ACK"
            return reply.decode("ascii").strip() or "ERR Empty response"
        except (ValueError, OSError) as exc:
            if isinstance(exc, OSError) and board is not None:
                board.close()
                board = None
            return "ERR " + str(exc)


if __name__ == "__main__":
    logging.disable(logging.INFO)
    try:
        server.run(transport="stdio")
    finally:
        if board is not None:
            board.close()
