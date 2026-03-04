import os
import sys
import json
import requests
from typing import Optional, Dict, Any, List
from pygls.server import LanguageServer
from lsprotocol.types import TEXT_DOCUMENT_DEFINITION, DefinitionParams, Location, Range, Position
import re

# ----------------------------------------------------------------------
# Configuration from environment variables
HARDCODED_IS_INDEX = False

SOURCEGRAPH_URL = os.getenv("SOURCEGRAPH_URL", "http://localhost")
SOURCEGRAPH_TOKEN = os.getenv("SOURCEGRAPH_TOKEN", "sgp_local_0fdee39ac591f0ded5a288c6deee1d88fd8b4edb")

if not SOURCEGRAPH_TOKEN:
    print("ERROR: SOURCEGRAPH_TOKEN environment variable not set", file=sys.stderr)
    sys.exit(1)

# ----------------------------------------------------------------------
server = LanguageServer("sourcegraph-lsp", "v0.1")

# ----------------------------------------------------------------------
# Generic GraphQL caller
def graphql_request(query: str, variables: dict) -> Optional[dict]:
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

def run_precise_query(repo, commit, path, line, character) -> dict:
    """Execute the precise LSIF query with hardcoded parameters and print parsed result."""
    
    variables = {
        "repo": repo,
        "commit": commit,
        "path": path,
        "line": line,
        "character": character
    }
    print("\n--- Running precise LSIF query (definitions + references) ---", file=sys.stderr)
    print(f"Variables: {json.dumps(variables, indent=2)}", file=sys.stderr)
    data = graphql_request(PRECISE_QUERY, variables)
    if not data:
        print("No response or error", file=sys.stderr)
        return

    # Parse the response into the desired structure
    try:
        lsif_data = data["data"]["repository"]["commit"]["blob"]["lsif"]
        # Definitions
        if lsif_data == None:
            print("Did not receive any lsif data...", file=sys.stderr)
            return {}

        def_nodes = lsif_data.get("definitions", {}).get("nodes", [])
        definition = parse_occurrence(def_nodes[0]) if def_nodes else None

        # References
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
        print("Raw response:", json.dumps(data, indent=2), file=sys.stderr)

        return {}

# ----------------------------------------------------------------------
# Combined symbol search query: definitions + references with repo filter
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
    """Parse a symbol from the definition part into an occurrence dict."""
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

def parse_line_match_occurrence(file_match: Dict[str, Any], line_match: Dict[str, Any]) -> Dict[str, Any]:
    """Parse a lineMatch into an occurrence dict."""
    repo_name = file_match["file"]["repository"]["name"]
    file_path = file_match["file"]["path"]
    line = line_match["lineNumber"]
    # Take the first offset+length pair; there could be multiple matches on same line, but we'll handle each separately.
    # For now, we assume each lineMatch corresponds to one occurrence, but actually lineMatches can have multiple offsetAndLengths per line.
    # We'll create one occurrence per (line, offset) pair.
    occurrences = []
    for offset, length in line_match.get("offsetAndLengths", []):
        occurrences.append({
            "repo": repo_name,
            "file_path": file_path,
            "start": {"line": line, "character": offset},
            "end": {"line": line, "character": offset + length}
        })
    return occurrences  # return list, but we'll flatten later

def parse_symbol_search_response(data: Dict[str, Any]) -> Dict[str, Any]:
    """Parse the symbol search response into definition and references (deduplicated)."""
    result = {"definition": None, "references": []}
    try:
        # Parse definition
        def_results = data.get("data", {}).get("definition", {}).get("results", {}).get("results", [])
        definition = None
        if def_results:
            # Take the first FileMatch and its first symbol
            first_file = def_results[0]
            symbols = first_file.get("symbols", [])
            if symbols:
                definition = parse_symbol_occurrence(symbols[0])

        # Parse references
        ref_results = data.get("data", {}).get("references", {}).get("results", {}).get("results", [])
        references = []
        for file_match in ref_results:
            line_matches = file_match.get("lineMatches", [])
            for lm in line_matches:
                occurrences = parse_line_match_occurrence(file_match, lm)
                references.extend(occurrences)

        # Deduplicate: remove any reference that matches the definition (same repo, file, line, start character)
        if definition:
            def_key = (definition["repo"], definition["file_path"], definition["start"]["line"], definition["start"]["character"])
            references = [ref for ref in references if (ref["repo"], ref["file_path"], ref["start"]["line"], ref["start"]["character"]) != def_key]

        result["definition"] = definition
        result["references"] = references

    except (KeyError, IndexError, TypeError) as e:
        print(f"Error parsing symbol search response: {e}", file=sys.stderr)
        # If parsing fails, return empty but still print raw later
        return {}
    
    return result

