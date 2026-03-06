// This file initializes the language server and defines commands for selecting repositories, branches, and commits.

import { GraphQLClient } from 'graphql-request';
import * as vscode from 'vscode';

let client: GraphQLClient | null = null;

// return GraphQLClient instance, creating it if it doesn't exist yet
function getClient(): GraphQLClient {
    if (!client) {
        const config = vscode.workspace.getConfiguration('sourcegraph');
        const url = config.get<string>('url') || 'http://localhost';
        const token = config.get<string>('token');
        const endpoint = `${url}/.api/graphql`;
        client = new GraphQLClient(endpoint, {
            headers: token ? { Authorization: `token ${token}` } : {},
        });
    }
    return client;
}

interface PageInfo {
    hasNextPage: boolean;
    endCursor: string | null;
}

interface RepoNode {
    name: string;
}

// Command: Select Repository. Fetches repositories from Sourcegraph and allows the user to select one.
export async function getRepositories(): Promise<string[]> {
    const allRepos: string[] = [];
    let hasNextPage = true;
    let endCursor: string | null = null;

    while (hasNextPage) {
        const query = `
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
        `;
        const variables = { first: 100, after: endCursor };
        try {
            const data: any = await getClient().request(query, variables);
            const reposData = data.repositories;
            const nodes = reposData.nodes as RepoNode[];
            allRepos.push(...nodes.map(n => n.name));
            const pageInfo = reposData.pageInfo as PageInfo;
            hasNextPage = pageInfo.hasNextPage;
            endCursor = pageInfo.endCursor;
        } catch (error) {
            console.error('Error fetching repositories:', error);
            break;
        }
    }

    console.log('All repositories:', allRepos);
    return allRepos;
}

interface BranchNode {
    name: string;
}

// Command: Select Branch. Fetches branches for the selected repository and allows the user to select one.
export async function getBranches(repo: string): Promise<string[]> {
    const query = `
    query GetBranches($repo: String!, $first: Int!) {
      repository(name: $repo) {
        branches(first: $first) {
          nodes {
            name
          }
        }
      }
    }
    `;
    const variables = { repo, first: 1000 };
    try {
        const data: any = await getClient().request(query, variables);
        const repoData = data.repository;
        if (!repoData) {
            return [];
        }
        const nodes = repoData.branches.nodes as BranchNode[];
        const branches = nodes.map(n => n.name);
        console.log(`Branches for ${repo}:`, branches);
        return branches;
    } catch (error) {
        console.error(`Error fetching branches for ${repo}:`, error);
        return [];
    }
}

interface CommitNode {
    oid: string;
}

// Command: Select Commit. Fetches commits for the selected repository and branch, and allows the user to select one.
export async function getCommits(repo: string, branch: string): Promise<string[]> {
    const allCommits: string[] = [];
    let hasNextPage = true;
    let endCursor: string | null = null;

    while (hasNextPage) {
        const query = `
        query GetCommits($repo: String!, $branch: String!, $first: Int!, $after: String) {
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
        `;
        const variables = { repo, branch, first: 100, after: endCursor };
        try {
            const data: any = await getClient().request(query, variables);
            const repoData = data.repository;
            if (!repoData) {
                break;
            }
            const commitData = repoData.commit;
            if (!commitData) {
                break;
            }
            const ancestors = commitData.ancestors;
            const nodes = ancestors.nodes as CommitNode[];
            allCommits.push(...nodes.map(n => n.oid));
            const pageInfo = ancestors.pageInfo as PageInfo;
            hasNextPage = pageInfo.hasNextPage;
            endCursor = pageInfo.endCursor;
        } catch (error) {
            console.error(`Error fetching commits for ${repo} branch ${branch}:`, error);
            break;
        }
    }

    console.log(`Commits for ${repo} branch ${branch}:`, allCommits);
    return allCommits;
}