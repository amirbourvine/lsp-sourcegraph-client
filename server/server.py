import os
import sys
import json
import requests
import re
from typing import Optional, Dict, Any, List
from pygls.server import LanguageServer
from lsprotocol.types import (
    TEXT_DOCUMENT_DEFINITION,
    INITIALIZE,
    InitializeParams,
    DefinitionParams,
    Location,
    Range,
    Position,
)

from urllib.parse import unquote
from urllib.request import url2pathname
import pathlib


# ----------------------------------------------------------------------
# Global configuration (can be updated via initialization)
SOURCEGRAPH_URL = None
SOURCEGRAPH_TOKEN = None
# ----------------------------------------------------------------------
server = LanguageServer("sourcegraph-lsp", "v0.1")

# ----------------------------------------------------------------------
# Generic GraphQL caller (uses global SOURCEGRAPH_URL and TOKEN)
def graphql_request(query: str, variables: dict) -> Optional[dict]:
    if not SOURCEGRAPH_TOKEN:
        print("ERROR: SOURCEGRAPH_TOKEN not set", file=sys.stderr)
        return None
    headers = {
        "Authorization": f"token {SOURCEGRAPH_TOKEN}",
        "Content-Type": "application/json",
    }
    url = f"{SOURCEGRAPH_URL}/.api/graphql"
    try:
        resp = requests.post(url, json={"query": query, "variables": variables}, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        if "errors" in data:
            print(f"GraphQL errors: {data['errors']}", file=sys.stderr)
            return None
        return data
    except Exception as e:
        print(f"GraphQL request failed: {e}", file=sys.stderr)
        return None

# ----------------------------------------------------------------------
def uri_to_path(uri: str) -> Optional[str]:
    """Convert a file:// URI to a local filesystem path."""
    if not uri.startswith('file://'):
        return None
    # Remove scheme and decode percent-encoded characters
    path_part = uri[7:]  # skip 'file://'
    decoded = unquote(path_part)
    # url2pathname handles Windows drive letters correctly (e.g., /c:/... -> C:\...)
    return url2pathname(decoded)

def uri_to_relative_path(uri: str, workspace_root: str) -> Optional[str]:
    """Convert file URI to a path relative to workspace root, using forward slashes."""
    full_path = uri_to_path(uri)
    if not full_path or not workspace_root:
        return None
    # Normalize for case-insensitive comparison on Windows
    full_norm = os.path.normcase(os.path.normpath(full_path))
    root_norm = os.path.normcase(os.path.normpath(workspace_root))
    if full_norm.startswith(root_norm):
        rel = os.path.relpath(full_norm, root_norm)
        # Sourcegraph expects POSIX paths (forward slashes)
        return rel.replace('\\', '/')
    else:
        return None
    
# ----------------------------------------------------------------------
# Helper: extract symbol under cursor from file
def get_symbol_at_position(uri: str, line: int, character: int) -> Optional[str]:
    path = uri_to_path(uri)
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception as e:
        print(f"Error reading file {path}: {e}", file=sys.stderr)
        return None

    if line >= len(lines):
        return None
    line_text = lines[line]
    if character >= len(line_text):
        return None

    # Find the identifier at the given character
    # Look backwards to find start of identifier
    start = character
    while start > 0 and (line_text[start-1].isalnum() or line_text[start-1] == '_'):
        start -= 1
    # Look forwards to find end
    end = character
    while end < len(line_text) and (line_text[end].isalnum() or line_text[end] == '_'):
        end += 1
    if start == end:
        return None
    return line_text[start:end]

# ----------------------------------------------------------------------
# Initialization handler – store client options
@server.feature(INITIALIZE)
def initialize(ls: LanguageServer, params: InitializeParams):
    global SOURCEGRAPH_URL, SOURCEGRAPH_TOKEN

    options = params.initialization_options
    if options:
        # Store on server instance for later use
        ls.repo = options.get("repo")
        ls.branch = options.get("branch")          # may be None if commit hash used
        ls.commit = options.get("commit")          # this is the actual commit hash or branch name
        ls.workspace_root = options.get("workspaceRoot")
        # Update global connection settings if provided
        if options.get("sourcegraphUrl"):
            SOURCEGRAPH_URL = options["sourcegraphUrl"]
        if options.get("sourcegraphToken"):
            SOURCEGRAPH_TOKEN = options["sourcegraphToken"]
    else:
        ls.repo = None
        ls.commit = None
        ls.workspace_root = None

    # Fallback to environment variables if still missing
    if not SOURCEGRAPH_TOKEN:
        print("ERROR: Missing sourcegraph token. Definition requests may fail.", file=sys.stderr)
    if not SOURCEGRAPH_URL:
        print("ERROR: Missing sourcegraph URL. Definition requests may fail.", file=sys.stderr)

    print(f"Initialized with repo={ls.repo}, commit={ls.commit}, workspace={ls.workspace_root}", file=sys.stderr)
    if not ls.repo or not ls.commit or not ls.workspace_root:
        print("WARNING: Missing repo, commit, or workspace root. Definition requests may fail.", file=sys.stderr)

# ----------------------------------------------------------------------
# Helper to parse a node into an occurrence dict (for LSIF nodes)
def parse_occurrence(node: Dict[str, Any]) -> Dict[str, Any]:
    resource = node["resource"]
    repo_name = resource["repository"]["name"]
    file_path = resource["path"]
    start = node["range"]["start"]
    end = node["range"]["end"]
    return {
        "repo": repo_name,
        "file_path": file_path,
        "start": {"line": start["line"], "character": start["character"]},
        "end": {"line": end["line"], "character": end["character"]}
    }

# ----------------------------------------------------------------------
# Combined precise LSIF query: definitions + references
PRECISE_QUERY = """
query GetDefinitionAndReferencesViaLSIF(
  $repo: String!,
  $commit: String!,
  $path: String!,
  $line: Int!,
  $character: Int!
) {
  repository(name: $repo) {
    commit(rev: $commit) {
      blob(path: $path) {
        lsif {
          definitions(line: $line, character: $character) {
            nodes {
              resource {
                path
                repository { name }
                commit { oid }
              }
              range {
                start { line character }
                end { line character }
              }
            }
          }
          references(line: $line, character: $character) {
            nodes {
              resource {
                path
                repository { name }
                commit { oid }
              }
              range {
                start { line character }
                end { line character }
              }
            }
          }
        }
      }
    }
  }
}
"""

def run_precise_query(repo: str, commit: str, path: str, line: int, character: int) -> Dict[str, Any]:
    """Execute the precise LSIF query with given parameters and return parsed result."""
    variables = {
        "repo": repo,
        "commit": commit,
        "path": path,
        "line": line,
        "character": character
    }
    print("\n--- Running precise LSIF query ---", file=sys.stderr)
    print(f"Variables: {json.dumps(variables, indent=2)}", file=sys.stderr)
    data = graphql_request(PRECISE_QUERY, variables)
    if not data:
        print("No response or error", file=sys.stderr)
        return {}

    try:
        lsif_data = data["data"]["repository"]["commit"]["blob"]["lsif"]
        if lsif_data is None:
            print("No lsif data returned", file=sys.stderr)
            return {}

        def_nodes = lsif_data.get("definitions", {}).get("nodes", [])
        definition = parse_occurrence(def_nodes[0]) if def_nodes else None

        ref_nodes = lsif_data.get("references", {}).get("nodes", [])
        references = [parse_occurrence(node) for node in ref_nodes]

        result = {
            "definition": definition,
            "references": references
        }
        print("Parsed result (precise):", file=sys.stderr)
        print(json.dumps(result, indent=2), file=sys.stderr)
        return result
    except (KeyError, IndexError, TypeError) as e:
        print(f"Error parsing precise query response: {e}", file=sys.stderr)
        return {}

# ----------------------------------------------------------------------
# Combined symbol search query (with variables for dynamic queries)
SYMBOL_SEARCH_QUERY = """
query SymbolSearch($defQuery: String!, $refQuery: String!) {
  definition: search(query: $defQuery, version: V2) {
    results {
      results {
        ... on FileMatch {
          file {
            path
            repository { name }
          }
          symbols {
            name
            kind
            location {
              resource {
                path
                repository { name }
              }
              range {
                start { line character }
                end { line character }
              }
            }
          }
        }
      }
    }
  }
  references: search(query: $refQuery, version: V2) {
    results {
      results {
        ... on FileMatch {
          file {
            path
            repository { name }
          }
          lineMatches {
            lineNumber
            offsetAndLengths
            preview
          }
        }
      }
    }
  }
}
"""

def parse_symbol_occurrence(symbol: Dict[str, Any]) -> Dict[str, Any]:
    """Parse a symbol search result symbol occurrence into our standard format."""
    location = symbol["location"]
    resource = location["resource"]
    repo_name = resource["repository"]["name"]
    file_path = resource["path"]
    start = location["range"]["start"]
    end = location["range"]["end"]
    return {
        "repo": repo_name,
        "file_path": file_path,
        "start": {"line": start["line"], "character": start["character"]},
        "end": {"line": end["line"], "character": end["character"]}
    }

def parse_line_match_occurrence(file_match: Dict[str, Any], line_match: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Parse a line match from the symbol search references into a list of occurrences (one per offset/length)."""
    repo_name = file_match["file"]["repository"]["name"]
    file_path = file_match["file"]["path"]
    line = line_match["lineNumber"]
    occurrences = []
    for offset, length in line_match.get("offsetAndLengths", []):
        occurrences.append({
            "repo": repo_name,
            "file_path": file_path,
            "start": {"line": line, "character": offset},
            "end": {"line": line, "character": offset + length}
        })
    return occurrences

def parse_symbol_search_response(data: Dict[str, Any]) -> Dict[str, Any]:
    """Parse the combined symbol search response into a definition and list of references."""
    result = {"definition": None, "references": []}
    try:
        def_results = data.get("data", {}).get("definition", {}).get("results", {}).get("results", [])
        definition = None
        if def_results:
            first_file = def_results[0]
            symbols = first_file.get("symbols", [])
            if symbols:
                definition = parse_symbol_occurrence(symbols[0])

        ref_results = data.get("data", {}).get("references", {}).get("results", {}).get("results", [])
        references = []
        for file_match in ref_results:
            line_matches = file_match.get("lineMatches", [])
            for lm in line_matches:
                occurrences = parse_line_match_occurrence(file_match, lm)
                references.extend(occurrences)

        if definition:
            def_key = (definition["repo"], definition["file_path"], definition["start"]["line"], definition["start"]["character"])
            references = [ref for ref in references if (ref["repo"], ref["file_path"], ref["start"]["line"], ref["start"]["character"]) != def_key]

        result["definition"] = definition
        result["references"] = references
    except (KeyError, IndexError, TypeError) as e:
        print(f"Error parsing symbol search response: {e}", file=sys.stderr)
    return result

def build_symbol_search_queries(repo: str, commit: str, symbol: str):
    """Build the definition and reference search queries for the symbol search approach."""
    repo_escaped = re.escape(repo)
    symbol_escaped = re.escape(symbol)
    def_query = f"repo:^{repo_escaped}$@{commit} ^{symbol_escaped}$ type:symbol patternType:regexp"
    ref_query = f"repo:^{repo_escaped}$@{commit} \\b{symbol_escaped}\\b type:file patternType:regexp"
    return def_query, ref_query

def run_symbol_search_query(repo: str, commit: str, symbol: str) -> Dict[str, Any]:
    """Execute the combined symbol search query for definition and references."""
    print("\n--- Running symbol search query ---", file=sys.stderr)
    def_q, ref_q = build_symbol_search_queries(repo, commit, symbol)
    variables = {"defQuery": def_q, "refQuery": ref_q}
    data = graphql_request(SYMBOL_SEARCH_QUERY, variables)
    if not data:
        return {}
    parsed = parse_symbol_search_response(data)
    print("Parsed result (symbol search):", file=sys.stderr)
    print(json.dumps(parsed, indent=2), file=sys.stderr)
    return parsed

# ----------------------------------------------------------------------
def is_position_in_range(line: int, char: int, range_dict: dict) -> bool:
    """Check if given line/character is inside the range."""
    start = range_dict["start"]
    end = range_dict["end"]
    if line < start["line"] or line > end["line"]:
        return False
    if line == start["line"] and char < start["character"]:
        return False
    if line == end["line"] and char > end["character"]:
        return False
    return True

@server.feature(TEXT_DOCUMENT_DEFINITION)
def goto_definition(ls: LanguageServer, params: DefinitionParams):
    """Handle 'textDocument/definition' requests by first trying precise LSIF query, then falling back to symbol search if needed."""
    print("\n=== Received definition request ===", file=sys.stderr)
    print(f"URI: {params.text_document.uri}", file=sys.stderr)
    print(f"Position: line={params.position.line}, char={params.position.character}", file=sys.stderr)

    # Retrieve stored configuration from server instance
    repo = getattr(ls, 'repo', None)
    commit = getattr(ls, 'commit', None)
    workspace_root = getattr(ls, 'workspace_root', None)

    if not repo or not commit or not workspace_root:
        print("Missing configuration (repo/commit/workspace). Please select them first.", file=sys.stderr)
        return None

    # print repo, commit, workspace for debugging
    print(f"Using configuration: repo={repo}, commit={commit}, workspace_root={workspace_root}", file=sys.stderr)

    # Get relative file path within workspace
    rel_path = uri_to_relative_path(params.text_document.uri, workspace_root)
    if not rel_path:
        print("File is outside workspace or URI conversion failed", file=sys.stderr)
        return None

    # Extract symbol name from file
    symbol = get_symbol_at_position(params.text_document.uri, params.position.line, params.position.character)
    if not symbol:
        print("Could not extract symbol at cursor", file=sys.stderr)
        return None

    # Try precise index first
    result = run_precise_query(repo, commit, rel_path, params.position.line, params.position.character)
    if not result.get("definition"):
        # Fallback to symbol search
        result = run_symbol_search_query(repo, commit, symbol)

    # ... after getting result (precise or symbol search)
    definition = result.get("definition")
    references = result.get("references", [])

    if not definition:
        print("No definition found", file=sys.stderr)
        return None

    # Determine if we are on the definition or a reference
    if is_position_in_range(params.position.line, params.position.character, definition):
        # We are on the definition – return references
        if not references:
            print("At definition but no references found", file=sys.stderr)
            return None
        locs = []
        for ref in references:
            rel_path = ref["file_path"].rstrip('/\\')
            target_file = os.path.join(workspace_root, rel_path)
            target_file = target_file.rstrip('/\\')
            target_uri = pathlib.Path(target_file).as_uri()
            locs.append(Location(
                uri=target_uri,
                range=Range(
                    start=Position(line=ref["start"]["line"], character=ref["start"]["character"]),
                    end=Position(line=ref["end"]["line"], character=ref["end"]["character"])
                )
            ))
        print(f"Returning {len(locs)} references: {locs}", file=sys.stderr)
        return locs
    else:
        # We are on a reference – return the definition
        rel_path = definition["file_path"].rstrip('/\\')
        target_file = os.path.join(workspace_root, rel_path)
        target_file = target_file.rstrip('/\\')
        target_uri = pathlib.Path(target_file).as_uri()
        loc = Location(
            uri=target_uri,
            range=Range(
                start=Position(line=definition["start"]["line"], character=definition["start"]["character"]),
                end=Position(line=definition["end"]["line"], character=definition["end"]["character"])
            )
        )
        print(f"Returning definition at {target_uri}:{definition['start']['line']}", file=sys.stderr)
        return loc

# ----------------------------------------------------------------------
if __name__ == "__main__":
    print("Server starting", file=sys.stderr)
    server.start_io()