def build_symbol_search_queries(repo: str, commit: str, symbol: str):
    repo_escaped = re.escape(repo)          # e.g., "github\\.com/amirbourvine/drawing_probability"
    symbol_escaped = re.escape(symbol)      # e.g., "create_graph"
    
    def_query = f"repo:^{repo_escaped}$@{commit} ^{symbol_escaped}$ type:symbol patternType:regexp"
    ref_query = f"repo:^{repo_escaped}$@{commit} \\b{symbol_escaped}\\b type:file patternType:regexp"
    
    return def_query, ref_query

def run_symbol_search_query(repo, commit, symbol) -> dict:
    """Execute the symbol search query with hardcoded parameters and print parsed result."""
    print("\n--- Running symbol search query (definitions + references, repo filtered) ---", file=sys.stderr)

    def_query, ref_query = build_symbol_search_queries(repo, commit, symbol)
    
    print(f"{def_query=}", file=sys.stderr)
    print(f"{ref_query=}", file=sys.stderr)

    variables = {"defQuery": def_query, "refQuery": ref_query}
    data = graphql_request(SYMBOL_SEARCH_QUERY, variables)
    if not data:
        print("No response or error", file=sys.stderr)
        return {}

    parsed = parse_symbol_search_response(data)
    print("Parsed result (symbol search):", file=sys.stderr)
    print(json.dumps(parsed, indent=2), file=sys.stderr)

    return parsed

# ----------------------------------------------------------------------

def extractInfoFromLSPReq(params: DefinitionParams):
    repo = "github.com/amirbourvine/sdmrl_project" if HARDCODED_IS_INDEX else "github.com/amirbourvine/drawing_probability"
    commit = "main"
    path = "eval_model.py" if HARDCODED_IS_INDEX else "sampling_script.py"
    line = 0 if HARDCODED_IS_INDEX else 140
    character = 4 if HARDCODED_IS_INDEX else 14
    symbol = "eval" if HARDCODED_IS_INDEX else "create_graph"

    return repo, commit, path, line, character, symbol

@server.feature(TEXT_DOCUMENT_DEFINITION)
def goto_definition(ls: LanguageServer, params: DefinitionParams):
    print("\n=== Received definition request ===", file=sys.stderr)
    # Print the incoming parameters for debugging
    print(f"URI: {params.text_document.uri}", file=sys.stderr)
    print(f"Position: line={params.position.line}, char={params.position.character}", file=sys.stderr)

    repo, commit, path, line, character, symbol = extractInfoFromLSPReq(params)

    print("\n=== Running Precise Index Query ===", file=sys.stderr)
    result = run_precise_query(repo, commit, path, line, character)

    if result=={}:
        print("\n=== Running Text Search Query ===", file=sys.stderr)
        result = run_symbol_search_query(repo, commit, symbol)

    print("\n=== Final Result ===\n", file=sys.stderr)
    print(json.dumps(result, indent=2), file=sys.stderr)
    print("\n", file=sys.stderr)

    # Return a dummy location (the same file at line 2, character 0)
    print("Returning dummy location\n", file=sys.stderr)
    return Location(
        uri=params.text_document.uri,
        range=Range(start=Position(line=1, character=0), end=Position(line=1, character=0))
    )

