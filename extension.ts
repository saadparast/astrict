/**
 * Astrict VS Code Extension
 *
 * Thin client that starts the Python LSP server.
 * All analysis logic lives in the Python server.
 *
 * Features:
 * - Real-time diagnostics (squiggly lines)
 * - Hover shows rule context (author, incident, rationale)
 * - Code actions for quick fixes
 * - Status bar showing rule count
 */

import * as path from "path";
import * as vscode from "vscode";
import {
  LanguageClient,
  LanguageClientOptions,
  ServerOptions,
} from "vscode-languageclient/node";

let client: LanguageClient | undefined;
let statusBarItem: vscode.StatusBarItem;

export function activate(context: vscode.ExtensionContext) {
  console.log("Astrict extension activating...");

  // Status bar
  statusBarItem = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Left,
    100
  );
  statusBarItem.text = "$(shield) Astrict";
  statusBarItem.tooltip = "Astrict — Your team's memory, automated";
  statusBarItem.command = "astrict.scanFile";
  statusBarItem.show();
  context.subscriptions.push(statusBarItem);

  // Get Python path from config
  const config = vscode.workspace.getConfiguration("astrict");
  const pythonPath = config.get<string>("pythonPath", "python");
  const enabled = config.get<boolean>("enabled", true);

  if (!enabled) {
    statusBarItem.text = "$(shield) Astrict (disabled)";
    return;
  }

  // Server options: run the Python LSP server
  const serverOptions: ServerOptions = {
    command: pythonPath,
    args: ["-m", "astrict.server.lsp"],
    options: {
      cwd: vscode.workspace.workspaceFolders?.[0]?.uri.fsPath,
    },
  };

  // Client options
  const clientOptions: LanguageClientOptions = {
    documentSelector: [
      { scheme: "file", language: "python" },
      { scheme: "file", language: "javascript" },
      { scheme: "file", language: "typescript" },
      { scheme: "file", language: "go" },
      { scheme: "file", language: "java" },
    ],
    synchronize: {
      fileEvents: vscode.workspace.createFileSystemWatcher(
        "**/.astrict/*.yaml"
      ),
    },
  };

  // Create and start client
  client = new LanguageClient(
    "astrict",
    "Astrict Language Server",
    serverOptions,
    clientOptions
  );

  client.start().then(() => {
    console.log("Astrict LSP server started");
    statusBarItem.text = "$(shield) Astrict ✓";
  }).catch((err) => {
    console.error("Failed to start Astrict server:", err);
    statusBarItem.text = "$(shield) Astrict ✗";
    vscode.window.showWarningMessage(
      `Astrict: Could not start server. Ensure Python and astrict are installed.\n` +
      `Run: pip install astrict`
    );
  });

  // Register commands
  context.subscriptions.push(
    vscode.commands.registerCommand("astrict.scanFile", () => {
      const editor = vscode.window.activeTextEditor;
      if (editor) {
        // Trigger a re-scan by sending a change notification
        vscode.window.showInformationMessage("Astrict: Scanning current file...");
        // The LSP server handles scanning on file events
      }
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("astrict.scanProject", async () => {
      const terminal = vscode.window.createTerminal("Astrict Scan");
      terminal.show();
      terminal.sendText("astrict scan --verbose");
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("astrict.init", async () => {
      const terminal = vscode.window.createTerminal("Astrict Init");
      terminal.show();
      terminal.sendText("astrict init");
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("astrict.explainRule", async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor) return;

      // Get diagnostics at cursor
      const diagnostics = vscode.languages.getDiagnostics(editor.document.uri);
      const cursorLine = editor.selection.active.line;

      const astrict_diag = diagnostics.find(
        (d) => d.source === "astrict" && d.range.start.line === cursorLine
      );

      if (astrict_diag && astrict_diag.code) {
        const terminal = vscode.window.createTerminal("Astrict Explain");
        terminal.show();
        terminal.sendText(`astrict explain ${astrict_diag.code}`);
      } else {
        vscode.window.showInformationMessage(
          "No Astrict violation at cursor position."
        );
      }
    })
  );
}

export function deactivate(): Thenable<void> | undefined {
  if (client) {
    return client.stop();
  }
  return undefined;
}
