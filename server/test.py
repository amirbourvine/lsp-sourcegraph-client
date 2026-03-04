import subprocess
import json
import time
import sys
import os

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

# ----------------------------------------------------------------------
# Set up a dummy workspace that matches the query parameters
workspace_root = os.path.abspath("./test_workspace")
os.makedirs(workspace_root, exist_ok=True)

# Create eval_model.py with 'eval' at line 0, character 4
test_file_path = os.path.join(workspace_root, "eval_model.py")
with open(test_file_path, "w") as f:
    # Four spaces before 'eval' so character 4 is the 'e'
    f.write("    eval = 42\n")

test_file_uri = f"file://{test_file_path}"

# ----------------------------------------------------------------------
# Get Sourcegraph token from environment (safer than hardcoding)
sourcegraph_token = os.getenv("SOURCEGRAPH_TOKEN", "sgp_local_0fdee39ac591f0ded5a288c6deee1d88fd8b4edb")
if not sourcegraph_token:
    print("ERROR: Please set SOURCEGRAPH_TOKEN environment variable")
    sys.exit(1)

# ----------------------------------------------------------------------
# Start the server process
proc = subprocess.Popen(
    [sys.executable, "-u", "server.py"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=None,          # server logs go to console
    text=True
)

# 1. Initialize request with initializationOptions matching the query
print("Sending initialize...")
init_params = {
    "processId": None,
    "rootUri": f"file://{workspace_root}",
    "capabilities": {},
    "initializationOptions": {
        "repo": "github.com/amirbourvine/sdmrl_project",
        "commit": "main",                                   # or commit hash if needed
        "workspaceRoot": workspace_root,
        "sourcegraphUrl": os.getenv("SOURCEGRAPH_URL", "http://localhost"),
        "sourcegraphToken": sourcegraph_token
    }
}
write_lsp_message(proc.stdin, {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": init_params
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

# 3. Definition request at line 0, character 4 (where 'eval' starts)
print("Sending definition for 'eval' at line 0, char 4...")
write_lsp_message(proc.stdin, {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "textDocument/definition",
    "params": {
        "textDocument": {"uri": test_file_uri},
        "position": {"line": 0, "character": 4}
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