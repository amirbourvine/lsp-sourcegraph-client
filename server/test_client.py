import subprocess
import json
import time
import sys

def read_lsp_message(stream):
    """Read one complete LSP message (headers + body) from the stream."""
    headers = {}
    while True:
        line = stream.readline()
        if not line:
            return None
        line = line.strip()
        if line == "":
            break
        key, value = line.split(":", 1)
        headers[key.strip()] = value.strip()
    if "Content-Length" in headers:
        length = int(headers["Content-Length"])
        body = stream.read(length)
        return json.loads(body)
    else:
        return None

def write_lsp_message(stream, message):
    """Write a JSON-RPC message with proper headers."""
    body = json.dumps(message)
    stream.write(f"Content-Length: {len(body)}\r\n\r\n{body}")
    stream.flush()

# Start the server process
proc = subprocess.Popen(
    [sys.executable, "-u", "server.py"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=None,
    text=True
)

# 1. Initialize request
print("Sending initialize...")
write_lsp_message(proc.stdin, {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "processId": None,
        "rootUri": None,
        "capabilities": {}
    }
})

response = read_lsp_message(proc.stdout)
print("Initialize response:", json.dumps(response, indent=2))

# 2. Send initialized notification (no response)
print("Sending initialized...")
write_lsp_message(proc.stdin, {
    "jsonrpc": "2.0",
    "method": "initialized",
    "params": {}
})

# 3. Definition request
print("Sending definition...")
write_lsp_message(proc.stdin, {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "textDocument/definition",
    "params": {
        "textDocument": {"uri": "file:///test.py"},
        "position": {"line": 10, "character": 5}
    }
})

response = read_lsp_message(proc.stdout)
print("Definition response:", json.dumps(response, indent=2))

# 4. Shutdown
print("Sending shutdown...")
write_lsp_message(proc.stdin, {
    "jsonrpc": "2.0",
    "id": 3,
    "method": "shutdown",
    "params": {}
})
response = read_lsp_message(proc.stdout)
print("Shutdown response:", response)

# 5. Exit
write_lsp_message(proc.stdin, {
    "jsonrpc": "2.0",
    "method": "exit",
    "params": {}
})

# Wait a moment and terminate
time.sleep(1)
proc.terminate()