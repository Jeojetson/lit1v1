/* LitLens uploaded Python bot worker. Runs player.py in Pyodide off the UI thread. */
const PYODIDE_VERSION = "314.0.6";
const PYODIDE_BASE = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;
let pyodide = null;
let runtimePromise = null;
let botLoaded = false;
let stdoutLines = [];
let stderrLines = [];

function pushLine(bucket, line) {
  if (line == null || line === "") return;
  bucket.push(String(line));
  if (bucket.length > 120) bucket.splice(0, bucket.length - 120);
}
function drainLogs() {
  const logs = { stdout: stdoutLines.splice(0), stderr: stderrLines.splice(0) };
  return logs;
}
async function fetchText(url) {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error(`Failed to load ${url}: HTTP ${res.status}`);
  return await res.text();
}
async function ensureRuntime() {
  if (runtimePromise) return runtimePromise;
  runtimePromise = (async () => {
    postMessage({ type: "status", status: "runtime", message: "Loading Python runtime…" });
    importScripts(`${PYODIDE_BASE}pyodide.js`);
    pyodide = await loadPyodide({ indexURL: PYODIDE_BASE });
    pyodide.setStdout({ batched: line => pushLine(stdoutLines, line) });
    pyodide.setStderr({ batched: line => pushLine(stderrLines, line) });
    const [utilsSource, bridgeSource] = await Promise.all([
      fetchText("./utils.py"),
      fetchText("./friend_bot_bridge.py"),
    ]);
    pyodide.FS.writeFile("utils.py", utilsSource);
    pyodide.FS.writeFile("friend_bot_bridge.py", bridgeSource);
    await pyodide.runPythonAsync("import friend_bot_bridge");
    postMessage({ type: "status", status: "runtime-ready", message: `Python ${pyodide.runPython("import sys; sys.version.split()[0]")} ready` });
    return pyodide;
  })();
  return runtimePromise;
}
async function bridgeCall(fn, payload = {}) {
  await ensureRuntime();
  const payloadText = JSON.stringify(payload);
  pyodide.globals.set("__litlens_fn", fn);
  pyodide.globals.set("__litlens_payload", payloadText);
  const raw = await pyodide.runPythonAsync(`
import friend_bot_bridge as _litlens_bridge
_litlens_bridge.call_json(__litlens_fn, __litlens_payload)
`);
  return JSON.parse(String(raw));
}
async function loadSource(source) {
  await ensureRuntime();
  pyodide.FS.writeFile("player.py", source);
  // Load known Pyodide packages referenced by imports (e.g. numpy) before import.
  await pyodide.loadPackagesFromImports(source, {
    messageCallback: msg => postMessage({ type: "status", status: "package", message: msg }),
    errorCallback: msg => pushLine(stderrLines, msg),
  });
  const result = await bridgeCall("validate", { path: "player.py" });
  botLoaded = !!result.ok;
  return result;
}

self.onmessage = async event => {
  const { id, command, payload = {} } = event.data || {};
  const started = performance.now();
  drainLogs();
  try {
    let result;
    if (command === "validate") result = await loadSource(String(payload.source || ""));
    else {
      if (!botLoaded) {
        if (!payload.source) throw new Error("No validated player.py is loaded");
        const validation = await loadSource(String(payload.source));
        if (!validation.ok) throw new Error([validation.missingMethods?.length ? `missing methods: ${validation.missingMethods.join(", ")}` : "", validation.signatureErrors?.length ? `signature errors: ${validation.signatureErrors.join(" | ")}` : ""].filter(Boolean).join("; "));
      }
      if (command === "start") result = await bridgeCall("start", payload.config || {});
      else if (command === "sync") result = await bridgeCall("sync", payload.state || {});
      else if (command === "choose") result = await bridgeCall("choose", { seat: payload.seat });
      else if (command === "choose-next") result = await bridgeCall("choose_next", { seat: payload.seat, candidates: payload.candidates || [] });
      else if (command === "diagnostics") result = await bridgeCall("diagnostics", {});
      else if (command === "reset") result = await bridgeCall("reset", {});
      else throw new Error(`Unknown worker command: ${command}`);
    }
    postMessage({ id, ok: true, result, runtimeMs: performance.now() - started, logs: drainLogs() });
  } catch (error) {
    postMessage({ id, ok: false, error: error?.stack || error?.message || String(error), runtimeMs: performance.now() - started, logs: drainLogs() });
  }
};
