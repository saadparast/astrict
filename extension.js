"use strict";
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
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
Object.defineProperty(exports, "__esModule", { value: true });
exports.activate = activate;
exports.deactivate = deactivate;
const vscode = __importStar(require("vscode"));
const node_1 = require("vscode-languageclient/node");
let client;
let statusBarItem;
function activate(context) {
    console.log("Astrict extension activating...");
    // Status bar
    statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
    statusBarItem.text = "$(shield) Astrict";
    statusBarItem.tooltip = "Astrict — Your team's memory, automated";
    statusBarItem.command = "astrict.scanFile";
    statusBarItem.show();
    context.subscriptions.push(statusBarItem);
    // Get Python path from config
    const config = vscode.workspace.getConfiguration("astrict");
    const pythonPath = config.get("pythonPath", "python");
    const enabled = config.get("enabled", true);
    if (!enabled) {
        statusBarItem.text = "$(shield) Astrict (disabled)";
        return;
    }
    // Server options: run the Python LSP server
    const serverOptions = {
        command: pythonPath,
        args: ["-m", "astrict.server.lsp"],
        options: {
            cwd: vscode.workspace.workspaceFolders?.[0]?.uri.fsPath,
        },
    };
    // Client options
    const clientOptions = {
        documentSelector: [
            { scheme: "file", language: "python" },
            { scheme: "file", language: "javascript" },
            { scheme: "file", language: "typescript" },
            { scheme: "file", language: "go" },
            { scheme: "file", language: "java" },
        ],
        synchronize: {
            fileEvents: vscode.workspace.createFileSystemWatcher("**/.astrict/*.yaml"),
        },
    };
    // Create and start client
    client = new node_1.LanguageClient("astrict", "Astrict Language Server", serverOptions, clientOptions);
    client.start().then(() => {
        console.log("Astrict LSP server started");
        statusBarItem.text = "$(shield) Astrict ✓";
    }).catch((err) => {
        console.error("Failed to start Astrict server:", err);
        statusBarItem.text = "$(shield) Astrict ✗";
        vscode.window.showWarningMessage(`Astrict: Could not start server. Ensure Python and astrict are installed.\n` +
            `Run: pip install astrict`);
    });
    // Register commands
    context.subscriptions.push(vscode.commands.registerCommand("astrict.scanFile", () => {
        const editor = vscode.window.activeTextEditor;
        if (editor) {
            // Trigger a re-scan by sending a change notification
            vscode.window.showInformationMessage("Astrict: Scanning current file...");
            // The LSP server handles scanning on file events
        }
    }));
    context.subscriptions.push(vscode.commands.registerCommand("astrict.scanProject", async () => {
        const terminal = vscode.window.createTerminal("Astrict Scan");
        terminal.show();
        terminal.sendText("astrict scan --verbose");
    }));
    context.subscriptions.push(vscode.commands.registerCommand("astrict.init", async () => {
        const terminal = vscode.window.createTerminal("Astrict Init");
        terminal.show();
        terminal.sendText("astrict init");
    }));
    context.subscriptions.push(vscode.commands.registerCommand("astrict.explainRule", async () => {
        const editor = vscode.window.activeTextEditor;
        if (!editor)
            return;
        // Get diagnostics at cursor
        const diagnostics = vscode.languages.getDiagnostics(editor.document.uri);
        const cursorLine = editor.selection.active.line;
        const astrict_diag = diagnostics.find((d) => d.source === "astrict" && d.range.start.line === cursorLine);
        if (astrict_diag && astrict_diag.code) {
            const terminal = vscode.window.createTerminal("Astrict Explain");
            terminal.show();
            terminal.sendText(`astrict explain ${astrict_diag.code}`);
        }
        else {
            vscode.window.showInformationMessage("No Astrict violation at cursor position.");
        }
    }));
}
function deactivate() {
    if (client) {
        return client.stop();
    }
    return undefined;
}
//# sourceMappingURL=extension.js.map