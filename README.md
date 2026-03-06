````markdown
# Sourcegraph LSP Client

A VSCode extension that provides precise code navigation (Go to Definition) using a Sourcegraph backend. It acts as an LSP client that communicates with a Python proxy server, which in turn queries Sourcegraph's GraphQL API.

## Features

- Select repository, branch, and commit from your Sourcegraph instance via quick pick menus.
- On "Go to Definition", the extension:
  - If the cursor is on a definition, jumps to the first reference.
  - If the cursor is on a reference, jumps to the definition.
- Falls back to symbol search when precise LSIF/SCIP data is unavailable.

## Prerequisites

- **Node.js** (v14+) and npm
- **Python 3.8+** with `pip`
- **Sourcegraph instance** (local or remote) with repositories added and (optionally) precise indexes

## Setup

### 1. Clone the Repository

```bash
git clone https://github.com/amirbourvine/lsp-sourcegraph-client.git
cd lsp-sourcegraph-client
```
````

### 2. Install Extension Dependencies

```bash
npm install
```

### 3. Set Up Python Environment for the Proxy Server

The extension launches a Python language server (`server/server.py`). Install required packages:

```bash
cd server
pip install pygls requests
cd ..
```

**Note:** The extension expects the Python interpreter available via "python" on cmd. You can change the path in `extension.ts`, in function `startServer` if needed.

### 4. Configure Extension Settings

The extension reads configuration from VSCode settings (package.json file). Open VSCode settings (`Ctrl+,`) and add:

```json
{
  "sourcegraph.url": "http://localhost:3080",
  "sourcegraph.token": "your_personal_access_token"
}
```

- `sourcegraph.url`: URL of your Sourcegraph instance.
- `sourcegraph.token`: A personal access token with repository read permissions.

### 5. Build the Extension

```bash
npm run compile
```

## Running the Extension in Development

1. Open the extension folder in VSCode:
   ```bash
   code .
   ```
2. Press `F5` to launch a new Extension Development Host window.
3. In that window, open a local folder containing a Git repository that is also present in your Sourcegraph instance.
4. Open any Python file from that repository.

## Selecting Repository, Branch, and Commit

Use the following commands from the Command Palette (`Ctrl+Shift+P`):

- `Sourcegraph: Select Repository` – choose a repository from your Sourcegraph instance.
- `Sourcegraph: Select Branch` – after repository selection, choose a branch.
- `Sourcegraph: Select Commit` – after branch selection, choose a commit (or use HEAD).

## Testing Go to Definition

Place the cursor on a symbol (e.g., a function name) and press `F12` (or right‑click and select **Go to Definition**). If the symbol is defined elsewhere, the editor should jump to that location.

- If the cursor is on a **definition**, you'll see a list of all references.
- If the cursor is on a **reference**, you'll jump to the definition.

## Project Structure

```
lsp-sourcegraph-client/
├── .vscode/                 # VSCode launch tasks
├── node_modules/            # npm dependencies
├── out/                     # Compiled JavaScript
├── server/                  # Python language server
│   ├── server.py            # Main LSP server
├── src/
│   ├── extension.ts         # Extension activation and commands
│   └── sourcegraph.ts       # GraphQL client for repo/branch/commit fetching
├── package.json
├── tsconfig.json
└── README.md
```

## Troubleshooting

- **Server not starting** – Check the Output panel (`Ctrl+Shift+U`) and select `Sourcegraph LSP Client`. Look for Python errors (e.g., missing `pygls`). Ensure the correct Python interpreter is used.
- **No repositories shown** – Verify your Sourcegraph URL and token in settings. Test the API manually in a browser: `http://localhost:3080/.api/graphql`.
- **Go to Definition does nothing** – Confirm that a repository/branch/commit is selected. Check the server logs for "No definition found". If the symbol exists but isn't indexed, the server falls back to symbol search – make sure your Sourcegraph instance has the repository indexed.

## License

MIT

```

```
