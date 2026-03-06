// This file is the main entry point for the VS Code extension. It registers commands for selecting a repository, branch, and commit, and starts a language server that provides code intelligence based on the selected Sourcegraph context.

import * as vscode from 'vscode';
import { LanguageClient, LanguageClientOptions, ServerOptions } from 'vscode-languageclient/node';
import * as path from 'path';
import { getRepositories, getBranches, getCommits } from './sourcegraph';

let client: LanguageClient;

// This method is called when the extension is activated. It registers commands for selecting repository, branch, and commit, and starts the language server.
export async function activate(context: vscode.ExtensionContext) {
    // Command: Select Repository
    const selectRepoCmd = vscode.commands.registerCommand('sourcegraph.selectRepo', async () => {
        const repos = await getRepositories();
        const selected = await vscode.window.showQuickPick(repos, { placeHolder: 'Select a repository' });
        if (selected) {
            await context.workspaceState.update('selectedRepo', selected);
            vscode.window.showInformationMessage(`Selected repo: ${selected}`);
            vscode.commands.executeCommand('sourcegraph.selectBranch');
        }
    });

    // Command: Select Branch
    const selectBranchCmd = vscode.commands.registerCommand('sourcegraph.selectBranch', async () => {
        const repo = context.workspaceState.get<string>('selectedRepo');
        if (!repo) {
            vscode.window.showErrorMessage('No repository selected first.');
            return;
        }
        const branches = await getBranches(repo);
        const selected = await vscode.window.showQuickPick(branches, { placeHolder: 'Select a branch' });
        if (selected) {
            await context.workspaceState.update('selectedBranch', selected);
            vscode.window.showInformationMessage(`Selected branch: ${selected}`);
            vscode.commands.executeCommand('sourcegraph.selectCommit');
        }
    });

    // Command: Select Commit
    const selectCommitCmd = vscode.commands.registerCommand('sourcegraph.selectCommit', async () => {
        const repo = context.workspaceState.get<string>('selectedRepo');
        const branch = context.workspaceState.get<string>('selectedBranch');
        if (!repo || !branch) {
            vscode.window.showErrorMessage('Need repo and branch first.');
            return;
        }
        const commits = await getCommits(repo, branch);
        const items = commits.map(c => ({ label: c.substring(0, 7), description: c }));
        const selected = await vscode.window.showQuickPick(items, { placeHolder: 'Select a commit' });
        if (selected) {
            await context.workspaceState.update('selectedCommit', selected.description);
            vscode.window.showInformationMessage(`Selected commit: ${selected.description}`);
            // Restart the language server with new settings
            restartServer(context);
        }
    });

    context.subscriptions.push(selectRepoCmd, selectBranchCmd, selectCommitCmd);

    // Start the language server initially
    startServer(context);
}

// This function starts the language server with the current context (selected repo, branch, commit, and Sourcegraph settings).
function startServer(context: vscode.ExtensionContext) {
    const serverModule = context.asAbsolutePath(path.join('server', 'server.py'));
    const pythonPath = 'python'; // or full path to python executable; could be configurable

    const serverOptions: ServerOptions = {
        command: pythonPath,
        args: ['-u', serverModule],
        options: { cwd: vscode.workspace.rootPath }
    };

    const clientOptions: LanguageClientOptions = {
        documentSelector: [{ scheme: 'file', language: 'python' }],
        synchronize: {
            fileEvents: vscode.workspace.createFileSystemWatcher('**/*.py')
        },
        initializationOptions: {
            repo: context.workspaceState.get<string>('selectedRepo'),
            branch: context.workspaceState.get<string>('selectedBranch'),
            commit: context.workspaceState.get<string>('selectedCommit'),
            workspaceRoot: vscode.workspace.rootPath,
            sourcegraphUrl: vscode.workspace.getConfiguration('sourcegraph').get('url'),
            sourcegraphToken: vscode.workspace.getConfiguration('sourcegraph').get('token')
        }
    };

    client = new LanguageClient(
        'sourcegraph-lsp',
        'Sourcegraph LSP Client',
        serverOptions,
        clientOptions
    );

    client.start();
}

// This function restarts the language server, which is necessary when the user changes the selected repository, branch, or commit to ensure the server has the latest context.
function restartServer(context: vscode.ExtensionContext) {
    if (client) {
        client.stop().then(() => {
            startServer(context);
        });
    } else {
        startServer(context);
    }
}

// This method is called when the extension is deactivated. It stops the language server if it is running.
export function deactivate(): Thenable<void> | undefined {
    if (!client) {
        return undefined;
    }
    return client.stop();
}