# ----------------------------------------------------------------------
def get_all_repos() -> List[str]:
    """
    Fetch all repository names from Sourcegraph, handling pagination.
    Returns a list of repository name strings.
    """
    all_repos = []
    has_next_page = True
    end_cursor = None

    while has_next_page:
        query = """
        query GetRepos($first: Int!, $after: String) {
          repositories(first: $first, after: $after) {
            nodes {
              name
            }
            pageInfo {
              hasNextPage
              endCursor
            }
          }
        }
        """
        variables = {"first": 100, "after": end_cursor}
        data = graphql_request(query, variables)  # assumes graphql_request is defined elsewhere
        if not data:
            break

        try:
            repos_data = data["data"]["repositories"]
            nodes = repos_data["nodes"]
            all_repos.extend(node["name"] for node in nodes)

            page_info = repos_data["pageInfo"]
            has_next_page = page_info["hasNextPage"]
            end_cursor = page_info["endCursor"]
        except (KeyError, TypeError) as e:
            print(f"Error parsing repositories: {e}", file=sys.stderr)
            break

    print(f"All repositories: {all_repos}", file=sys.stderr)
    return all_repos

def get_all_branches(repo: str) -> List[str]:
    """
    Fetch all branch names for a given repository from Sourcegraph.
    Returns a list of branch name strings.

    ASSUMPTION: AT MOST 1000 BRANCHES!
    """
    query = """
    query GetBranches($repo: String!, $first: Int!) {
      repository(name: $repo) {
        branches(first: $first) {
          nodes {
            name
          }
        }
      }
    }
    """
    variables = {"repo": repo, "first": 1000}
    data = graphql_request(query, variables)  
    if not data:
        return []

    try:
        repo_data = data["data"]["repository"]
        if not repo_data:
            return []
        nodes = repo_data["branches"]["nodes"]
        branches = [node["name"] for node in nodes]
        print(f"Branches for {repo}: {branches}", file=sys.stderr)
        return branches
    except (KeyError, TypeError) as e:
        print(f"Error parsing branches for {repo}: {e}", file=sys.stderr)
        return []

def get_all_commits(repo: str, branch: str) -> List[str]:
    """
    Fetch all commit hashes for a given repository and branch from Sourcegraph,
    handling pagination. Returns a list of commit hash strings.
    """
    all_commits = []
    has_next_page = True
    end_cursor = None

    while has_next_page:
        query = """
        query GetCommitHistory($repo: String!, $branch: String!, $first: Int!, $after: String) {
          repository(name: $repo) {
            commit(rev: $branch) {
              ancestors(first: $first, after: $after) {
                nodes {
                  oid
                }
                pageInfo {
                  hasNextPage
                  endCursor
                }
              }
            }
          }
        }
        """
        variables = {
            "repo": repo,
            "branch": branch,
            "first": 100,
            "after": end_cursor
        }
        data = graphql_request(query, variables)  # assumes graphql_request is defined elsewhere
        if not data:
            break

        try:
            repo_data = data.get("data", {}).get("repository")
            if not repo_data:
                # Repository not found or no access
                break
            commit_data = repo_data.get("commit")
            if not commit_data:
                # Branch/commit not found
                break

            ancestors = commit_data.get("ancestors", {})
            nodes = ancestors.get("nodes", [])
            all_commits.extend(node["oid"] for node in nodes)

            page_info = ancestors.get("pageInfo", {})
            has_next_page = page_info.get("hasNextPage", False)
            end_cursor = page_info.get("endCursor")
        except (KeyError, TypeError) as e:
            print(f"Error parsing commits for {repo} at branch {branch}: {e}", file=sys.stderr)
            break

    print(f"Commits for {repo} branch {branch}: {all_commits}", file=sys.stderr)
    return all_commits


if __name__ == "__main__":
    print("Server starting", file=sys.stderr)

    repos = get_all_repos()
    print(f"Found {len(repos)} repositories", file=sys.stderr)

    branches = get_all_branches(repos[0])
    print(f"Found {len(branches)} branches", file=sys.stderr)

    commits = get_all_commits(repos[0], branches[0])
    print(f"Found {len(commits)} commits", file=sys.stderr)

    server.start_io()