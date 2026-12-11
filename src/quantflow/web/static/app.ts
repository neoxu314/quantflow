import { 
    MARKET_SUFFIX, 
    SETTINGS_FIELD_MAP, 
    getNestedValue, 
    setNestedValue,
    formatStockCode,
    isActiveRunStatus,
    escapeHtml,
    mdToHtml,
    countMarkdownTasks,
    toggleMarkdownTask,
    buildStrategyNotesTemplate,
    computeParamDiff,
    parseParamInputValue,
    formatDeltaBadge,
    summarizeChangedParams
} from "./utils.js";

interface WatchlistItem {
    code: string;
    name?: string;
    tags: string[];
}

interface WatchlistMeta {
    kind?: "custom" | "index";
    readonly?: boolean;
    market?: string | null;
    marketLabel?: string | null;
    updatedAt?: string | null;
    scheduleLabel?: string | null;
    nextRebalanceDate?: string | null;
    updateRecommended?: boolean;
    updateReason?: string;
}

interface WatchlistData extends WatchlistMeta {
    filename: string;
    name: string;
    description: string;
    items: WatchlistItem[];
}

interface WatchlistSummary extends WatchlistMeta {
    filename: string;
    name: string;
    itemCount: number;
    path: string;
}

interface TaskData {
    id: string;
    filename: string;
    name: string;
    watchlist: string;
    strategies: string[];
    days_back?: number | null;
}

interface StrategyInfo {
    id: string;
    name: string;
    type: string;
}

interface LibraryStrategyInfo {
    id: string;
    name: string;
    type: string;
    description: string;
    min_lookback_days: number;
    required_indicators: string[];
    has_notes?: boolean;
    open_todo_count?: number;
    done_todo_count?: number;
    notes_updated_at?: string | null;
}

interface StrategyNotePayload {
    strategy_id: string;
    strategy_name: string;
    content: string;
    has_notes: boolean;
    open_todo_count: number;
    done_todo_count: number;
    updated_at: string | null;
    path: string;
}

interface LibraryIndicatorInfo {
    name: string;
    category: string;
    params: Record<string, any>;
    required_fields: string[];
    output_fields: string[];
    lookback_bars: number;
}

// Run record type for Runs feature
interface RunRecord {
    id: string;
    name: string;
    run_type: string;
    config: Record<string, any>;
    status: string;
    created_at: string;
    started_at: string | null;
    finished_at: string | null;
    duration_ms: number | null;
    error: string | null;
    output_path: string | null;
    report_path: string | null;
    signal_count: number;
    preset_id: string | null;
    log_path: string | null;
    progress?: RunProgress | null;
}

interface RunProgress {
    current: number;
    total: number;
    percentage: number;
    phase?: "download" | "analysis";
    task?: string | null;
    sequence?: number;
}

interface FunnelStepInfo {
    id: string;
    label: string;
    sequential_passed: number;
    sequential_dropped: number;
    independent_passed: number;
    independent_rate: number;
    leave_one_out_signals: number;
    leave_one_out_gain: number;
}

interface FunnelNearMiss {
    code: string;
    name: string;
    failed_step_id: string;
    failed_step_label: string;
    failed_detail: string;
}

interface StrategyFunnelDiag {
    strategy: string;
    strategy_id: string | null;
    signal_type: string;
    analyzed: number;
    matched: number;
    steps: FunnelStepInfo[];
    near_misses: FunnelNearMiss[];
    near_miss_total: number;
}

interface DiagnosticsResponse {
    supported: boolean;
    reason?: string;
    source_run_id?: string;
    run_type?: string;
    task_name?: string;
    available_tasks?: string[];
    as_of?: string | null;
    adjust?: string | null;
    replayed_from?: string | null;
    strategies?: string[];
    indicator_params?: Record<string, Record<string, any>>;
    summary?: Record<string, any>;
    diagnostics?: StrategyFunnelDiag[];
}

interface SimulateResponse {
    ok: boolean;
    source_run_id: string;
    task_name: string;
    available_tasks: string[];
    as_of: string | null;
    adjust: string | null;
    baseline: {
        strategies: string[];
        indicator_params: Record<string, Record<string, any>>;
        signal_count: number;
        analyzed: number;
        total: number;
        diagnostics: StrategyFunnelDiag[];
    };
    simulated: {
        strategies: string[];
        indicator_params: Record<string, Record<string, any>>;
        changed_params: Record<string, Record<string, { from: any; to: any }>>;
        signal_count: number;
        buy_signal_count: number;
        sell_signal_count: number;
        summary: Record<string, any>;
        diagnostics: StrategyFunnelDiag[];
        signals: Record<string, any>[];
        duration_ms: number;
    };
}

interface SimTrialRecord {
    label: string;
    strategies: string[];
    params: Record<string, Record<string, any>>;
    result: SimulateResponse;
}

interface SimSessionState {
    taskName: string | null;
    loading: boolean;
    loadError: string | null;
    baseline: DiagnosticsResponse | null;
    draftStrategies: string[];
    draftParams: Record<string, Record<string, any>>;
    viewMode: "baseline" | "simulated";
    lastSimulation: SimulateResponse | null;
    trials: SimTrialRecord[];
    busy: boolean;
    simError: string | null;
    replaying: boolean;
}

interface TaskFileInfo {
    filename: string;
    taskCount: number;
}

const state = {
    watchlists: [] as WatchlistSummary[],
    selectedWatchlist: null as string | null,
    currentWatchlistData: null as WatchlistData | null,
    watchlistDirty: false,
    tasks: [] as TaskData[],
    strategies: [] as StrategyInfo[],
    taskFiles: [] as TaskFileInfo[],
    selectedTaskFile: "" as string,
    rawConfig: {} as Record<string, unknown>,
    // Runs (new)
    runsList: [] as RunRecord[],
    selectedRunId: null as string | null,
    selectedRun: null as RunRecord | null,
    // Library (new) data
    libraryStrategies: [] as LibraryStrategyInfo[],
    libraryIndicators: [] as LibraryIndicatorInfo[],
    currentIndicatorConfig: null as string | null,
    // Strategy notes drawer state
    activeNotesStrategyId: null as string | null,
    notesSavedContent: "",
    notesDraftContent: "",
    notesMode: "preview" as "preview" | "split" | "edit",
    notesDirty: false,
    notesSaving: false,
    // Index watchlist refresh state
    refreshingWatchlist: null as string | null,
    refreshingAllIndices: false,
    // Per-run diagnostics & read-only simulation state
    simSessions: new Map<string, SimSessionState>(),
};

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
    const resp = await fetch(path, {
        headers: { "Content-Type": "application/json" },
        ...options,
    });
    if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: resp.statusText }));
        throw new Error(err.detail || `HTTP ${resp.status}`);
    }
    return resp.json();
}

async function init() {
    setupEventListeners();
    // Load core and library data in parallel
    await Promise.allSettled([loadStrategies(), loadWatchlists(), loadTaskFiles(), loadConfig(), loadLibraryStrategies(), loadLibraryIndicators(), loadRuns()]);
    if (state.taskFiles.length > 0) {
        selectTaskFile(state.taskFiles[0].filename);
    } else {
        selectTaskFile("");
    }
    window.addEventListener("beforeunload", (e) => {
        if (state.watchlistDirty) {
            e.preventDefault();
            (e as BeforeUnloadEvent).returnValue = "";
        }
    });
}

async function loadStrategies() {
    const res = await api<{ strategies: StrategyInfo[] }>("/api/strategies");
    state.strategies = res.strategies;
}

// Library data fetchers
async function loadLibraryStrategies() {
    const res = await api<{ strategies: LibraryStrategyInfo[] }>("/api/library/strategies");
    state.libraryStrategies = res.strategies;
    renderLibraryStrategies();
}

async function loadLibraryIndicators() {
    const res = await api<{ indicators: LibraryIndicatorInfo[] }>("/api/library/indicators");
    state.libraryIndicators = res.indicators;
    renderLibraryIndicators();
}

async function loadWatchlists() {
    state.watchlists = await api<WatchlistSummary[]>("/api/watchlists");
    renderWatchlistSidebar();
}

// Runs data fetch
let runsPollingTimer: ReturnType<typeof setInterval> | null = null;
let activeRunTab = "config";

async function loadRuns() {
    try {
        const res = await api<{ runs: RunRecord[] }>("/api/runs/");
        state.runsList = res.runs || [];
        renderRunsList();
        // Refresh detail panel if a run status changed
        if (state.selectedRunId) {
            const updated = state.runsList.find(r => r.id === state.selectedRunId);
            if (updated && updated.status !== state.selectedRun?.status) {
                state.selectedRun = updated;
                renderRunsDetail(updated);
                if (!isActiveRunStatus(updated.status)) {
                    if (sseSource) { sseSource.close(); sseSource = null; sseTargetRunId = null; }
                } else {
                    connectSSE(updated.id);
                }
            } else if (updated?.progress) {
                applyRunProgress(updated.id, updated.progress);
            }
        }
    } catch (e) {
        console.error('Failed to load runs:', e);
    }
}

function startRunsPolling() {
    if (runsPollingTimer) return;
    runsPollingTimer = setInterval(loadRuns, 3000);
}

function stopRunsPolling() {
    if (runsPollingTimer) {
        clearInterval(runsPollingTimer);
        runsPollingTimer = null;
    }
}

function renderRunsList() {
    const list = document.getElementById('runs-list')!;
    if (!list) return;
    if (!state.runsList || state.runsList.length === 0) {
        list.innerHTML = '<li class="text-gray-400 text-sm text-center py-8">No runs yet</li>';
        return;
    }
    list.innerHTML = state.runsList.map(r => {
        const active = state.selectedRunId === r.id ? 'bg-blue-50 border-l-2 border-blue-500' : '';
        const time = new Date(r.created_at).toLocaleString();
        return `<li class="px-3 py-2 rounded cursor-pointer hover:bg-gray-100 ${active}" data-run-id="${r.id}">` +
            `<div class="flex items-center justify-between">` +
            `<div class="flex-1 min-w-0"><div class="font-medium text-sm truncate">${escapeHtml(r.name)}</div>` +
            `<div class="text-xs text-gray-500">${r.run_type} • ${r.status} • ${time}</div></div>` +
            `<button class="ml-2 text-gray-400 hover:text-red-500 p-1 rounded flex-shrink-0" onclick="event.stopPropagation(); deleteRun('${r.id}')" title="Delete run">✕</button>` +
            `</div></li>`;
    }).join('');
    list.querySelectorAll('[data-run-id]').forEach(el => {
        el.addEventListener('click', () => {
            const id = (el as HTMLElement).dataset.runId!;
            selectRun(id);
        });
    });
}

async function selectRun(runId: string) {
    if (state.selectedRunId !== runId) {
        activeRunTab = "config";
        sseSource?.close();
        sseSource = null;
        sseTargetRunId = null;
    }
    state.selectedRunId = runId;
    renderRunsList();
    try {
        const data = await api<{ run: RunRecord }>(`/api/runs/${runId}`);
        if (state.selectedRunId !== runId) return;
        state.selectedRun = data.run;
        renderRunsDetail(state.selectedRun);
        if (isActiveRunStatus(data.run.status)) {
            connectSSE(runId);
        }
    } catch (e) {
        console.error('Failed to load run details:', e);
    }
}

// ---- Runs detail rendering (4 sub-tabs) ----

function renderRunsDetail(run: RunRecord | null) {
    const emptyState = document.getElementById("runs-empty-state")!;
    const detail = document.getElementById("runs-detail")!;
    if (!run) {
        emptyState.classList.remove("hidden");
        detail.classList.add("hidden");
        return;
    }
    emptyState.classList.add("hidden");
    detail.classList.remove("hidden");

    // Toggle Funnel & Simulate sub-tab (only for strategy runs)
    const diagBtn = document.getElementById("run-subtab-diagnostics");
    const supportsDiag = run.run_type === "watchlist_run" || run.run_type === "task_run";
    if (diagBtn) diagBtn.classList.toggle("hidden", !supportsDiag);
    if (!supportsDiag && activeRunTab === "diagnostics") {
        activeRunTab = "config";
    }

    // Render all sub-tab panels
    renderConfigTab(run);
    renderProgressTab(run);
    renderReportTab(run);
    renderDiagnosticsTab(run);
    renderFilesTab(run);

    showRunTab(activeRunTab);
}

function showRunTab(tab: string) {
    activeRunTab = tab;
    document.querySelectorAll<HTMLElement>(".run-subtab").forEach(button => {
        const active = button.dataset.runtab === tab;
        button.style.borderColor = active ? "#3b82f6" : "transparent";
        button.style.color = active ? "#2563eb" : "#6b7280";
    });
    document.querySelectorAll(".run-tab-content").forEach(panel => {
        panel.classList.toggle("hidden", panel.id !== `runtab-${tab}`);
    });
    if (tab === "diagnostics" && state.selectedRun) {
        ensureRunDiagnosticsLoaded(state.selectedRun);
    }
}

function renderConfigTab(run: RunRecord) {
    const panel = document.getElementById("runtab-config")!;
    let html = `<div class="space-y-2 text-sm">
        <div class="grid grid-cols-2 gap-x-4 gap-y-1">
            <span class="text-gray-500">Type:</span><span class="font-mono">${run.run_type}</span>
            <span class="text-gray-500">Status:</span><span>${run.status}</span>`;
    if (run.started_at) html += `<span class="text-gray-500">Started:</span><span>${new Date(run.started_at).toLocaleString()}</span>`;
    if (run.finished_at) html += `<span class="text-gray-500">Finished:</span><span>${new Date(run.finished_at).toLocaleString()}</span>`;
    if (run.duration_ms) html += `<span class="text-gray-500">Duration:</span><span>${(run.duration_ms / 1000).toFixed(1)}s</span>`;
    if (run.run_type === "stock_scan") {
        if (run.config?.code) html += `<span class="text-gray-500">Code:</span><span class="font-mono">${escapeHtml(run.config.code)}</span>`;
        if (run.config?.start_date) html += `<span class="text-gray-500">Start:</span><span class="font-mono">${escapeHtml(run.config.start_date)}</span>`;
        if (run.config?.end_date) html += `<span class="text-gray-500">End:</span><span class="font-mono">${escapeHtml(run.config.end_date)}</span>`;
        if (run.config?.indicators) {
            const indNames = (run.config.indicators as string[]).join(", ");
            html += `<span class="text-gray-500">Indicators:</span><span class="font-mono">${escapeHtml(indNames)}</span>`;
        }
        if (run.config?.output_path) html += `<span class="text-gray-500">Output:</span><span class="font-mono text-xs">${escapeHtml(run.output_path || run.config.output_path)}</span>`;
    }
    if (run.signal_count) {
        const label = run.run_type === "stock_scan" ? "Bars:" : "Signals:";
        html += `<span class="text-gray-500">${label}</span><span>${run.signal_count}</span>`;
    }
    if (run.config?.replayed_from) {
        html += `<span class="text-gray-500">Replayed From:</span><span class="font-mono text-xs text-blue-700">${escapeHtml(run.config.replayed_from)}</span>`;
    }
    if (run.config?.indicator_overrides && Object.keys(run.config.indicator_overrides).length > 0) {
        html += `<span class="text-gray-500">Indicator Overrides:</span><span class="font-mono text-xs">${escapeHtml(JSON.stringify(run.config.indicator_overrides))}</span>`;
    }
    if (run.error) html += `<span class="text-gray-500">Error:</span><span class="text-red-600">${escapeHtml(run.error)}</span>`;
    html += `</div></div>`;
    html += `<details class="mt-3"><summary class="text-sm text-gray-500 cursor-pointer">Raw Config (JSON)</summary>
        <pre class="mt-2 bg-gray-50 p-3 rounded text-xs overflow-x-auto">${escapeHtml(JSON.stringify(run.config, null, 2))}</pre></details>`;
    const checkResume = (run.status === "failed" || run.status === "partial" ||
                         run.status === "cancelled" || run.status === "interrupted") &&
                        (run.run_type === "task_run" || run.run_type === "watchlist_run");
    html += `<div class="flex gap-2 mt-4 pt-3 border-t">
        <button onclick="runAgain('${run.id}')" class="text-sm px-3 py-1 bg-blue-500 text-white rounded hover:bg-blue-600">▶ Run Again</button>
        ${checkResume ? '<span id="resume-action"></span>' : ""}
    </div>`;
    panel.innerHTML = html;
    const resumeAction = panel.querySelector("#resume-action");
    if (resumeAction) {
        api<{ can_resume: boolean; reason?: string }>(`/api/runs/${run.id}/checkpoint`)
            .then(checkpoint => {
                if (!resumeAction.isConnected) return;
                if (!checkpoint.can_resume) {
                    if (checkpoint.reason && checkpoint.reason !== "no_checkpoint") {
                        resumeAction.textContent = checkpoint.reason;
                    }
                    return;
                }
                const button = document.createElement("button");
                button.textContent = "⏵ Resume";
                button.className = "text-sm px-3 py-1 bg-amber-500 text-white rounded hover:bg-amber-600";
                button.onclick = () => resumeRun(run.id);
                resumeAction.append(button);
            }).catch(() => {
                if (resumeAction.isConnected) resumeAction.textContent = "Cannot check checkpoint";
            });
    }
}

function renderProgressTab(run: RunRecord) {
    stopLogPolling();
    const panel = document.getElementById("runtab-progress")!;
    let statusHtml = "";
    if (run.status === "completed") {
        const label = run.run_type === "stock_scan" ? "bar(s)" : "signal(s)";
        statusHtml = `<div class="text-center py-2"><div class="text-2xl mb-1">✅</div>
            <div class="text-lg font-medium">Complete</div>
            ${run.signal_count ? `<div class="text-sm text-gray-500 mt-1">${run.signal_count} ${label}</div>` : ""}</div>`;
    } else if (run.status === "partial") {
        statusHtml = `<div class="text-center py-2 text-amber-600">Partially complete — review data coverage in the report.
            ${run.error ? escapeHtml(run.error) : ""}</div>`;
    } else if (run.status === "failed") {
        statusHtml = `<div class="text-center py-2"><div class="text-2xl mb-1">❌</div>
            <div class="text-lg font-medium text-red-600">Failed</div>
            <div class="text-sm text-red-500 mt-1">${escapeHtml(run.error || "unknown")}</div></div>`;
    } else if (run.status === "interrupted") {
        statusHtml = `<div class="text-center py-2"><div class="text-2xl mb-1">⚠️</div>
            <div class="text-lg font-medium text-yellow-600">Interrupted</div>
            <div class="text-sm text-gray-500 mt-1">${escapeHtml(run.error || "Server restarted while run was active")}</div></div>`;
    } else if (["running", "cancelling"].includes(run.status)) {
        statusHtml = `<div class="space-y-1">
            <div class="h-3 bg-gray-200 rounded overflow-hidden">
                <div id="run-progress-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" class="h-full bg-blue-500 transition-all" style="width:0%"></div>
            </div>
            <div id="run-progress-text" class="text-sm text-gray-600">${run.status === "cancelling" ? "Stopping — waiting for the current request..." : "Starting..."}</div>
        </div>`;
    } else {
        statusHtml = `<div class="text-gray-500 text-center py-4">Status: ${run.status}</div>`;
    }

    // Read the latest lines from the run's log file, including after completion.
    // SSE progress events use a separate update path.
    const logBox = `<div class="mt-3">
        <div class="flex items-center justify-between mb-1">
            <span class="text-xs font-medium text-gray-500">Log file</span>
            <span id="run-log-path" class="text-xs text-gray-400 font-mono truncate max-w-[70%]" title="${run.log_path || ''}">${run.log_path || '—'}</span>
        </div>
        <div id="run-log-container" class="bg-gray-900 text-green-400 font-mono text-xs p-3 rounded h-64 overflow-y-auto whitespace-pre-wrap"></div>
    </div>`;
    panel.innerHTML = statusHtml + logBox;
    if (run.progress) applyRunProgress(run.id, run.progress);

    loadRealLog(run.id, false);
    if (["running", "cancelling"].includes(run.status)) {
        connectSSE(run.id);
        startLogPolling(run.id);
    }
}

let logPollTimer: number | null = null;

function stopLogPolling() {
    if (logPollTimer !== null) {
        window.clearInterval(logPollTimer);
        logPollTimer = null;
    }
}

function startLogPolling(runId: string) {
    stopLogPolling();
    logPollTimer = window.setInterval(() => loadRealLog(runId, true), 2000);
}

async function loadRealLog(runId: string, appendOnly: boolean) {
    try {
        const res = await api<{ content: string; exists: boolean; path: string | null; message?: string }>(
            `/api/runs/${runId}/logs?tail=500`);
        const container = document.getElementById("run-log-container");
        if (!container || state.selectedRunId !== runId) return;
        if (!res.exists) {
            if (!appendOnly) {
                container.textContent = res.message || "Log not available yet";
            }
            return;
        }
        // Replace the displayed tail with the current file tail on each poll.
        container.textContent = res.content || "(log file is empty)";
        container.scrollTop = container.scrollHeight;
    } catch (_e) {
        // transient — keep whatever is rendered
    }
}

function renderReportTab(run: RunRecord) {
    const panel = document.getElementById("runtab-report")!;
    if (isActiveRunStatus(run.status)) {
        panel.innerHTML = '<div class="text-gray-500 text-center py-8">Report available after completion</div>';
        return;
    }

    if (run.run_type === "stock_scan") {
        const code = run.config?.code || run.name;
        panel.innerHTML = '<div class="text-sm text-gray-500 text-center">Loading indicator data...</div>';
        api<{ data: Record<string, any>[] | null; code?: string; bar_count?: number; message?: string; legacy_warning?: string }>(`/api/runs/${run.id}/indicator-data`)
            .then(data => {
                if (!data.data || data.data.length === 0) {
                    panel.innerHTML = `<div class="text-gray-500 text-center py-8">${escapeHtml(data.message || "No indicator data")}</div>`;
                    return;
                }
                const cols = Object.keys(data.data[0]).filter(k => k !== "index");
                const ohlcvCols = ["date","open","high","low","close","volume"];
                const otherCols = cols.filter(c => !ohlcvCols.includes(c));
                const orderedCols = [...ohlcvCols.filter(c => cols.includes(c)), ...otherCols];

                let html = data.legacy_warning ? '<div class="text-amber-700 mb-2">This older report may have been replaced by a later run.</div>' : '';
                html += `<div class="mb-2 text-sm text-gray-600">Stock: <span class="font-mono font-semibold">${data.code || code}</span>`;
                if ((run.config as any)?.start_date) {
                    html += ` | Range: <span class="font-mono">${(run.config as any).start_date} → ${(run.config as any).end_date || (run.config as any).start_date}</span>`;
                }
                html += ` | Total bars: ${data.bar_count || data.data.length}</div>`;
                html += '<div style="overflow-x:auto"><table class="min-w-full divide-y divide-gray-200 text-xs"><thead class="bg-gray-50"><tr>';
                orderedCols.forEach(c => {
                    html += `<th class="px-2 py-1 text-left font-medium text-gray-500 uppercase tracking-wider">${c}</th>`;
                });
                html += '</tr></thead><tbody class="bg-white divide-y divide-gray-100">';
                const rows = data.data.slice(-100).reverse();
                rows.forEach(row => {
                    html += '<tr>';
                    orderedCols.forEach(c => {
                        const v = row[c] !== null && row[c] !== undefined ? row[c] : '-';
                        const fmt = (typeof v === 'number') ? v.toFixed(4) : v;
                        const fontClass = (c === 'K'|| c === 'D' || c === 'J' || c === 'MACD' || c === 'RSI') ? 'font-mono' : '';
                        html += `<td class="px-2 py-1 ${fontClass}">${fmt}</td>`;
                    });
                    html += '</tr>';
                });
                html += '</tbody></table></div>';
                if (data.data.length > 100) {
                    html += `<div class="text-xs text-gray-400 mt-1 text-center">Showing last 100 of ${data.data.length} bars</div>`;
                }
                panel.innerHTML = html;
            }).catch(() => { panel.innerHTML = '<div class="text-red-500 text-center">Failed to load</div>'; });
        return;
    }

    panel.innerHTML = '<div class="text-sm text-gray-500 text-center">Loading...</div>';
    api<{ report: string | null; message?: string; legacy_warning?: string; partial?: boolean }>(`/api/runs/${run.id}/report`)
        .then(data => {
            if (data.report) {
                const warning = data.legacy_warning ? '<div class="text-amber-700 mb-2">This older report may have been replaced by a later run.</div>' : '';
                const download = data.partial ? `<a class="text-blue-600 underline" href="/api/runs/${encodeURIComponent(run.id)}/report?download=true" download>Download partial report</a>` : '';
                panel.innerHTML = warning + download + `<div class="prose max-w-none">${mdToHtml(data.report)}</div>`;
            } else {
                panel.innerHTML = `<div class="text-gray-500 text-center py-8">${escapeHtml(data.message || "No content")}</div>`;
            }
        }).catch(() => { panel.innerHTML = '<div class="text-red-500 text-center">Failed to load</div>'; });
}

// ---- Funnel Diagnostics & Read-Only Snapshot Simulation ----

const DISTRIBUTION_KEY_PARAMS = new Set([
    "cooldown_days",
    "enable_s1",
    "enable_s2",
    "enable_s3",
    "enable_s4",
    "enable_s5",
]);

function deepClone<T>(obj: T): T {
    return JSON.parse(JSON.stringify(obj));
}

function getOrCreateSimSession(runId: string): SimSessionState {
    let session = state.simSessions.get(runId);
    if (!session) {
        session = {
            taskName: null,
            loading: false,
            loadError: null,
            baseline: null,
            draftStrategies: [],
            draftParams: {},
            viewMode: "baseline",
            lastSimulation: null,
            trials: [],
            busy: false,
            simError: null,
            replaying: false,
        };
        state.simSessions.set(runId, session);
    }
    return session;
}

function getRequiredIndicatorsForStrategies(strategyIds: string[]): string[] {
    const req: string[] = [];
    const seen = new Set<string>();
    for (const sid of strategyIds) {
        const lib = state.libraryStrategies.find(s => s.id === sid);
        for (const indName of lib?.required_indicators || []) {
            if (!seen.has(indName)) {
                seen.add(indName);
                req.push(indName);
            }
        }
    }
    return req;
}

function syncDraftParamsWithStrategies(session: SimSessionState): void {
    const reqInds = getRequiredIndicatorsForStrategies(session.draftStrategies);
    const baseInds = session.baseline?.indicator_params || {};
    for (const indName of reqInds) {
        if (!session.draftParams[indName]) {
            if (baseInds[indName]) {
                session.draftParams[indName] = deepClone(baseInds[indName]);
            } else {
                const libInd = state.libraryIndicators.find(i => i.name === indName);
                if (libInd?.params) {
                    session.draftParams[indName] = deepClone(libInd.params);
                }
            }
        }
    }
}

async function ensureRunDiagnosticsLoaded(run: RunRecord, taskName?: string): Promise<void> {
    if (run.run_type !== "watchlist_run" && run.run_type !== "task_run") return;
    if (isActiveRunStatus(run.status)) return;
    const session = getOrCreateSimSession(run.id);
    if (session.loading) return;
    if (session.baseline && (!taskName || session.taskName === taskName)) {
        renderDiagnosticsTab(run);
        return;
    }
    session.loading = true;
    session.loadError = null;
    renderDiagnosticsTab(run);
    try {
        const qs = taskName ? `?task=${encodeURIComponent(taskName)}` : "";
        const data = await api<DiagnosticsResponse>(`/api/runs/${encodeURIComponent(run.id)}/diagnostics${qs}`);
        if (state.selectedRunId !== run.id) return;
        session.baseline = data;
        session.taskName = data.task_name || taskName || null;
        if (data.supported) {
            session.draftStrategies = [...(data.strategies || [])];
            session.draftParams = deepClone(data.indicator_params || {});
            session.viewMode = "baseline";
            session.lastSimulation = null;
            session.trials = [];
            session.simError = null;
        }
    } catch (e: unknown) {
        session.loadError = (e as Error).message || "Failed to load diagnostics";
    } finally {
        session.loading = false;
        if (state.selectedRunId === run.id) {
            renderDiagnosticsTab(run);
        }
    }
}

function renderFunnelCardsHtml(
    diags: StrategyFunnelDiag[],
    baseDiags: StrategyFunnelDiag[] | null,
    isSim: boolean
): string {
    if (!diags || diags.length === 0) {
        return `<div class="text-sm text-gray-500 py-4 text-center">暂无可用的条件漏斗数据</div>`;
    }
    return diags.map(diag => {
        const baseMatch = baseDiags?.find(b => b.strategy === diag.strategy);
        const deltaBadge = isSim && baseMatch
            ? `<span class="ml-2 text-xs px-1.5 py-0.5 rounded font-semibold ${
                diag.matched > baseMatch.matched
                    ? "bg-emerald-100 text-emerald-700"
                    : diag.matched < baseMatch.matched
                        ? "bg-red-100 text-red-700"
                        : "bg-gray-100 text-gray-600"
            }">${escapeHtml(formatDeltaBadge(baseMatch.matched, diag.matched))}</span>`
            : "";
        const analyzed = diag.analyzed || 0;
        const rowsHtml = (diag.steps || []).map((step, idx) => {
            const pctSeq = analyzed > 0 ? Math.round((step.sequential_passed / analyzed) * 100) : 0;
            const pctInd = Math.round((step.independent_rate || 0) * 1000) / 10;
            const gainCls = step.leave_one_out_gain > 0
                ? "bg-emerald-100 text-emerald-800 font-semibold"
                : "bg-gray-100 text-gray-600";
            return `<tr class="border-t border-gray-100">
                <td class="px-3 py-2 text-xs text-gray-800 font-medium">${idx + 1}. ${escapeHtml(step.label)}</td>
                <td class="px-3 py-2 text-xs">
                    <div class="flex items-center gap-2">
                        <div class="w-20 bg-gray-100 rounded h-2 overflow-hidden flex-shrink-0">
                            <div class="h-full ${isSim ? "bg-amber-500" : "bg-blue-500"}" style="width:${pctSeq}%"></div>
                        </div>
                        <span class="font-mono text-gray-900">${step.sequential_passed}</span>
                        <span class="text-gray-400 font-mono">(-${step.sequential_dropped})</span>
                    </div>
                </td>
                <td class="px-3 py-2 text-xs font-mono text-gray-700">${step.independent_passed}/${analyzed} (${pctInd.toFixed(1)}%)</td>
                <td class="px-3 py-2 text-xs">
                    <span class="inline-block px-2 py-0.5 rounded font-mono ${gainCls}">${step.leave_one_out_signals} (+${step.leave_one_out_gain})</span>
                </td>
            </tr>`;
        }).join("");

        const nearMissHtml = (diag.near_misses && diag.near_misses.length > 0)
            ? `<details class="mt-2 bg-gray-50 rounded border border-gray-200 px-3 py-2">
                <summary class="text-xs font-medium text-gray-700 cursor-pointer">近似命中 Near-Miss（仅差 1 个条件，共 ${diag.near_miss_total} 只，展示前 ${diag.near_misses.length} 只）</summary>
                <div class="mt-2 space-y-1 text-xs">
                    ${diag.near_misses.map(m => `<div class="flex flex-wrap items-center gap-2 text-gray-700">
                        <span class="font-mono font-semibold">${escapeHtml(m.code)}</span>
                        ${m.name ? `<span class="text-gray-500">${escapeHtml(m.name)}</span>` : ""}
                        <span class="text-red-600">未过: ${escapeHtml(m.failed_step_label)}</span>
                        ${m.failed_detail ? `<code class="bg-white border px-1 rounded text-[11px]">${escapeHtml(m.failed_detail)}</code>` : ""}
                    </div>`).join("")}
                </div>
            </details>`
            : "";

        return `<div class="border border-gray-200 rounded-lg p-3 bg-white">
            <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
                <div class="font-medium text-sm text-gray-900">${escapeHtml(diag.strategy)}</div>
                <div class="text-xs text-gray-600">
                    已分析 <span class="font-mono font-semibold">${analyzed}</span> 只 •
                    命中 <span class="font-mono font-semibold">${diag.matched}</span> 只${deltaBadge}
                </div>
            </div>
            <div class="overflow-x-auto">
                <table class="min-w-full text-left">
                    <thead class="bg-gray-50 text-[11px] text-gray-500 uppercase">
                        <tr>
                            <th class="px-3 py-1.5">条件步骤</th>
                            <th class="px-3 py-1.5">顺序漏斗 (淘汰)</th>
                            <th class="px-3 py-1.5">独立通过率</th>
                            <th class="px-3 py-1.5">单条件消融 (只放宽此项)</th>
                        </tr>
                    </thead>
                    <tbody>${rowsHtml}</tbody>
                </table>
            </div>
            ${nearMissHtml}
        </div>`;
    }).join("");
}

function renderParamInputHtml(
    indName: string,
    key: string,
    val: any,
    baseVal: any
): string {
    const changed = JSON.stringify(val) !== JSON.stringify(baseVal);
    const borderCls = changed ? "border-amber-400 bg-amber-50/40" : "border-gray-300 bg-white";
    const baseDisplay = Array.isArray(baseVal) ? `[${baseVal.join(",")}]` : String(baseVal ?? "默认");
    const changedTag = changed
        ? `<span class="ml-1 text-[10px] px-1 py-0.2 rounded bg-amber-100 text-amber-800 font-medium">已改</span>`
        : "";
    let controlHtml = "";
    if (typeof val === "boolean") {
        controlHtml = `<label class="flex items-center gap-2 text-xs text-gray-800 cursor-pointer">
            <input type="checkbox" class="sim-param-input rounded border-gray-300 text-amber-600" data-ind="${escapeHtml(indName)}" data-param="${escapeHtml(key)}" ${val ? "checked" : ""}>
            <span>${val ? "true" : "false"}</span>
        </label>`;
    } else if (Array.isArray(val)) {
        controlHtml = `<input type="text" class="sim-param-input w-full border ${borderCls} rounded px-2 py-1 text-xs font-mono" data-ind="${escapeHtml(indName)}" data-param="${escapeHtml(key)}" value="${escapeHtml(val.join(", "))}">`;
    } else {
        controlHtml = `<input type="number" step="any" class="sim-param-input w-full border ${borderCls} rounded px-2 py-1 text-xs font-mono" data-ind="${escapeHtml(indName)}" data-param="${escapeHtml(key)}" value="${escapeHtml(String(val))}">`;
    }
    return `<div class="p-2 rounded border ${changed ? "border-amber-300 bg-amber-50/30" : "border-gray-200 bg-white"}">
        <div class="flex items-center justify-between gap-1 mb-1">
            <span class="text-xs font-medium text-gray-700 truncate" title="${escapeHtml(key)}">${escapeHtml(key)}${changedTag}</span>
            <span class="text-[10px] text-gray-400 font-mono flex-shrink-0">原: ${escapeHtml(baseDisplay)}</span>
        </div>
        ${controlHtml}
    </div>`;
}

function renderDiagnosticsTab(run: RunRecord) {
    const panel = document.getElementById("runtab-diagnostics");
    if (!panel) return;
    if (run.run_type !== "watchlist_run" && run.run_type !== "task_run") {
        panel.innerHTML = '<div class="text-sm text-gray-500 text-center py-8">单股扫描不支持策略过滤漏斗</div>';
        return;
    }
    if (isActiveRunStatus(run.status)) {
        panel.innerHTML = '<div class="text-sm text-gray-500 text-center py-8">运行完成后可查看过滤漏斗与只读参数试算</div>';
        return;
    }

    const session = getOrCreateSimSession(run.id);
    if (session.loading) {
        panel.innerHTML = '<div class="text-sm text-gray-500 text-center py-8">正在加载快照与过滤漏斗...</div>';
        return;
    }
    if (session.loadError) {
        panel.innerHTML = `<div class="text-sm text-red-600 text-center py-6">${escapeHtml(session.loadError)}</div>`;
        return;
    }
    if (!session.baseline) {
        panel.innerHTML = '<div class="text-sm text-gray-500 text-center py-8">切换到此标签页后将自动加载漏斗诊断</div>';
        return;
    }
    if (!session.baseline.supported) {
        panel.innerHTML = `<div class="text-sm text-amber-700 bg-amber-50 border border-amber-200 rounded p-4 text-center">${escapeHtml(session.baseline.reason || "当前 Run 不支持漏斗诊断")}</div>`;
        return;
    }

    const base = session.baseline;
    const isSim = session.viewMode === "simulated" && session.lastSimulation !== null;
    const sim = session.lastSimulation;
    const activeDiags = isSim ? sim!.simulated.diagnostics : (base.diagnostics || []);
    const baseSummary = base.summary || {};
    const baseSignalCount = Number(baseSummary.signal ?? 0);
    const baseAnalyzed = Number(baseSummary.analyzed ?? 0);
    const baseTotal = Number(baseSummary.total ?? 0);
    const availableTasks = base.available_tasks || [];

    // 1. Immutable frozen snapshot header
    const taskSelectorHtml = availableTasks.length > 1
        ? `<label class="text-xs text-gray-600 flex items-center gap-1.5">任务:
            <select id="sim-task-select" class="border border-gray-300 rounded px-2 py-0.5 text-xs bg-white">
                ${availableTasks.map(t => `<option value="${escapeHtml(t)}" ${t === session.taskName ? "selected" : ""}>${escapeHtml(t)}</option>`).join("")}
            </select>
          </label>`
        : "";

    const headerStripHtml = `<div class="bg-slate-50 border border-slate-200 rounded-lg px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div class="flex flex-wrap items-center gap-2">
            <span class="px-2 py-0.5 rounded bg-slate-200 text-slate-800 font-semibold">原始冻结快照 (只读)</span>
            <span class="text-gray-600">截止: <span class="font-mono">${escapeHtml(base.as_of || "-")}</span></span>
            <span class="text-gray-600">复权: <span class="font-mono">${escapeHtml(base.adjust || "-")}</span></span>
            <span class="text-gray-600">分析覆盖: <span class="font-mono">${baseAnalyzed}/${baseTotal}</span></span>
            <span class="text-gray-600">原始信号: <span class="font-mono font-semibold">${baseSignalCount}</span></span>
            ${base.replayed_from ? `<span class="text-blue-700">派生自: <span class="font-mono">${escapeHtml(base.replayed_from)}</span></span>` : ""}
        </div>
        ${taskSelectorHtml}
    </div>`;

    // 2. View mode banner
    let modeBannerHtml = "";
    if (isSim && sim) {
        const diffChips = summarizeChangedParams(sim.simulated.changed_params);
        const deltaStr = formatDeltaBadge(baseSignalCount, sim.simulated.signal_count);
        modeBannerHtml = `<div class="bg-amber-50 border border-amber-300 rounded-lg px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2 text-xs">
                <span class="font-semibold text-amber-900">🧪 只读试算预览（未修改原 Run）</span>
                <span class="text-amber-800">信号: <span class="font-mono font-semibold">${baseSignalCount} → ${sim.simulated.signal_count} (${escapeHtml(deltaStr)})</span></span>
                <span class="text-amber-700 font-mono">${sim.simulated.duration_ms}ms</span>
                ${diffChips.map(ch => `<span class="px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 font-mono text-[11px]">${escapeHtml(ch)}</span>`).join("")}
            </div>
            <div class="flex items-center gap-2">
                <button id="btn-view-baseline" type="button" class="text-xs px-2.5 py-1 rounded border border-amber-400 bg-white text-amber-900 hover:bg-amber-100">↩ 查看原始结果</button>
                <button id="btn-reset-sim-top" type="button" class="text-xs px-2.5 py-1 rounded border border-gray-300 bg-white text-gray-700 hover:bg-gray-100">↺ 重置参数</button>
            </div>
        </div>`;
    } else {
        modeBannerHtml = `<div class="bg-blue-50/70 border border-blue-200 rounded-lg px-4 py-2 text-xs text-blue-900 flex items-center justify-between">
            <span>当前展示：<strong>原始运行结果</strong>（未修改参数；下方可进行重复只读参数试算）</span>
            ${sim ? `<button id="btn-view-last-sim" type="button" class="text-xs px-2 py-0.5 rounded bg-amber-100 text-amber-900 hover:bg-amber-200">查看最近试算 (${sim.simulated.signal_count} 信号)</button>` : ""}
        </div>`;
    }

    // 3. Trial history chip bar
    let trialBarHtml = "";
    if (session.trials.length > 0) {
        trialBarHtml = `<div class="flex flex-wrap items-center gap-1.5 text-xs">
            <span class="text-gray-500">对比切换:</span>
            <button type="button" id="btn-trial-baseline" class="px-2.5 py-1 rounded-full border ${!isSim ? "bg-blue-600 text-white border-blue-600" : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"}">
                原始结果: ${baseSignalCount} 信号
            </button>
            ${session.trials.map((tr, idx) => {
                const active = isSim && sim === tr.result;
                return `<button type="button" class="sim-trial-chip px-2.5 py-1 rounded-full border ${active ? "bg-amber-500 text-white border-amber-500" : "bg-white text-gray-700 border-gray-300 hover:bg-amber-50"}" data-trial-idx="${idx}">
                    ${escapeHtml(tr.label)}: ${tr.result.simulated.signal_count} 信号
                </button>`;
            }).join("")}
        </div>`;
    }

    // 4. Funnel tables + simulated signals table
    const funnelHtml = renderFunnelCardsHtml(activeDiags, base.diagnostics || null, isSim);
    let simSignalsHtml = "";
    if (isSim && sim) {
        const sigs = sim.simulated.signals || [];
        if (sigs.length > 0) {
            simSignalsHtml = `<div class="border border-amber-200 rounded-lg p-3 bg-white">
                <h4 class="text-sm font-semibold text-gray-900 mb-2">🧪 试算命中股票 (${sigs.length})</h4>
                <div class="overflow-x-auto">
                    <table class="min-w-full divide-y divide-gray-200 text-xs">
                        <thead class="bg-gray-50 text-gray-500 uppercase">
                            <tr>
                                <th class="px-3 py-1.5 text-left">代码</th>
                                <th class="px-3 py-1.5 text-left">名称</th>
                                <th class="px-3 py-1.5 text-left">收盘价</th>
                                <th class="px-3 py-1.5 text-left">命中策略</th>
                                <th class="px-3 py-1.5 text-left">触发原因</th>
                            </tr>
                        </thead>
                        <tbody class="divide-y divide-gray-100">
                            ${sigs.map(item => {
                                const strats = [...(item.matched_buy_strategies || []), ...(item.matched_sell_strategies || [])].join(", ");
                                const closeStr = typeof item.price === "number" ? item.price.toFixed(4) : "-";
                                return `<tr>
                                    <td class="px-3 py-1.5 font-mono font-medium">${escapeHtml(item.code)}</td>
                                    <td class="px-3 py-1.5 text-gray-700">${escapeHtml(item.name || "-")}</td>
                                    <td class="px-3 py-1.5 font-mono">${closeStr}</td>
                                    <td class="px-3 py-1.5 text-blue-700">${escapeHtml(strats)}</td>
                                    <td class="px-3 py-1.5 text-gray-600">${escapeHtml((item.reasons || []).join("; "))}</td>
                                </tr>`;
                            }).join("")}
                        </tbody>
                    </table>
                </div>
            </div>`;
        } else {
            simSignalsHtml = `<div class="border border-amber-200 rounded-lg p-3 bg-white text-xs text-gray-500 text-center">本次试算命中 0 只股票</div>`;
        }
    }

    // 5. What-If Sandbox Card
    const availableStrats: { id: string; name: string }[] =
        state.libraryStrategies.length > 0
            ? state.libraryStrategies.map(s => ({ id: s.id, name: `${s.id} (${s.name})` }))
            : (state.strategies.length > 0
                ? state.strategies.map(s => ({ id: s.id, name: `${s.id} (${s.name})` }))
                : (base.strategies || []).map(id => ({ id, name: id })));

    const reqInds = getRequiredIndicatorsForStrategies(session.draftStrategies);
    const indicatorNamesToShow = reqInds.length > 0 ? reqInds : Object.keys(session.draftParams || {});
    const baselineParams = base.indicator_params || {};

    const indicatorsEditorHtml = indicatorNamesToShow.map(indName => {
        const params = session.draftParams[indName] || {};
        const baseIndParams = baselineParams[indName] || params;
        const keys = Object.keys(params);
        if (keys.length === 0) return "";
        const indChanged = Object.keys(computeParamDiff({ [indName]: baseIndParams }, { [indName]: params })).length > 0;
        if (indName === "Distribution") {
            const primaryKeys = keys.filter(k => DISTRIBUTION_KEY_PARAMS.has(k));
            const advKeys = keys.filter(k => !DISTRIBUTION_KEY_PARAMS.has(k));
            return `<div class="border rounded-lg p-3 bg-white ${indChanged ? "border-amber-300" : "border-gray-200"}">
                <div class="flex items-center justify-between mb-2">
                    <span class="text-xs font-semibold text-gray-800">${escapeHtml(indName)}</span>
                    ${indChanged ? '<span class="text-[10px] px-1.5 py-0.5 rounded bg-amber-100 text-amber-800">参数已修改</span>' : ""}
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                    ${primaryKeys.map(k => renderParamInputHtml(indName, k, params[k], baseIndParams[k])).join("")}
                </div>
                ${advKeys.length > 0 ? `<details class="mt-2">
                    <summary class="text-xs text-gray-500 cursor-pointer hover:text-gray-700">展开高级参数 (${advKeys.length} 项)</summary>
                    <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 mt-2">
                        ${advKeys.map(k => renderParamInputHtml(indName, k, params[k], baseIndParams[k])).join("")}
                    </div>
                </details>` : ""}
            </div>`;
        }
        return `<div class="border rounded-lg p-3 bg-white ${indChanged ? "border-amber-300" : "border-gray-200"}">
            <div class="flex items-center justify-between mb-2">
                <span class="text-xs font-semibold text-gray-800">${escapeHtml(indName)}</span>
                ${indChanged ? '<span class="text-[10px] px-1.5 py-0.5 rounded bg-amber-100 text-amber-800">参数已修改</span>' : ""}
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                ${keys.map(k => renderParamInputHtml(indName, k, params[k], baseIndParams[k])).join("")}
            </div>
        </div>`;
    }).join("");

    const draftParamDiff = computeParamDiff(baselineParams, session.draftParams);
    const hasParamChanges = Object.keys(draftParamDiff).length > 0;

    const sandboxHtml = `<div class="border-2 border-dashed border-amber-300 bg-amber-50/30 rounded-lg p-4 space-y-3">
        <div>
            <h4 class="text-sm font-semibold text-gray-900">🧪 只读参数试算沙盒</h4>
            <p class="text-xs text-gray-600 mt-0.5">仅使用本次已下载的冻结快照在本地重算，不会修改当前 Run，也不会重新拉取行情。</p>
        </div>
        <div>
            <div class="text-xs font-medium text-gray-700 mb-1.5">策略选择</div>
            <div class="flex flex-wrap gap-2">
                ${availableStrats.map(st => {
                    const checked = session.draftStrategies.includes(st.id);
                    return `<label class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded border text-xs cursor-pointer ${checked ? "bg-white border-blue-400 text-blue-800 font-medium" : "bg-gray-50 border-gray-200 text-gray-600"}">
                        <input type="checkbox" class="sim-strategy-checkbox rounded text-blue-600" value="${escapeHtml(st.id)}" ${checked ? "checked" : ""}>
                        <span>${escapeHtml(st.name)}</span>
                    </label>`;
                }).join("")}
            </div>
        </div>
        ${indicatorsEditorHtml ? `<div class="space-y-2">
            <div class="text-xs font-medium text-gray-700">指标参数调整</div>
            ${indicatorsEditorHtml}
        </div>` : ""}
        ${session.simError ? `<div class="text-xs text-red-700 bg-red-50 border border-red-200 rounded px-3 py-2">${escapeHtml(session.simError)}</div>` : ""}
        <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-amber-200">
            <div class="flex flex-wrap items-center gap-2">
                <button id="btn-run-simulate" type="button" class="text-xs px-3 py-1.5 rounded bg-amber-600 text-white font-medium hover:bg-amber-700 disabled:opacity-50" ${session.busy ? "disabled" : ""}>
                    ${session.busy ? "⏳ 正在重算..." : "▶ 运行只读试算"}
                </button>
                <button id="btn-reset-simulate" type="button" class="text-xs px-3 py-1.5 rounded border border-gray-300 bg-white text-gray-700 hover:bg-gray-100" ${session.busy ? "disabled" : ""}>
                    ↺ 恢复原 Run 参数
                </button>
            </div>
            <div class="flex flex-wrap items-center gap-2 border-l border-amber-200 pl-3">
                <button id="btn-replay-run" type="button" class="text-xs px-3 py-1.5 rounded bg-blue-600 text-white font-medium hover:bg-blue-700 disabled:opacity-50" ${session.replaying || session.busy ? "disabled" : ""}>
                    ${session.replaying ? "⏳ 正在派生..." : "📋 基于快照派生新 Run (Replay)"}
                </button>
                <button id="btn-save-sim-defaults" type="button" class="text-xs px-2.5 py-1.5 rounded border border-gray-300 bg-white text-gray-700 hover:bg-gray-100 disabled:opacity-40" ${!hasParamChanges || session.busy ? "disabled" : ""}>
                    💾 保存参数到全局默认
                </button>
            </div>
        </div>
    </div>`;

    panel.innerHTML = `<div class="space-y-3">
        ${headerStripHtml}
        ${modeBannerHtml}
        ${trialBarHtml}
        ${funnelHtml}
        ${simSignalsHtml}
        ${sandboxHtml}
    </div>`;

    bindDiagnosticsTabEvents(panel, run, session);
}

function bindDiagnosticsTabEvents(
    panel: HTMLElement,
    run: RunRecord,
    session: SimSessionState
): void {
    panel.querySelector("#sim-task-select")?.addEventListener("change", (e) => {
        const nextTask = (e.target as HTMLSelectElement).value;
        session.baseline = null;
        ensureRunDiagnosticsLoaded(run, nextTask);
    });
    panel.querySelector("#btn-view-baseline")?.addEventListener("click", () => {
        session.viewMode = "baseline";
        renderDiagnosticsTab(run);
    });
    panel.querySelector("#btn-trial-baseline")?.addEventListener("click", () => {
        session.viewMode = "baseline";
        renderDiagnosticsTab(run);
    });
    panel.querySelector("#btn-view-last-sim")?.addEventListener("click", () => {
        if (session.lastSimulation) {
            session.viewMode = "simulated";
            renderDiagnosticsTab(run);
        }
    });
    panel.querySelector("#btn-reset-sim-top")?.addEventListener("click", () => resetSimDraft(run));
    panel.querySelector("#btn-reset-simulate")?.addEventListener("click", () => resetSimDraft(run));

    panel.querySelectorAll<HTMLElement>(".sim-trial-chip").forEach(btn => {
        btn.addEventListener("click", () => {
            const idx = Number(btn.dataset.trialIdx);
            const trial = session.trials[idx];
            if (!trial) return;
            session.draftStrategies = [...trial.strategies];
            session.draftParams = deepClone(trial.params);
            session.lastSimulation = trial.result;
            session.viewMode = "simulated";
            session.simError = null;
            renderDiagnosticsTab(run);
        });
    });

    panel.querySelectorAll<HTMLInputElement>(".sim-strategy-checkbox").forEach(cb => {
        cb.addEventListener("change", () => {
            const checked = Array.from(panel.querySelectorAll<HTMLInputElement>(".sim-strategy-checkbox:checked"))
                .map(el => el.value);
            session.draftStrategies = checked;
            syncDraftParamsWithStrategies(session);
            renderDiagnosticsTab(run);
        });
    });

    panel.querySelectorAll<HTMLInputElement>(".sim-param-input").forEach(input => {
        const eventName = input.type === "checkbox" ? "change" : "input";
        input.addEventListener(eventName, () => {
            const indName = input.dataset.ind!;
            const key = input.dataset.param!;
            const template = session.baseline?.indicator_params?.[indName]?.[key]
                ?? session.draftParams?.[indName]?.[key];
            const rawVal: string | boolean = input.type === "checkbox" ? input.checked : input.value;
            const parsed = parseParamInputValue(rawVal, template);
            if (!parsed.ok) {
                session.simError = `${indName}.${key}: ${parsed.error}`;
                return;
            }
            session.simError = null;
            if (!session.draftParams[indName]) session.draftParams[indName] = {};
            session.draftParams[indName][key] = parsed.value;
            if (input.type === "checkbox") {
                renderDiagnosticsTab(run);
            } else {
                const diff = computeParamDiff(session.baseline?.indicator_params || {}, session.draftParams);
                const saveBtn = panel.querySelector<HTMLButtonElement>("#btn-save-sim-defaults");
                if (saveBtn) saveBtn.disabled = Object.keys(diff).length === 0 || session.busy;
                const isModified = Boolean(diff[indName]?.[key]);
                input.classList.toggle("border-amber-400", isModified);
                input.classList.toggle("bg-amber-50/40", isModified);
                input.classList.toggle("border-gray-300", !isModified);
            }
        });
        if (input.type !== "checkbox") {
            input.addEventListener("change", () => {
                if (!session.simError) renderDiagnosticsTab(run);
            });
            input.addEventListener("keydown", (e: KeyboardEvent) => {
                if (e.key === "Enter") {
                    e.preventDefault();
                    runSimulation(run);
                }
            });
        }
    });

    panel.querySelector("#btn-run-simulate")?.addEventListener("click", () => runSimulation(run));
    panel.querySelector("#btn-replay-run")?.addEventListener("click", () => replayFromSimulation(run));
    panel.querySelector("#btn-save-sim-defaults")?.addEventListener("click", () => saveDraftParamsToDefaults(run));
}

function resetSimDraft(run: RunRecord): void {
    const session = getOrCreateSimSession(run.id);
    if (!session.baseline) return;
    session.draftStrategies = [...(session.baseline.strategies || [])];
    session.draftParams = deepClone(session.baseline.indicator_params || {});
    session.viewMode = "baseline";
    session.simError = null;
    renderDiagnosticsTab(run);
}

async function runSimulation(run: RunRecord): Promise<void> {
    const session = getOrCreateSimSession(run.id);
    if (!session.baseline || session.busy) return;
    if (session.draftStrategies.length === 0) {
        session.simError = "请至少选择一个策略再运行试算";
        renderDiagnosticsTab(run);
        return;
    }
    session.busy = true;
    session.simError = null;
    renderDiagnosticsTab(run);
    try {
        const reqInds = new Set(getRequiredIndicatorsForStrategies(session.draftStrategies));
        const filteredParams: Record<string, Record<string, any>> = {};
        for (const [indName, p] of Object.entries(session.draftParams)) {
            if (reqInds.size === 0 || reqInds.has(indName)) {
                filteredParams[indName] = p;
            }
        }
        const res = await api<SimulateResponse>(`/api/runs/${encodeURIComponent(run.id)}/simulate`, {
            method: "POST",
            body: JSON.stringify({
                task: session.taskName,
                strategies: session.draftStrategies,
                indicator_params: filteredParams,
            }),
        });
        if (state.selectedRunId !== run.id) return;
        session.lastSimulation = res;
        session.viewMode = "simulated";
        const chips = summarizeChangedParams(res.simulated.changed_params);
        const label = chips.length > 0
            ? `试算 #${session.trials.length + 1} (${chips[0]})`
            : `试算 #${session.trials.length + 1}`;
        session.trials = [
            ...session.trials.slice(-7),
            {
                label,
                strategies: [...session.draftStrategies],
                params: deepClone(session.draftParams),
                result: res,
            },
        ];
    } catch (e: unknown) {
        session.simError = (e as Error).message || "试算失败";
    } finally {
        session.busy = false;
        if (state.selectedRunId === run.id) {
            renderDiagnosticsTab(run);
        }
    }
}

async function replayFromSimulation(run: RunRecord): Promise<void> {
    const session = getOrCreateSimSession(run.id);
    if (!session.baseline || session.replaying) return;
    if (session.draftStrategies.length === 0) {
        session.simError = "请至少选择一个策略再派生新 Run";
        renderDiagnosticsTab(run);
        return;
    }
    session.replaying = true;
    session.simError = null;
    renderDiagnosticsTab(run);
    try {
        const diff = computeParamDiff(session.baseline.indicator_params || {}, session.draftParams);
        const overrides: Record<string, Record<string, any>> = {};
        for (const [indName, changes] of Object.entries(diff)) {
            overrides[indName] = {};
            for (const [k, ch] of Object.entries(changes)) {
                overrides[indName][k] = ch.to;
            }
        }
        const res = await api<{ ok: boolean; run_id: string; replayed_from: string }>(
            `/api/runs/${encodeURIComponent(run.id)}/replay`,
            {
                method: "POST",
                body: JSON.stringify({
                    task: session.taskName,
                    strategies: session.draftStrategies,
                    indicator_params: overrides,
                }),
            }
        );
        if (!res.ok) throw new Error("Replay failed");
        toast("已基于快照创建新 Run");
        await loadRuns();
        await selectRun(res.run_id);
    } catch (e: unknown) {
        session.simError = (e as Error).message || "派生新 Run 失败";
        if (state.selectedRunId === run.id) {
            renderDiagnosticsTab(run);
        }
    } finally {
        session.replaying = false;
    }
}

async function saveDraftParamsToDefaults(run: RunRecord): Promise<void> {
    const session = getOrCreateSimSession(run.id);
    if (!session.baseline) return;
    const diff = computeParamDiff(session.baseline.indicator_params || {}, session.draftParams);
    const changedInds = Object.keys(diff);
    if (changedInds.length === 0) return;
    const summaryLines = summarizeChangedParams(diff).join("\n");
    if (!confirm(`确定将以下修改保存到全局默认配置 (config/indicators.yaml)？\n\n${summaryLines}\n\n注意：这会影响后续新建的 Run，不会修改当前历史 Run。`)) {
        return;
    }
    try {
        for (const indName of changedInds) {
            await api("/api/library/indicators/params", {
                method: "PUT",
                body: JSON.stringify({ name: indName, params: session.draftParams[indName] }),
            });
        }
        toast("已保存到全局指标默认配置");
        await loadLibraryIndicators();
    } catch (e: unknown) {
        alert(`保存失败: ${(e as Error).message}`);
    }
}

function renderFilesTab(run: RunRecord) {
    const panel = document.getElementById("runtab-files")!;
    if (!run.output_path) {
        panel.innerHTML = '<div class="text-gray-500 text-center py-8">No output files</div>';
        return;
    }
    api<{ files: { name: string; relative_path?: string; path: string; size: string; type: string }[] }>(`/api/runs/${run.id}/files`)
        .then(data => {
            if (!data.files.length) { panel.innerHTML = '<div class="text-gray-500 text-center py-8">No files</div>'; return; }
            let html = `<div class="mb-3 flex justify-between items-center">
                <span class="text-sm text-gray-500 font-mono">${run.output_path}</span>
                <button onclick="openFolder('${run.id}')" class="text-sm px-3 py-1 bg-gray-100 hover:bg-gray-200 rounded text-gray-700">📁 Open Folder</button>
            </div>`;
            html += `<table class="min-w-full divide-y divide-gray-200 text-sm">
                <thead class="bg-gray-50"><tr><th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase">File</th>
                <th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase">Size</th>
                <th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase">Actions</th></tr></thead><tbody>`;
            data.files.forEach(f => {
                html += `<tr><td class="px-4 py-2 font-mono text-xs">${escapeHtml(f.relative_path || f.name)}</td>
                    <td class="px-4 py-2 text-gray-500">${f.size}</td>
                    <td class="px-4 py-2"><button class="text-blue-500 hover:text-blue-700 text-xs"
                        onclick="copyToClipboard('${f.path}')">📋 Copy Path</button></td></tr>`;
            });
            html += "</tbody></table>";
            panel.innerHTML = html;
        }).catch(() => { panel.innerHTML = '<div class="text-red-500 text-center">Failed</div>'; });
}

// ---- New Run modal wizard ----

let selectedRunType = "";

function resetRunModal() {
    selectedRunType = "";
    document.getElementById("run-step-type")!.classList.remove("hidden");
    document.getElementById("run-step-config")!.classList.add("hidden");
    document.getElementById("run-step-preview")!.classList.add("hidden");
    document.getElementById("btn-back-run")!.classList.add("hidden");
    document.getElementById("btn-check-run")!.classList.add("hidden");
    document.getElementById("btn-execute-run")!.classList.add("hidden");
    ["stock_scan", "watchlist_run", "task_run"].forEach(t => {
        document.getElementById(`run-config-${t}`)!.classList.add("hidden");
    });
}

function selectRunType(type: string) {
    selectedRunType = type;
    document.getElementById("run-step-type")!.classList.add("hidden");
    document.getElementById("run-step-config")!.classList.remove("hidden");
    document.getElementById("run-step-preview")!.classList.remove("hidden");
    document.getElementById("btn-back-run")!.classList.remove("hidden");
    document.getElementById("btn-check-run")!.classList.remove("hidden");
    document.getElementById("btn-execute-run")!.classList.remove("hidden");
    // Hide all config sections first, then show the selected one
    ["stock_scan", "watchlist_run", "task_run"].forEach(t => {
        document.getElementById(`run-config-${t}`)!.classList.add("hidden");
    });
    document.getElementById(`run-config-${type}`)!.classList.remove("hidden");
    if (type === "stock_scan") {
        const today = new Date().toISOString().split("T")[0];
        (document.getElementById("run-start-date") as HTMLInputElement).value = today;
        (document.getElementById("run-end-date") as HTMLInputElement).value = today;
    }
    populateRunFormFields(type);
    updateCliPreview();
}

function populateRunFormFields(type: string) {
    const today = new Date().toISOString().split("T")[0];
    if (type === "stock_scan") {
        const startDate = (document.getElementById("run-start-date") as HTMLInputElement);
        const endDate = (document.getElementById("run-end-date") as HTMLInputElement);
        if (startDate && !startDate.value) startDate.value = today;
        if (endDate && !endDate.value) endDate.value = today;
    } else if (type === "watchlist_run") {
        const sel = document.getElementById("run-watchlist-select") as HTMLSelectElement;
        const customLists = state.watchlists.filter(w => !isIndexWatchlistItem(w));
        const indexLists = state.watchlists.filter(w => isIndexWatchlistItem(w));
        const renderOption = (w: WatchlistSummary) =>
            `<option value="${escapeHtml(w.path)}">${escapeHtml(w.name)} (${w.itemCount} stocks)</option>`;
        if (customLists.length > 0 && indexLists.length > 0) {
            sel.innerHTML =
                `<optgroup label="自定义自选">${customLists.map(renderOption).join("")}</optgroup>` +
                `<optgroup label="指数成分股">${indexLists.map(renderOption).join("")}</optgroup>`;
        } else {
            sel.innerHTML = state.watchlists.map(renderOption).join("");
        }
        const stratDiv = document.getElementById("run-strategy-checkboxes")!;
        stratDiv.innerHTML = (state.strategies as any[])
            .map((s: any) => {
                const icon = s.type === "buy" ? "🔵" : "🔴";
                const label = s.name.replace(/(Buy|Sell)$/, "");
                return `<label class="flex items-center gap-2"><input type="checkbox" value="${escapeHtml(s.id)}" class="rounded"> ${icon} ${escapeHtml(label)}</label>`;
            }).join("");
    } else if (type === "task_run") {
        const sel = document.getElementById("run-task-config-select") as HTMLSelectElement;
        sel.innerHTML = (state as any).taskFiles.map((tf: any) =>
            `<option value="config/${tf.filename}">${tf.filename} (${tf.taskCount} tasks)</option>`
        ).join("");
    }
}

function updateCliPreview() {
    const preview = document.getElementById("run-cli-preview")!;
    if (!preview) return;
    if (selectedRunType === "stock_scan") {
        const code = (document.getElementById("run-stock-code") as HTMLInputElement).value || "CODE";
        const start = (document.getElementById("run-start-date") as HTMLInputElement).value;
        const end = (document.getElementById("run-end-date") as HTMLInputElement).value;
        const inds = Array.from(document.querySelectorAll(".run-indicator:checked"))
            .map((el: Element) => (el as HTMLInputElement).value).join(",");
        const output = (document.getElementById("run-output-path") as HTMLInputElement).value;
        let cmd = `python -m quantflow.cli scan --code ${code} --indicator ${inds || "kdj,dual_line"}`;
        if (start) cmd += ` --start ${start}`;
        if (end) cmd += ` --end ${end}`;
        if (output) cmd += ` --output ${output}`;
        preview.textContent = cmd;
    } else if (selectedRunType === "watchlist_run") {
        const wl = (document.getElementById("run-watchlist-select") as HTMLSelectElement)?.value || "WATCHLIST";
        const strategies = Array.from(document.querySelectorAll("#run-strategy-checkboxes input:checked"))
            .map((el: Element) => (el as HTMLInputElement).value).join(",");
        const output = (document.getElementById("run-output-path") as HTMLInputElement).value;
        let cmd = `python -m quantflow.cli monitor --watchlist ${wl}`;
        if (strategies) cmd += ` --strategies ${strategies}`;
        if (output) cmd += ` --output ${output}`;
        preview.textContent = cmd;
    } else if (selectedRunType === "task_run") {
        const tc = (document.getElementById("run-task-config-select") as HTMLSelectElement)?.value || "CONFIG";
        const daily = (document.getElementById("run-daily-mode") as HTMLInputElement).checked;
        const output = (document.getElementById("run-output-path") as HTMLInputElement).value;
        let cmd = `python -m quantflow.cli tasks --config ${tc}`;
        if (daily) cmd += ` --daily`;
        if (output) cmd += ` --output ${output}`;
        preview.textContent = cmd;
    }
}

async function executeRun() {
    const body: Record<string, any> = { run_type: selectedRunType };
    if (selectedRunType === "stock_scan") {
        body.code = (document.getElementById("run-stock-code") as HTMLInputElement).value;
        const start = (document.getElementById("run-start-date") as HTMLInputElement).value;
        const end = (document.getElementById("run-end-date") as HTMLInputElement).value;
        if (start) body.start_date = start;
        if (end) body.end_date = end;
        body.indicators = Array.from(document.querySelectorAll(".run-indicator:checked"))
            .map((el: Element) => (el as HTMLInputElement).value);
    } else if (selectedRunType === "watchlist_run") {
        body.watchlist = (document.getElementById("run-watchlist-select") as HTMLSelectElement).value;
        body.strategies = Array.from(document.querySelectorAll("#run-strategy-checkboxes input:checked"))
            .map((el: Element) => (el as HTMLInputElement).value);
    } else if (selectedRunType === "task_run") {
        body.task_config = (document.getElementById("run-task-config-select") as HTMLSelectElement).value;
        body.daily = (document.getElementById("run-daily-mode") as HTMLInputElement).checked;
    }
    const output = (document.getElementById("run-output-path") as HTMLInputElement).value;
    if (output) body.output_path = output;

    const errDiv = document.getElementById("run-validation-errors")!;
    try {
        const result = await api<{ ok: boolean; run_id?: string; errors?: string[] }>("/api/runs/", {
            method: "POST", body: JSON.stringify(body),
        });
        errDiv.classList.add("hidden");
        if (!result.ok) {
            errDiv.classList.remove("hidden");
            errDiv.innerHTML = result.errors!.map((e: string) => `• ${escapeHtml(e)}`).join("<br>");
            return;
        }
        closeModal("modal-new-run");
        toast("Run started");
        await loadRuns();
        startRunsPolling();
        if (result.run_id) selectRun(result.run_id);
    } catch (e: any) {
        toast(`Error: ${e.message}`);
    }
}

async function preflightCheck() {
    const body: Record<string, any> = { run_type: selectedRunType, validate_only: true };
    if (selectedRunType === "stock_scan") {
        body.code = (document.getElementById("run-stock-code") as HTMLInputElement).value;
    } else if (selectedRunType === "watchlist_run") {
        body.watchlist = (document.getElementById("run-watchlist-select") as HTMLSelectElement).value;
    } else if (selectedRunType === "task_run") {
        body.task_config = (document.getElementById("run-task-config-select") as HTMLSelectElement).value;
    }
    const output = (document.getElementById("run-output-path") as HTMLInputElement).value;
    if (output) body.output_path = output;
    const errDiv = document.getElementById("run-validation-errors")!;
    try {
        const result = await api<{ ok: boolean; errors?: string[] }>("/api/runs/", {
            method: "POST", body: JSON.stringify(body),
        });
        if (!result.ok) {
            errDiv.classList.remove("hidden");
            errDiv.innerHTML = result.errors!.map((e: string) => `• ${escapeHtml(e)}`).join("<br>");
        } else {
            errDiv.classList.add("hidden");
            toast("Checks passed");
        }
    } catch (e: any) {
        toast("Validation request sent");
    }
}

function formatRelativeTime(isoStr: string): string {
    const date = new Date(isoStr);
    const diffMs = Date.now() - date.getTime();
    const diffMin = Math.floor(diffMs / 60000);
    if (diffMin < 1) return "just now";
    if (diffMin < 60) return `${diffMin}m ago`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return `${diffHr}h ago`;
    return date.toLocaleDateString();
}

let sseSource: EventSource | null = null;
let sseTargetRunId: string | null = null;

function applyRunProgress(runId: string, progress: RunProgress) {
    const run = state.selectedRun;
    if (state.selectedRunId !== runId || run?.id !== runId || run.status !== "running") return;
    if ((progress.sequence ?? 0) < (run.progress?.sequence ?? 0)) return;
    run.progress = progress;
    const bar = document.getElementById("run-progress-bar");
    const text = document.getElementById("run-progress-text");
    const phase = progress.phase === "download" ? "Downloading "
        : progress.phase === "analysis" ? "Analyzing " : "";
    if (bar) {
        bar.style.width = `${progress.percentage}%`;
        bar.setAttribute("aria-valuenow", String(progress.percentage));
    }
    if (text) text.textContent = `${phase}${progress.percentage}% (${progress.current}/${progress.total})`;
}

function connectSSE(runId: string) {
    if (sseTargetRunId === runId && sseSource) return;
    if (sseSource) sseSource.close();
    sseTargetRunId = runId;
    try {
        const stream = new EventSource(`/api/runs/${runId}/logs:sse`);
        sseSource = stream;
        // NOTE: "log" summary events are intentionally NOT rendered here.
        // The black box is populated from the real on-disk log file via
        // loadRealLog(); mixing SSE summaries would duplicate/mismatch it.
        stream.addEventListener("progress", (ev: Event) => {
            if (sseSource !== stream) return;
            applyRunProgress(runId, JSON.parse((ev as MessageEvent).data));
        });
        stream.addEventListener("status", async (ev: Event) => {
            if (sseSource !== stream || state.selectedRunId !== runId) return;
            const data = JSON.parse((ev as MessageEvent).data);
            if (!isActiveRunStatus(data.status)) {
                if (sseSource) sseSource.close();
                sseSource = null;
                sseTargetRunId = null;
                stopLogPolling();
                // Final refresh of the file log before freezing the view.
                await loadRealLog(runId, false);
                if (state.selectedRunId) await selectRun(state.selectedRunId);
                await loadRuns();
            }
        });
    } catch (_e) {
        /* SSE unavailable — queued or deleted */
    }
}

function appendLog(container: HTMLElement, message: string, level: string) {
    const time = new Date().toLocaleTimeString();
    const color = level === "error" ? "text-red-400" : level === "warning" ? "text-yellow-400" : "text-green-400";
    const entry = document.createElement("div");
    entry.className = `${color} break-all`;
    entry.textContent = `${time}  ${message}`;
    container.appendChild(entry);
    container.scrollTop = container.scrollHeight;
}

function copyToClipboard(text: string) {
    navigator.clipboard.writeText(text).then(() => toast("Path copied"));
}

async function openFolder(runId: string) {
    try {
        const res = await api<{ ok: boolean; path?: string; message?: string }>(`/api/runs/${runId}/open-folder`, { method: "POST" });
        if (res.ok) {
            toast("Folder opened");
        } else {
            toast(res.message || "Failed to open folder");
        }
    } catch (e: any) {
        toast(`Error: ${e.message}`);
    }
}

function runAgain(runId: string) {
    const orig = state.runsList.find(r => r.id === runId);
    if (!orig) return;
    openModal("modal-new-run");
    resetRunModal();
    selectRunType(orig.run_type);
    const config = orig.config;
    if (orig.run_type === "stock_scan") {
        (document.getElementById("run-stock-code") as HTMLInputElement).value = config.code || "";
        if (config.start_date) {
            (document.getElementById("run-start-date") as HTMLInputElement).value = config.start_date;
        }
        if (config.end_date) {
            (document.getElementById("run-end-date") as HTMLInputElement).value = config.end_date;
        }
        if (Array.isArray(config.indicators)) {
            document.querySelectorAll<HTMLInputElement>(".run-indicator").forEach(input => {
                input.checked = config.indicators.includes(input.value);
            });
        }
    } else if (orig.run_type === "watchlist_run") {
        (document.getElementById("run-watchlist-select") as HTMLSelectElement).value = config.watchlist || "";
        if (Array.isArray(config.strategies) && config.strategies.length) {
            document.querySelectorAll<HTMLInputElement>("#run-strategy-checkboxes input").forEach(input => {
                input.checked = config.strategies.includes(input.value);
            });
        }
    } else if (orig.run_type === "task_run") {
        (document.getElementById("run-task-config-select") as HTMLSelectElement).value = config.task_config || "";
        (document.getElementById("run-daily-mode") as HTMLInputElement).checked = !!config.daily;
    }
    (document.getElementById("run-output-path") as HTMLInputElement).value = config.output_path || "";
    updateCliPreview();
    toast("Pre-filled from previous run");
}

async function resumeRun(runId: string) {
    try {
        const res = await api<{ ok: boolean; run_id: string; resumed_from: string; message?: string }>(
            `/api/runs/${runId}/resume`, { method: "POST" });
        if (!res.ok) throw new Error(res.message || "Resume failed");
        toast("Resumed — continuing from checkpoint");
        await loadRuns();
        await selectRun(res.run_id);
    } catch (e: any) {
        toast(`Resume failed: ${e.message}`);
    }
}

async function deleteRun(runId: string) {
    const run = state.runsList.find(r => r.id === runId);
    if (!run) return;
    if (run.status === "running" || run.status === "cancelling") {
        toast("Cancel the run and wait for it to stop before deleting.");
        return;
    }
    const statusMsg = run.status === "running" ? "This will stop the running task." :
        run.status === "queued" ? "This will remove it from the queue." : "";
    if (!confirm(`Delete run "${run.name}"?\n${statusMsg}\nAssociated report file will also be deleted.\n\nThis action cannot be undone.`))
        return;
    try {
        await api(`/api/runs/${runId}`, { method: "DELETE" });
        state.runsList = state.runsList.filter(r => r.id !== runId);
        if (state.selectedRunId === runId) {
            state.selectedRunId = null;
            state.selectedRun = null;
            document.getElementById("runs-empty-state")!.classList.remove("hidden");
            document.getElementById("runs-detail")!.classList.add("hidden");
        }
        renderRunsList();
        toast("Run deleted");
    } catch (e: any) {
        toast(`Delete failed: ${e.message}`);
    }
}

// ---- End of Runs functions ----

async function loadTasks(filename?: string) {
    const url = filename ? `/api/tasks?filename=${encodeURIComponent(filename)}` : "/api/tasks";
    state.tasks = await api<TaskData[]>(url);
    renderTaskTable();
    loadTaskFiles();
}

async function loadTaskFiles() {
    state.taskFiles = await api<TaskFileInfo[]>("/api/task-files");
    renderTaskFileSidebar();
}

function renderTaskFileSidebar() {
    const list = document.getElementById("task-file-list")!;
    list.innerHTML = "";
    for (const tf of state.taskFiles) {
        const li = document.createElement("li");
        const isSelected = state.selectedTaskFile === tf.filename;
        li.innerHTML = `
            <div class="flex items-center justify-between">
              <button data-filename="${escapeHtml(tf.filename)}" class="task-file-item flex-1 text-left px-3 py-2 rounded text-sm transition-colors
                  ${isSelected ? "bg-blue-100 text-blue-700 font-medium" : "hover:bg-gray-100 text-gray-700"}">
                <div class="truncate">${escapeHtml(tf.filename)}</div>
                <div class="text-xs text-gray-400">${tf.taskCount} tasks</div>
              </button>
              <button class="tf-delete-btn text-red-500 hover:text-red-700 px-2 opacity-50 hover:opacity-100" data-filename="${escapeHtml(tf.filename)}">×</button>
            </div>`;
        list.appendChild(li);
    }
}

function selectTaskFile(filename: string) {
    state.selectedTaskFile = filename;
    renderTaskFileSidebar();
    const emptyMsg = document.getElementById("task-file-empty")!;
    const listArea = document.getElementById("task-list-area")!;
    const header = document.getElementById("task-file-header")!;
    if (!filename) {
        emptyMsg.classList.remove("hidden");
        emptyMsg.textContent = "Select a task file";
        listArea.classList.add("hidden");
        return;
    }
    emptyMsg.classList.add("hidden");
    listArea.classList.remove("hidden");
    header.textContent = filename;
    loadTasks(filename);
}

async function loadConfig(): Promise<void> {
    const config = await api<Record<string, unknown>>("/api/config");
    state.rawConfig = (config.raw ?? {}) as Record<string, unknown>;
    populateSettingsForm(state.rawConfig);
}

function switchTab(tab: string) {
    for (const t of ["watchlists", "tasks", "settings", "library", "runs"]) {
        const tabBtn = document.getElementById(`tab-${t}`)!;
        const panel = document.getElementById(`panel-${t}`)!;
        if (t === tab) {
            tabBtn.className = "tab-active px-6 py-3 border-b-2 font-medium text-sm";
            panel.classList.remove("hidden");
        } else {
            tabBtn.className = "tab-inactive px-6 py-3 border-b-2 font-medium text-sm";
            panel.classList.add("hidden");
        }
    }
    if (tab === "runs") {
        startRunsPolling();
    } else {
        stopRunsPolling();
    }
}

// Library sub-tab switching (strategies / indicators)
function switchLibrarySubTab(subtab: string) {
    for (const s of ["strategies", "indicators"]) {
        const btn = document.getElementById(`subtab-${s}`)!;
        const panel = document.getElementById(`library-${s}-panel`)!;
        if (s === subtab) {
            btn.className = "subtab-active px-4 py-2 border-b-2 text-sm font-medium";
            btn.style.borderColor = "#3b82f6";
            btn.style.color = "#2563eb";
            panel.classList.remove("hidden");
        } else {
            btn.className = "subtab-inactive px-4 py-2 border-b-2 text-sm font-medium border-transparent text-gray-500 hover:text-gray-700";
            btn.style.borderColor = "transparent";
            btn.style.color = "";
            panel.classList.add("hidden");
        }
    }
}

// Render library data lists
function renderStrategyNotesBadge(strat: LibraryStrategyInfo): string {
    const openCount = strat.open_todo_count ?? 0;
    const doneCount = strat.done_todo_count ?? 0;
    const hasNotes = Boolean(strat.has_notes);
    if (openCount > 0) {
        return `<span class="text-xs px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-800 font-medium">${openCount} 待优化</span>`;
    }
    if (hasNotes && doneCount > 0) {
        return `<span class="text-xs px-1.5 py-0.5 rounded-full bg-emerald-100 text-emerald-700 font-medium">✓ 已完成 ${doneCount} 项</span>`;
    }
    if (hasNotes) {
        return `<span class="text-xs px-1.5 py-0.5 rounded-full bg-blue-100 text-blue-700 font-medium">已记录</span>`;
    }
    return "";
}

function renderLibraryStrategies() {
    const list = document.getElementById("library-strategies-list")!;
    const loading = document.getElementById("library-strategies-loading")!;
    loading.classList.add("hidden");
    list.innerHTML = "";
    if (state.libraryStrategies.length === 0) {
        list.innerHTML = '<p class="text-gray-500 text-center py-8">No strategies available</p>';
        return;
    }
    for (const strat of state.libraryStrategies) {
        const icon = strat.type === "buy" ? "\uD83D\uDD35" : "\uD83D\uDD34";
        const hasNotes = Boolean(strat.has_notes);
        const notesBtnClass = hasNotes
            ? "border-blue-200 bg-blue-50/70 text-blue-700 hover:bg-blue-100"
            : "border-gray-200 bg-white text-gray-600 hover:bg-gray-50 hover:text-gray-900";
        const notesLabel = hasNotes ? "📝 研发笔记" : "+ 添加笔记";
        const badgeHtml = renderStrategyNotesBadge(strat);
        const div = document.createElement("div");
        div.className = "border rounded-lg p-4 hover:shadow-md transition-shadow";
        div.innerHTML = `
            <div class="flex items-start justify-between gap-4">
                <div class="flex items-start gap-3 flex-1 min-w-0">
                    <span class="text-lg">${icon}</span>
                    <div class="flex-1 min-w-0">
                        <div class="flex flex-wrap items-center gap-2">
                            <h4 class="font-semibold text-gray-900">${escapeHtml(strat.name)}</h4>
                            <span class="text-xs px-2 py-0.5 rounded-full font-medium ${strat.type === "buy" ? "bg-green-100 text-green-700" : "bg-red-100 text-red-700"}">${escapeHtml(strat.type)}</span>
                            <code class="text-xs text-gray-400 bg-gray-50 px-1.5 py-0.5 rounded">${escapeHtml(strat.id)}</code>
                        </div>
                        ${strat.description ? `<p class="mt-1.5 text-sm text-gray-600 whitespace-pre-line">${escapeHtml(strat.description)}</p>` : ""}
                        <div class="mt-2 flex flex-wrap gap-3 text-xs">
                            <span class="text-gray-500">Lookback: <span class="font-medium text-gray-700">${strat.min_lookback_days} days</span></span>
                            ${strat.required_indicators.length > 0 ? `<span class="text-gray-500">Indicators: <span class="font-medium text-gray-700">${escapeHtml(strat.required_indicators.join(", "))}</span></span>` : ""}
                        </div>
                    </div>
                </div>
                <div class="flex-shrink-0 flex flex-col items-end gap-1.5">
                    <button type="button" class="strategy-notes-btn inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium transition-colors whitespace-nowrap ${notesBtnClass}" data-strategy-id="${escapeHtml(strat.id)}">
                        <span>${notesLabel}</span>
                        ${badgeHtml}
                    </button>
                </div>
            </div>`;
        list.appendChild(div);
    }
    list.querySelectorAll<HTMLElement>(".strategy-notes-btn").forEach(btn => {
        btn.addEventListener("click", () => {
            const sid = btn.dataset.strategyId;
            if (sid) openStrategyNotes(sid);
        });
    });
}

function updateStrategyNotesStatsUI(content: string) {
    const statsEl = document.getElementById("strategy-notes-stats");
    if (!statsEl) return;
    const { open, done } = countMarkdownTasks(content);
    if (open > 0) {
        statsEl.textContent = `${open} 待优化 · ${done} 已完成`;
        statsEl.className = "text-xs px-2 py-0.5 rounded-full font-medium bg-amber-100 text-amber-800";
    } else if (done > 0) {
        statsEl.textContent = `✓ ${done} 项已全部完成`;
        statsEl.className = "text-xs px-2 py-0.5 rounded-full font-medium bg-emerald-100 text-emerald-700";
    } else if (content.trim()) {
        statsEl.textContent = "已记录";
        statsEl.className = "text-xs px-2 py-0.5 rounded-full font-medium bg-blue-100 text-blue-700";
    } else {
        statsEl.textContent = "暂无笔记";
        statsEl.className = "text-xs px-2 py-0.5 rounded-full font-medium bg-gray-100 text-gray-600";
    }
}

function updateStrategyNotesDirtyUI() {
    const dirtyEl = document.getElementById("strategy-notes-dirty");
    const saveBtn = document.getElementById("btn-save-strategy-notes") as HTMLButtonElement | null;
    if (dirtyEl) {
        if (state.notesSaving) {
            dirtyEl.textContent = "正在保存...";
            dirtyEl.className = "text-blue-600 font-medium";
        } else if (state.notesDirty) {
            dirtyEl.textContent = "● 有未保存的修改";
            dirtyEl.className = "text-amber-600 font-medium";
        } else {
            dirtyEl.textContent = "已与文件同步";
            dirtyEl.className = "text-gray-500";
        }
    }
    if (saveBtn) {
        saveBtn.disabled = state.notesSaving || !state.notesDirty;
    }
}

function renderStrategyNotesWorkspace() {
    const emptyEl = document.getElementById("strategy-notes-empty");
    const workspaceEl = document.getElementById("strategy-notes-workspace");
    const previewPane = document.getElementById("strategy-notes-preview-pane");
    const editorPane = document.getElementById("strategy-notes-editor-pane");
    const toolbarEl = document.getElementById("strategy-notes-toolbar");
    const previewEl = document.getElementById("strategy-notes-preview");
    const textarea = document.getElementById("strategy-notes-textarea") as HTMLTextAreaElement | null;

    if (!workspaceEl || !previewPane || !editorPane || !previewEl || !textarea) return;

    document.querySelectorAll<HTMLElement>("[data-notes-mode]").forEach(btn => {
        const active = btn.dataset.notesMode === state.notesMode;
        btn.className = active
            ? "px-3 py-1 text-xs font-medium rounded-md bg-blue-500 text-white"
            : "px-3 py-1 text-xs font-medium rounded-md text-gray-600 hover:text-gray-900";
    });

    const isEmptyPreview = state.notesMode === "preview" && state.notesDraftContent.trim() === "";
    if (emptyEl) emptyEl.classList.toggle("hidden", !isEmptyPreview);
    workspaceEl.classList.toggle("hidden", isEmptyPreview);

    if (toolbarEl) {
        toolbarEl.classList.toggle("hidden", state.notesMode === "preview");
    }

    if (state.notesMode === "preview") {
        workspaceEl.className = "flex-1 min-h-0 grid grid-cols-1 overflow-hidden";
        previewPane.classList.remove("hidden");
        editorPane.classList.add("hidden");
    } else if (state.notesMode === "split") {
        workspaceEl.className = "flex-1 min-h-0 grid grid-cols-1 md:grid-cols-2 divide-y md:divide-y-0 md:divide-x divide-gray-200 overflow-hidden";
        previewPane.classList.remove("hidden");
        editorPane.classList.remove("hidden");
    } else {
        workspaceEl.className = "flex-1 min-h-0 grid grid-cols-1 overflow-hidden";
        previewPane.classList.add("hidden");
        editorPane.classList.remove("hidden");
    }

    if (textarea.value !== state.notesDraftContent) {
        textarea.value = state.notesDraftContent;
    }

    previewEl.innerHTML = state.notesDraftContent.trim()
        ? mdToHtml(state.notesDraftContent)
        : '<p class="text-sm text-gray-400 italic">暂无内容，请在右侧输入 Markdown 笔记...</p>';

    updateStrategyNotesStatsUI(state.notesDraftContent);
    updateStrategyNotesDirtyUI();
}

function setStrategyNotesMode(mode: "preview" | "split" | "edit") {
    state.notesMode = mode;
    renderStrategyNotesWorkspace();
    if (mode === "edit" || mode === "split") {
        (document.getElementById("strategy-notes-textarea") as HTMLTextAreaElement | null)?.focus();
    }
}

function updateLibraryStrategyNoteSummary(payload: StrategyNotePayload) {
    const item = state.libraryStrategies.find(s => s.id === payload.strategy_id);
    if (!item) return;
    item.has_notes = payload.has_notes;
    item.open_todo_count = payload.open_todo_count;
    item.done_todo_count = payload.done_todo_count;
    item.notes_updated_at = payload.updated_at;
    renderLibraryStrategies();
}

function formatNotesUpdatedAt(updatedAt: string | null): string {
    if (!updatedAt) return "尚未创建文件";
    const parsed = new Date(updatedAt);
    if (Number.isNaN(parsed.getTime())) return `更新于 ${updatedAt}`;
    return `更新于 ${parsed.toLocaleString("zh-CN", { hour12: false })}`;
}

async function openStrategyNotes(strategyId: string) {
    const strat = state.libraryStrategies.find(s => s.id === strategyId);
    try {
        const data = await api<StrategyNotePayload>(`/api/library/strategies/${encodeURIComponent(strategyId)}/notes`);
        state.activeNotesStrategyId = strategyId;
        state.notesSavedContent = data.content || "";
        state.notesDraftContent = data.content || "";
        state.notesDirty = false;
        state.notesSaving = false;
        state.notesMode = "preview";

        const titleEl = document.getElementById("strategy-notes-title");
        const typeEl = document.getElementById("strategy-notes-type");
        const idEl = document.getElementById("strategy-notes-id");
        const pathEl = document.getElementById("strategy-notes-path");
        const updatedEl = document.getElementById("strategy-notes-updated");
        if (titleEl) titleEl.textContent = data.strategy_name || strat?.name || strategyId;
        if (typeEl) {
            const stratType = strat?.type || (data.strategy_name.includes("Buy") ? "buy" : "sell");
            typeEl.textContent = stratType;
            typeEl.className = `text-xs px-2 py-0.5 rounded-full font-medium ${stratType === "buy" ? "bg-green-100 text-green-700" : "bg-red-100 text-red-700"}`;
        }
        if (idEl) idEl.textContent = strategyId;
        if (pathEl) pathEl.textContent = data.path;
        if (updatedEl) updatedEl.textContent = formatNotesUpdatedAt(data.updated_at);

        renderStrategyNotesWorkspace();
        openModal("modal-strategy-notes");
    } catch (e: unknown) {
        toast(`加载研发笔记失败: ${(e as Error).message}`);
    }
}

async function persistStrategyNotes(showToast = true): Promise<boolean> {
    if (!state.activeNotesStrategyId || state.notesSaving) return false;
    state.notesSaving = true;
    updateStrategyNotesDirtyUI();
    try {
        const res = await api<StrategyNotePayload & { success: boolean }>(
            `/api/library/strategies/${encodeURIComponent(state.activeNotesStrategyId)}/notes`,
            {
                method: "PUT",
                body: JSON.stringify({ content: state.notesDraftContent }),
            }
        );
        state.notesSavedContent = res.content || "";
        state.notesDraftContent = res.content || "";
        state.notesDirty = false;
        const updatedEl = document.getElementById("strategy-notes-updated");
        if (updatedEl) updatedEl.textContent = formatNotesUpdatedAt(res.updated_at);
        updateLibraryStrategyNoteSummary(res);
        renderStrategyNotesWorkspace();
        if (showToast) toast("研发笔记已保存");
        return true;
    } catch (e: unknown) {
        toast(`保存失败: ${(e as Error).message}`);
        return false;
    } finally {
        state.notesSaving = false;
        updateStrategyNotesDirtyUI();
    }
}

function requestCloseStrategyNotes() {
    const modal = document.getElementById("modal-strategy-notes");
    if (!modal || modal.classList.contains("hidden")) return;
    if (state.notesDirty && !confirm("研发笔记有未保存的修改，确认放弃吗？")) {
        return;
    }
    state.activeNotesStrategyId = null;
    state.notesDirty = false;
    closeModal("modal-strategy-notes");
}

function insertTodoIntoNotes() {
    const textarea = document.getElementById("strategy-notes-textarea") as HTMLTextAreaElement | null;
    if (!textarea) return;
    const base = state.notesDraftContent.replace(/\s+$/, "");
    const todoLine = "- [ ] ";
    if (!base) {
        const title = document.getElementById("strategy-notes-title")?.textContent || "Strategy";
        state.notesDraftContent = `# ${title} 研发笔记\n\n## 待优化目标\n${todoLine}`;
    } else if (/^##\s+待优化目标/m.test(base)) {
        state.notesDraftContent = base.replace(/^(##\s+待优化目标[^\n]*)/m, `$1\n${todoLine}`);
    } else {
        state.notesDraftContent = `${base}\n\n## 待优化目标\n${todoLine}`;
    }
    state.notesDirty = state.notesDraftContent !== state.notesSavedContent;
    if (state.notesMode === "preview") state.notesMode = "split";
    renderStrategyNotesWorkspace();
    textarea.focus();
    const pos = state.notesDraftContent.indexOf(todoLine) + todoLine.length;
    textarea.setSelectionRange(pos, pos);
}

function applyNotesTemplate(mode: "split" | "edit" = "split") {
    const title = document.getElementById("strategy-notes-title")?.textContent || state.activeNotesStrategyId || "Strategy";
    const template = buildStrategyNotesTemplate(title);
    if (!state.notesDraftContent.trim()) {
        state.notesDraftContent = template;
    } else {
        state.notesDraftContent = `${state.notesDraftContent.replace(/\s+$/, "")}\n\n${template}`;
    }
    state.notesDirty = state.notesDraftContent !== state.notesSavedContent;
    state.notesMode = mode;
    renderStrategyNotesWorkspace();
}

function renderLibraryIndicators() {
    const tbody = document.getElementById("library-indicators-table")!;
    const loading = document.getElementById("library-indicators-loading")!;
    if (loading) loading.classList.add("hidden");
    tbody.innerHTML = "";
    if (state.libraryIndicators.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" class="px-4 py-4 text-center text-gray-500">No indicators available</td></tr>';
        return;
    }
    for (const ind of state.libraryIndicators) {
        const paramsStr = Object.entries(ind.params).map(([k, v]) => `${k}=${v}`).join(", ");
        const catLabel = ind.category === "standard" ? '\uD83D\uDC99' : '\uD83D\uDD27';
        const tr = document.createElement("tr");
        tr.className = "hover:bg-gray-50";
        tr.innerHTML = `
            <td class="px-4 py-2 text-sm font-medium text-gray-900">${ind.name}</td>
            <td class="px-4 py-2 text-sm text-gray-600">${catLabel} ${ind.category}</td>
            <td class="px-4 py-2 text-sm text-gray-600 font-mono text-xs" title="${paramsStr}">${paramsStr}</td>
            <td class="px-4 py-2 text-sm text-gray-600 text-xs">${ind.required_fields.join(", ") || "-"}</td>
            <td class="px-4 py-2 text-sm text-gray-600 text-xs">${ind.output_fields.join(", ") || "-"}</td>
            <td class="px-4 py-2 text-sm text-gray-600">${ind.lookback_bars || "-"}</td>
            <td class="px-4 py-2 text-sm">
                <button class="text-blue-600 hover:text-blue-800 text-xs indicator-config-btn" data-indicator="${ind.name}">Edit Params</button>
            </td>`;
        tbody.appendChild(tr);
    }
    // Wire up edit buttons
    tbody.querySelectorAll(".indicator-config-btn").forEach(btn => {
        btn.addEventListener("click", () => {
            const name = (btn as HTMLElement).dataset.indicator!;
            openIndicatorParamsModal(name);
        });
    });
}

function openIndicatorParamsModal(indicatorName: string) {
    if (!state.libraryIndicators) return;
    const ind = state.libraryIndicators.find(i => i.name === indicatorName);
    if (!ind) return;
    state.currentIndicatorConfig = indicatorName;
    document.getElementById("indicator-params-title")!.textContent = `Configure ${ind.name}`;
    document.getElementById("indicator-params-desc")!.textContent = `Category: ${ind.category} | Inputs: ${ind.required_fields.join(", ")} | Outputs: ${ind.output_fields.join(", ")}`;
    const form = document.getElementById("indicator-params-form")!;
    form.innerHTML = "";
    for (const [key, value] of Object.entries(ind.params)) {
        const row = document.createElement("div");
        row.className = "grid grid-cols-3 gap-2 items-center text-sm";
        row.innerHTML = `
            <label class="text-gray-700 font-medium">${key}</label>
            <input type="number" step="any" value="${value}" data-param-key="${key}" class="indicator-param-input col-span-2 border rounded px-2 py-1" />
        `;
        form.appendChild(row);
    }
    openModal("modal-indicator-params");
}

async function saveIndicatorParams() {
    if (!state.currentIndicatorConfig) return;
    const form = document.getElementById("indicator-params-form")!;
    const inputs = form.querySelectorAll(".indicator-param-input");
    const params: Record<string, any> = {};
    for (const input of inputs) {
        const key = (input as HTMLInputElement).dataset.paramKey!;
        const val = (input as HTMLInputElement).value;
        const numVal = Number(val);
        params[key] = isNaN(numVal) ? val : numVal;
    }
    try {
        await api("/api/library/indicators/params", {
            method: "PUT",
            body: JSON.stringify({ name: state.currentIndicatorConfig, params }),
        });
        toast("Indicator parameters saved");
        closeModal("modal-indicator-params");
        // Refresh library indicators to reflect changes
        await loadLibraryIndicators();
    } catch (e: unknown) {
        alert(`Failed to save: ${(e as Error).message}`);
    }
}

function isIndexWatchlistItem(wl?: WatchlistMeta | null): boolean {
    return wl?.kind === "index" || Boolean(wl?.readonly);
}

function formatWatchlistShortDate(iso?: string | null): string {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${mm}-${dd}`;
}

function formatWatchlistDateTime(iso?: string | null): string {
    if (!iso) return "未记录";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("zh-CN", { hour12: false });
}

function renderSidebarWatchlistButton(wl: WatchlistSummary, isIndex: boolean): string {
    const isSelected = state.selectedWatchlist === wl.filename;
    const btnStateClass = isSelected
        ? "bg-blue-100 text-blue-700 font-medium"
        : "hover:bg-gray-100 text-gray-700";

    if (!isIndex) {
        return `
            <div class="flex items-center justify-between">
              <button data-filename="${escapeHtml(wl.filename)}" class="watchlist-item flex-1 min-w-0 text-left px-3 py-2 rounded text-sm transition-colors ${btnStateClass}">
                <div class="truncate">${escapeHtml(wl.name)}</div>
                <div class="text-xs text-gray-400">${wl.itemCount} stocks</div>
              </button>
              <button class="wl-delete-btn text-red-500 hover:text-red-700 px-2 opacity-50 hover:opacity-100" data-filename="${escapeHtml(wl.filename)}" title="删除列表">×</button>
            </div>`;
    }

    const marketBadge = wl.market === "CN"
        ? '<span class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 font-medium flex-shrink-0">A股</span>'
        : '<span class="text-[10px] px-1.5 py-0.5 rounded bg-indigo-100 text-indigo-700 font-medium flex-shrink-0">美股</span>';
    const shortDate = formatWatchlistShortDate(wl.updatedAt);
    const statusBadge = wl.updateRecommended
        ? `<span class="text-[10px] px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-medium flex-shrink-0" title="${escapeHtml(wl.updateReason || "建议更新")}">建议更新</span>`
        : '<span class="text-[10px] px-1.5 py-0.5 rounded bg-green-100 text-green-700 font-medium flex-shrink-0">✓ 最新</span>';

    return `
        <div class="flex items-center justify-between">
          <button data-filename="${escapeHtml(wl.filename)}" class="watchlist-item flex-1 min-w-0 text-left px-3 py-2 rounded text-sm transition-colors ${btnStateClass}">
            <div class="flex items-center justify-between gap-1.5">
              <span class="truncate">${escapeHtml(wl.name)}</span>
              ${marketBadge}
            </div>
            <div class="mt-0.5 flex items-center justify-between gap-1 text-xs text-gray-400">
              <span>${wl.itemCount} stocks${shortDate ? ` · ${shortDate}` : ""}</span>
              ${statusBadge}
            </div>
          </button>
        </div>`;
}

function renderWatchlistSidebar() {
    const list = document.getElementById("watchlist-list")!;
    list.innerHTML = "";
    const customLists = state.watchlists.filter(w => !isIndexWatchlistItem(w));
    const indexLists = state.watchlists.filter(w => isIndexWatchlistItem(w));

    const customHeader = document.createElement("li");
    customHeader.className = "px-2 pt-1 pb-0.5 text-xs font-semibold text-gray-500 flex items-center justify-between";
    customHeader.innerHTML = `<span>⭐ 自定义自选 (${customLists.length})</span>`;
    list.appendChild(customHeader);

    if (customLists.length === 0) {
        const emptyCustom = document.createElement("li");
        emptyCustom.className = "px-3 py-2 text-xs text-gray-400";
        emptyCustom.textContent = "暂无自定义自选，点击右上角 + New 新建";
        list.appendChild(emptyCustom);
    } else {
        for (const wl of customLists) {
            const li = document.createElement("li");
            li.innerHTML = renderSidebarWatchlistButton(wl, false);
            list.appendChild(li);
        }
    }

    if (indexLists.length > 0) {
        const staleCount = indexLists.filter(w => w.updateRecommended).length;
        const indexHeader = document.createElement("li");
        indexHeader.className = "px-2 pt-3 pb-1 mt-2 border-t border-gray-200 text-xs font-semibold text-gray-500 flex items-center justify-between gap-1";
        indexHeader.innerHTML = `
            <div class="flex items-center gap-1.5 min-w-0">
                <span>📊 指数成分股 (${indexLists.length})</span>
                ${staleCount > 0 ? `<span class="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-800 font-medium">${staleCount} 待更新</span>` : ""}
            </div>
            <button id="btn-refresh-all-indices" type="button" ${state.refreshingAllIndices ? "disabled" : ""}
                    class="text-[11px] px-2 py-0.5 rounded border border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100 disabled:opacity-50 font-medium whitespace-nowrap">
                ${state.refreshingAllIndices ? "更新中..." : "🔄 全部更新"}
            </button>`;
        list.appendChild(indexHeader);

        for (const wl of indexLists) {
            const li = document.createElement("li");
            li.innerHTML = renderSidebarWatchlistButton(wl, true);
            list.appendChild(li);
        }
    }
}

function updateWatchlistDetailChrome() {
    const data = state.currentWatchlistData;
    if (!data) return;
    const isReadonly = isIndexWatchlistItem(data);

    const badge = document.getElementById("watchlist-kind-badge");
    if (badge) {
        badge.classList.remove("hidden");
        if (isReadonly) {
            badge.textContent = `🔒 ${data.marketLabel || "官方指数"} · 只读`;
            badge.className = "text-xs px-2 py-0.5 rounded-full font-medium bg-blue-100 text-blue-700";
        } else {
            badge.textContent = "⭐ 自定义自选";
            badge.className = "text-xs px-2 py-0.5 rounded-full font-medium bg-gray-100 text-gray-700";
        }
    }

    const refreshBtn = document.getElementById("btn-refresh-watchlist") as HTMLButtonElement | null;
    if (refreshBtn) {
        refreshBtn.classList.toggle("hidden", !isReadonly);
        const busy = state.refreshingAllIndices || state.refreshingWatchlist === data.filename;
        refreshBtn.disabled = busy;
        refreshBtn.textContent = busy ? "更新中..." : "🔄 更新成分股";
    }

    document.getElementById("btn-add-stock")?.classList.toggle("hidden", isReadonly);
    document.getElementById("btn-batch-import")?.classList.toggle("hidden", isReadonly);
    if (isReadonly) {
        document.getElementById("btn-save-watchlist")?.classList.add("hidden");
    } else {
        document.getElementById("btn-save-watchlist")?.classList.toggle("hidden", !state.watchlistDirty);
    }
    document.getElementById("stock-table-actions-col")?.classList.toggle("hidden", isReadonly);

    const banner = document.getElementById("watchlist-index-banner");
    if (banner) {
        if (!isReadonly) {
            banner.classList.add("hidden");
            banner.innerHTML = "";
        } else {
            banner.classList.remove("hidden");
            const isStale = Boolean(data.updateRecommended);
            banner.className = isStale
                ? "mb-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-900"
                : "mb-3 rounded-lg border border-slate-200 bg-slate-50 px-4 py-2.5 text-xs text-slate-700";
            const updatedText = formatWatchlistDateTime(data.updatedAt);
            const scheduleText = data.scheduleLabel ? `调样周期：${escapeHtml(data.scheduleLabel)}` : "";
            const nextText = data.nextRebalanceDate ? `下次定期调样：${escapeHtml(data.nextRebalanceDate)}` : "";
            const statusLine = isStale
                ? `<span class="font-medium text-amber-800">⚠️ ${escapeHtml(data.updateReason || "建议更新成分股")}</span>`
                : `<span class="font-medium text-emerald-700">✓ 当前成分股已是最新</span>`;
            banner.innerHTML = `
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
                        <span>上次更新：<strong class="font-medium">${escapeHtml(updatedText)}</strong></span>
                        ${scheduleText ? `<span>${scheduleText}</span>` : ""}
                        ${nextText ? `<span>${nextText}</span>` : ""}
                    </div>
                    <div>${statusLine}</div>
                </div>`;
        }
    }
}

async function refreshSingleIndexWatchlist(filename: string) {
    if (state.refreshingWatchlist || state.refreshingAllIndices) return;
    state.refreshingWatchlist = filename;
    updateWatchlistDetailChrome();
    try {
        const res = await api<{
            ok: boolean;
            name: string;
            itemCount: number;
            addedCount: number;
            removedCount: number;
        }>(`/api/watchlists/${encodeURIComponent(filename)}/refresh`, { method: "POST" });
        await loadWatchlists();
        if (state.selectedWatchlist === filename) {
            await selectWatchlist(filename);
        }
        toast(`${res.name} 已更新：共 ${res.itemCount} 只（+${res.addedCount} / -${res.removedCount}）`);
    } catch (e: unknown) {
        alert(`更新失败: ${(e as Error).message}`);
    } finally {
        state.refreshingWatchlist = null;
        updateWatchlistDetailChrome();
    }
}

async function refreshAllIndexWatchlists() {
    if (state.refreshingAllIndices || state.refreshingWatchlist) return;
    state.refreshingAllIndices = true;
    renderWatchlistSidebar();
    updateWatchlistDetailChrome();
    try {
        const res = await api<{
            success: boolean;
            total: number;
            succeeded: number;
            failed: number;
            results: Array<{ filename: string; name: string; ok: boolean; error?: string | null }>;
        }>("/api/watchlists/refresh-indices", { method: "POST" });
        await loadWatchlists();
        if (state.selectedWatchlist) {
            await selectWatchlist(state.selectedWatchlist);
        }
        if (res.failed > 0) {
            const failedNames = res.results.filter(r => !r.ok).map(r => r.name).join(", ");
            toast(`指数更新完成：${res.succeeded}/${res.total} 成功，失败：${failedNames}`);
        } else {
            toast(`全部 ${res.succeeded} 个指数成分股已更新到最新`);
        }
    } catch (e: unknown) {
        alert(`批量更新失败: ${(e as Error).message}`);
    } finally {
        state.refreshingAllIndices = false;
        renderWatchlistSidebar();
        updateWatchlistDetailChrome();
    }
}

async function selectWatchlist(filename: string) {
    if (state.watchlistDirty && state.selectedWatchlist !== filename) {
        if (!confirm("Unsaved changes. Discard?")) return;
        state.currentWatchlistData = null;
        state.watchlistDirty = false;
        updateModifiedUI();
    }
    state.selectedWatchlist = filename;
    renderWatchlistSidebar();
    state.currentWatchlistData = await api<WatchlistData>(`/api/watchlists/${filename}`);
    state.watchlistDirty = false;
    renderStockTable();
    document.getElementById("watchlist-empty")!.classList.add("hidden");
    document.getElementById("watchlist-content")!.classList.remove("hidden");
    document.getElementById("watchlist-title")!.textContent = `${state.currentWatchlistData.name} (${state.currentWatchlistData.items.length} stocks)`;
    updateWatchlistDetailChrome();
}

function renderStockTable() {
    if (!state.currentWatchlistData) return;
    const isReadonly = isIndexWatchlistItem(state.currentWatchlistData);
    const tbody = document.getElementById("stock-table")!;
    tbody.innerHTML = "";
    const items = state.currentWatchlistData.items;
    if (items.length === 0) {
        tbody.innerHTML = `<tr><td colspan="${isReadonly ? 3 : 4}" class="px-4 py-4 text-center text-gray-500">No stocks</td></tr>`;
        return;
    }
    for (let i = 0; i < items.length; i++) {
        const item = items[i];
        const tr = document.createElement("tr");
        tr.className = "hover:bg-gray-50";
        const tags = (item.tags || []).map(t => `<span class="bg-gray-100 px-1.5 py-0.5 rounded text-xs">${escapeHtml(t)}</span>`).join(" ");
        if (isReadonly) {
            tr.innerHTML = `
                <td class="px-4 py-2 text-sm text-gray-900">${escapeHtml(item.code)}</td>
                <td class="px-4 py-2 text-sm text-gray-600">${escapeHtml(item.name || "-")}</td>
                <td class="px-4 py-2 text-sm text-gray-600">${tags || "-"}</td>`;
        } else {
            tr.innerHTML = `
                <td class="px-4 py-2 text-sm text-gray-900">${escapeHtml(item.code)}</td>
                <td class="px-4 py-2 text-sm text-gray-600"><span class="editable-name cursor-pointer hover:bg-gray-100 px-1 rounded" data-idx="${i}" title="Click to edit">${escapeHtml(item.name || "-")}</span></td>
                <td class="px-4 py-2 text-sm text-gray-600"><div class="editable-tags cursor-pointer hover:bg-gray-100 px-1 rounded min-h-[20px]" data-idx="${i}" title="Click to edit tags">${tags || "-"}</div></td>
                <td class="px-4 py-2 text-sm"><button data-idx="${i}" class="text-red-600 hover:text-red-800 delete-stock-btn">Delete</button></td>`;
        }
        tbody.appendChild(tr);
    }
    if (!isReadonly) {
        tbody.querySelectorAll(".delete-stock-btn").forEach(btn => {
            btn.addEventListener("click", (e) => {
                const idx = parseInt((e.target as HTMLElement).dataset.idx || "0");
                state.currentWatchlistData!.items.splice(idx, 1);
                markWatchlistDirty();
                renderStockTable();
            });
        });
        tbody.querySelectorAll(".editable-name").forEach(span => {
            span.addEventListener("click", (e) => {
                const idx = parseInt((e.currentTarget as HTMLElement).dataset.idx || "0");
                startEditName(idx);
            });
        });
        tbody.querySelectorAll(".editable-tags").forEach(div => {
            div.addEventListener("click", (e) => {
                const idx = parseInt((e.currentTarget as HTMLElement).dataset.idx || "0");
                startEditTags(idx);
            });
        });
    }
}

function startEditName(idx: number) {
    if (!state.currentWatchlistData) return;
    const item = state.currentWatchlistData.items[idx];
    const span = document.querySelector(`.editable-name[data-idx="${idx}"]`) as HTMLElement;
    if (!span) return;
    const input = document.createElement("input");
    input.type = "text";
    input.value = item.name || "";
    input.className = "border border-blue-400 rounded px-1 py-0.5 text-sm w-full";
    input.dataset.idx = String(idx);
    const finish = () => {
        const newName = input.value.trim();
        if (newName !== (item.name || "")) {
            item.name = newName || undefined;
            markWatchlistDirty();
        }
        renderStockTable();
    };
    input.addEventListener("blur", finish);
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { input.blur(); }
        if (e.key === "Escape") {
            input.removeEventListener("blur", finish);
            renderStockTable();
        }
    });
    span.replaceWith(input);
    input.focus();
    input.select();
}

function startEditTags(idx: number) {
    if (!state.currentWatchlistData) return;
    const item = state.currentWatchlistData.items[idx];
    const container = document.querySelector(`.editable-tags[data-idx="${idx}"]`) as HTMLElement;
    if (!container) return;

    container.classList.remove("cursor-pointer", "hover:bg-gray-100");
    container.innerHTML = "";

    const pillsDiv = document.createElement("div");
    pillsDiv.className = "flex flex-wrap gap-1 mb-1";

    const renderPills = () => {
        pillsDiv.innerHTML = "";
        for (let t = 0; t < (item.tags || []).length; t++) {
            const pill = document.createElement("span");
            pill.className = "bg-blue-100 text-blue-800 px-1.5 py-0.5 rounded text-xs inline-flex items-center gap-0.5";
            pill.innerHTML = `${escapeHtml(item.tags[t])}<span class="tag-remove-btn cursor-pointer font-bold ml-0.5" data-tag-idx="${t}">&times;</span>`;
            pillsDiv.appendChild(pill);
        }
    };
    renderPills();

    const input = document.createElement("input");
    input.type = "text";
    input.placeholder = "Add tag, Enter to confirm";
    input.className = "border border-blue-400 rounded px-1 py-0.5 text-xs w-full";

    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            const val = input.value.trim();
            if (val) {
                const newTags = val.split(",").map(s => s.trim()).filter(Boolean);
                for (const nt of newTags) {
                    if (!(item.tags || []).includes(nt)) {
                        if (!item.tags) item.tags = [];
                        item.tags.push(nt);
                    }
                }
                input.value = "";
                markWatchlistDirty();
                renderPills();
            }
        }
        if (e.key === "Escape") {
            renderStockTable();
        }
    });

    pillsDiv.addEventListener("click", (e) => {
        const target = (e as MouseEvent).target as HTMLElement;
        if (target.classList.contains("tag-remove-btn")) {
            const tagIdx = parseInt(target.dataset.tagIdx || "0");
            item.tags.splice(tagIdx, 1);
            markWatchlistDirty();
            renderPills();
            input.focus();
        }
    });

    container.appendChild(pillsDiv);
    container.appendChild(input);
    input.focus();

    const finishEdit = (e: MouseEvent) => {
        if (container.contains(e.target as Node)) return;
        document.removeEventListener("click", finishEdit);
        renderStockTable();
    };
    setTimeout(() => document.addEventListener("click", finishEdit), 0);
}

function markWatchlistDirty() {
    state.watchlistDirty = true;
    updateModifiedUI();
}

function updateModifiedUI() {
    const indicator = document.getElementById("save-indicator")!;
    const saveBtn = document.getElementById("btn-save-watchlist")!;
    if (state.watchlistDirty) {
        indicator.classList.remove("hidden");
        saveBtn.classList.remove("hidden");
    } else {
        indicator.classList.add("hidden");
        saveBtn.classList.add("hidden");
    }
}

async function saveWatchlist() {
    if (!state.currentWatchlistData || !state.selectedWatchlist) return;
    const cleanItems = state.currentWatchlistData.items.map(item => ({
        code: item.code, name: item.name || undefined, tags: item.tags || [],
    }));
    await api(`/api/watchlists/${state.selectedWatchlist}`, {
        method: "PUT",
        body: JSON.stringify({
            name: state.currentWatchlistData.name,
            description: state.currentWatchlistData.description || "",
            items: cleanItems,
        }),
    });
    state.watchlistDirty = false;
    updateModifiedUI();
    loadWatchlists();
    toast("Watchlist saved");
}

async function openNewWatchlist() {
    const name = prompt("Watchlist name:");
    if (!name) return;
    const filename = name.replace(/[^a-zA-Z0-9_-\s]/g, "").trim().replace(/\s+/g, "_") + ".yaml";
    await api(`/api/watchlists/${filename}`, {
        method: "PUT",
        body: JSON.stringify({ name: name.replace(/\s+/g, "_"), description: "", items: [] }),
    });
    toast(`Created ${filename}`);
    loadWatchlists();
}

function updateAddStockPreview() {
    const market = (document.getElementById("add-stock-market") as HTMLSelectElement).value;
    const code = (document.getElementById("add-stock-code") as HTMLInputElement).value.trim();
    const preview = document.getElementById("add-stock-preview")!;
    const previewCode = document.getElementById("add-stock-preview-code")!;

    if (market && code) {
        previewCode.textContent = formatStockCode(code, market);
        preview.classList.remove("hidden");
    } else {
        preview.classList.add("hidden");
    }
}

function openModal(id: string) { document.getElementById(id)!.classList.remove("hidden"); }
function closeModal(id: string) { document.getElementById(id)!.classList.add("hidden"); }

function openAddStockModal() {
    (document.getElementById("add-stock-market") as HTMLSelectElement).value = "";
    (document.getElementById("add-stock-code") as HTMLInputElement).value = "";
    (document.getElementById("add-stock-name") as HTMLInputElement).value = "";
    (document.getElementById("add-stock-tags") as HTMLInputElement).value = "";
    document.getElementById("add-stock-warning")!.classList.add("hidden");
    document.getElementById("add-stock-preview")!.classList.add("hidden");
    openModal("modal-add-stock");
}

async function confirmAddStock() {
    const market = (document.getElementById("add-stock-market") as HTMLSelectElement).value;
    const rawCode = (document.getElementById("add-stock-code") as HTMLInputElement).value.trim();
    if (!market && !rawCode.includes(".")) { alert("Please select a market"); return; }
    if (!rawCode) { alert("Code is required"); return; }

    const code = formatStockCode(rawCode, market);
    const name = (document.getElementById("add-stock-name") as HTMLInputElement).value.trim();
    const tagsStr = (document.getElementById("add-stock-tags") as HTMLInputElement).value.trim();

    try {
        const res = await api<{ found: boolean; inLists?: string[] }>("/api/watchlists/search", { method: "POST", body: JSON.stringify({ code }) });
        if (res.found) {
            const warning = document.getElementById("add-stock-warning")!;
            warning.textContent = `Already in: ${res.inLists.join(", ")}`;
            warning.classList.remove("hidden");
        }
    } catch (e) { }
    if (!state.currentWatchlistData) {
        state.currentWatchlistData = { filename: "", name: "", description: "", items: [] };
    }
    state.currentWatchlistData.items.push({
        code, name: name || undefined, tags: tagsStr ? tagsStr.split(",").map(s => s.trim()).filter(Boolean) : [],
    });
    markWatchlistDirty();
    renderStockTable();
    closeModal("modal-add-stock");
}

function openBatchModal() {
    (document.getElementById("batch-input") as HTMLTextAreaElement).value = "";
    openModal("modal-batch");
}

function confirmBatchImport() {
    const text = (document.getElementById("batch-input") as HTMLTextAreaElement).value.trim();
    if (!text) { alert("No data"); return; }
    let added = 0;
    for (const line of text.split("\n").filter(l => l.trim())) {
        const parts = line.trim().split(/\s+/);
        if (parts[0]) {
            state.currentWatchlistData!.items.push({ code: parts[0], name: parts.slice(1).join(" ") || undefined, tags: ["Personal"] });
            added++;
        }
    }
    markWatchlistDirty();
    renderStockTable();
    closeModal("modal-batch");
    toast(`Imported ${added} stocks`);
}

function renderTaskTable() {
    const tbody = document.getElementById("task-table")!;
    tbody.innerHTML = "";
    const listArea = document.getElementById("task-list-area")!;
    const emptyMsg = document.getElementById("task-file-empty")!;
    
    // Always show the list area if a file is selected, even if empty
    listArea.classList.remove("hidden");
    emptyMsg.classList.add("hidden");

    if (state.tasks.length === 0) {
        tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-4 text-center text-sm text-gray-400">No tasks yet. Click "+ New Task" to add.</td></tr>`;
        return;
    }

    for (const task of state.tasks) {
        const tr = document.createElement("tr");
        tr.className = "hover:bg-gray-50";
        tr.innerHTML = `
            <td class="px-4 py-2 text-sm font-medium text-gray-900 break-words">${task.name}</td>
            <td class="px-4 py-2 text-sm text-gray-600 break-words">${task.watchlist}</td>
            <td class="px-4 py-2 text-sm text-gray-600 break-words">${task.strategies.join(", ")}</td>
            <td class="px-4 py-2 text-sm text-right whitespace-nowrap">
                <button data-id="${task.id}" class="text-blue-600 hover:text-blue-800 mr-2 edit-task-btn">Edit</button>
                <button data-id="${task.id}" class="text-red-600 hover:text-red-800 delete-task-btn">Delete</button>
            </td>`;
        tbody.appendChild(tr);
    }
    tbody.querySelectorAll(".edit-task-btn").forEach(btn => {
        btn.addEventListener("click", (e) => openTaskModal((e.target as HTMLElement).dataset.id || ""));
    });
    tbody.querySelectorAll(".delete-task-btn").forEach(btn => {
        btn.addEventListener("click", async (e) => {
            const id = (e.target as HTMLElement).dataset.id || "";
            const name = state.tasks.find(t => t.id === id)?.name || id;
            if (confirm(`Delete "${name}"?`)) {
                await api(`/api/tasks/${id}`, { method: "DELETE" });
                toast(`Task "${name}" deleted`);
                loadTasks(state.selectedTaskFile);
                loadTaskFiles();
            }
        });
    });
}

async function openTaskModal(taskId?: string) {
    const isEdit = !!taskId;
    document.getElementById("task-modal-title")!.textContent = isEdit ? "Edit Task" : "New Task";
    if (!state.selectedTaskFile) { toast("Please select a task file first."); return; }
    const wlSelect = document.getElementById("task-watchlist") as HTMLSelectElement;
    wlSelect.innerHTML = "";
    for (const wl of state.watchlists) {
        const opt = document.createElement("option");
        opt.value = `watchlists/${wl.filename}`;
        opt.textContent = wl.name;
        wlSelect.appendChild(opt);
    }
    const stratContainer = document.getElementById("task-strategies")!;
    stratContainer.innerHTML = "";
    for (const s of state.strategies) {
        const label = document.createElement("label");
        label.className = "flex items-center gap-2";
        label.innerHTML = `<input type="checkbox" value="${s.id}" class="task-strategy-cb"><span class="text-sm">${s.name} (${s.type})</span>`;
        stratContainer.appendChild(label);
    }
    if (isEdit) {
        const task = state.tasks.find(t => t.id === taskId);
        if (!task) return;
        (document.getElementById("task-name") as HTMLInputElement).value = task.name;
        wlSelect.value = task.watchlist;
        stratContainer.querySelectorAll(".task-strategy-cb").forEach((cb: HTMLInputElement) => {
            cb.checked = task.strategies.includes(cb.value);
        });
    } else {
        (document.getElementById("task-name") as HTMLInputElement).value = "";
    }
    
    const saveBtn = document.getElementById("btn-save-task")!;
    saveBtn.onclick = async () => {
        if (!state.selectedTaskFile) { toast("Please select a task file first."); return; }
        const taskName = (document.getElementById("task-name") as HTMLInputElement).value.trim();
        if (!taskName) { alert("Name required"); return; }
        if (!wlSelect.value) { alert("Watchlist required"); return; }
        const strategies = [...stratContainer.querySelectorAll(".task-strategy-cb:checked")].map(cb => (cb as HTMLInputElement).value);
        const payload = { name: taskName, watchlist: wlSelect.value, strategies };
        try {
            if (isEdit) {
                await api(`/api/tasks/${taskId}`, { method: "PUT", body: JSON.stringify(payload) });
                toast("Task updated");
            } else {
                await api(`/api/tasks?filename=${encodeURIComponent(state.selectedTaskFile)}`, { method: "POST", body: JSON.stringify(payload) });
                toast("Task created");
            }
            closeModal("modal-task");
            loadTasks(state.selectedTaskFile);
            loadTaskFiles();
        } catch (e: any) {
            alert(`Failed: ${e.message}`);
        }
    };
    openModal("modal-task");
}



function populateSettingsForm(raw: Record<string, unknown>): void {
    for (const [fieldId, dataPath] of Object.entries(SETTINGS_FIELD_MAP)) {
        const el = document.getElementById(fieldId) as HTMLInputElement | HTMLSelectElement;
        if (!el) continue;
        const val = getNestedValue(raw, dataPath);
        if (val !== undefined) {
            if (el.type === "checkbox") {
                (el as HTMLInputElement).checked = val === true || val === "true";
            } else {
                el.value = String(val);
            }
        }
    }
}

function collectFormValues(): Record<string, unknown> {
    const result = { ...state.rawConfig };
    for (const [, dataPath] of Object.entries(SETTINGS_FIELD_MAP)) {
        const els = document.querySelectorAll(`[data-path="${dataPath}"]`);
        if (els.length === 0) continue;
        const rawVal = (els[0] as HTMLInputElement | HTMLSelectElement).value;
        let parsed: unknown = rawVal;
        if (dataPath.includes("_size") || dataPath.includes("_min") || dataPath.includes("_max") || dataPath.includes("port") || dataPath.includes("multiplier") || dataPath.includes("buffer") || dataPath.includes("workers")) {
            const num = Number(rawVal);
            if (!isNaN(num)) parsed = num;
        }
        if ((els[0] as HTMLInputElement).type === "checkbox") {
            parsed = (els[0] as HTMLInputElement).checked;
        }
        setNestedValue(result, dataPath, parsed);
    }
    return result;
}

async function saveSettings(): Promise<void> {
    try {
        await api<{ success: boolean }>("/api/config", {
            method: "PUT",
            body: JSON.stringify({ raw: collectFormValues() }),
        });
        await loadConfig();
        const status = document.getElementById("settings-save-status")!;
        status.textContent = "✅ Saved successfully";
        status.className = "text-sm text-green-600";
        setTimeout(() => {
            status.textContent = "";
            hideSaveSettings();
        }, 3000);
    } catch (e: unknown) {
        const status = document.getElementById("settings-save-status")!;
        status.textContent = `❌ Failed: ${(e as Error).message}`;
        status.className = "text-sm text-red-600";
    }
}

function markSettingsDirty(): void {
    document.getElementById("settings-save-area")!.classList.remove("hidden");
    document.getElementById("btn-save-settings")!.classList.remove("hidden");
}

function hideSaveSettings(): void {
    document.getElementById("settings-save-area")!.classList.add("hidden");
    document.getElementById("btn-save-settings")!.classList.add("hidden");
}

let searchTimeout: ReturnType<typeof setTimeout> | null = null;

async function handleSearch() {
    const input = (document.getElementById("search-input") as HTMLInputElement).value.trim();
    const resultsDiv = document.getElementById("search-results")!;
    const statusDiv = document.getElementById("search-status")!;
    if (input.length < 2) { resultsDiv.classList.add("hidden"); statusDiv.classList.add("hidden"); return; }
    const res = await api<{ found: boolean; inLists?: string[]; fuzzyMatches?: { code: string; name?: string; watchlist?: string }[] }>("/api/watchlists/search", { method: "POST", body: JSON.stringify({ code: input }) });
    resultsDiv.classList.remove("hidden");
    if (res.found) {
        statusDiv.classList.remove("hidden");
        statusDiv.innerHTML = `<span class="text-green-600">Found in:</span> ${res.inLists.join(", ")}`;
        if (res.fuzzyMatches?.length) {
            renderFuzzyMatches(res.fuzzyMatches, resultsDiv);
        } else {
            resultsDiv.innerHTML = res.inLists.map(l => `<div class="px-3 py-2 text-sm text-gray-600 hover:bg-gray-50">In: ${l}</div>`).join("");
        }
    } else if (res.fuzzyMatches?.length) {
        statusDiv.classList.add("hidden");
        renderFuzzyMatches(res.fuzzyMatches, resultsDiv);
    } else {
        statusDiv.classList.remove("hidden");
        statusDiv.innerHTML = '<span class="text-red-500">Not found</span>';
        resultsDiv.innerHTML = '<div class="px-3 py-2 text-sm text-gray-400">No matches</div>';
    }
}

function renderFuzzyMatches(matches: { code: string; name?: string; watchlist?: string }[], container: HTMLElement) {
    const byWatchlist: Record<string, { code: string; name?: string }[]> = {};
    for (const m of matches) {
        const wl = m.watchlist || "Unknown";
        if (!byWatchlist[wl]) byWatchlist[wl] = [];
        byWatchlist[wl].push({ code: m.code, name: m.name });
    }
    let html = "";
    for (const [wl, stocks] of Object.entries(byWatchlist)) {
        html += `<div class="px-3 py-1 text-xs text-gray-500 bg-gray-50 font-medium">${wl} (${stocks.length})</div>`;
        for (const s of stocks) {
            html += `<div class="px-3 py-2 text-sm hover:bg-blue-50 cursor-pointer search-stock-item" data-code="${s.code}" data-watchlist="${wl}">
                <span class="font-mono text-gray-900">${s.code}</span>
                <span class="text-gray-500 ml-2">${s.name || ""}</span>
            </div>`;
        }
    }
    container.innerHTML = html;
    container.querySelectorAll(".search-stock-item").forEach(el => {
        el.addEventListener("click", async () => {
            const code = (el as HTMLElement).dataset.code!;
            const wl = (el as HTMLElement).dataset.watchlist!;
            container.classList.add("hidden");
            document.getElementById("search-status")!.classList.add("hidden");
            (document.getElementById("search-input") as HTMLInputElement).value = "";
            await selectWatchlist(wl);
            highlightStockRow(code);
        });
    });
}

function highlightStockRow(code: string) {
    const tbody = document.getElementById("stock-table")!;
    const rows = tbody.querySelectorAll("tr");
    for (const row of rows) {
        const codeCell = row.querySelector("td:first-child");
        if (codeCell && codeCell.textContent?.trim() === code) {
            row.classList.add("bg-yellow-100");
            row.scrollIntoView({ behavior: "smooth", block: "center" });
            setTimeout(() => row.classList.remove("bg-yellow-100"), 3000);
            break;
        }
    }
}

// ---- Browse Directory Modal ----
const DEFAULT_BROWSE_DIR = "/Users/neo";
let browseTargetInputId = "run-output-path";
let browseCurrentPath = DEFAULT_BROWSE_DIR;

function openBrowseDir(targetInputId: string, startPath: string) {
    browseTargetInputId = targetInputId;
    browseCurrentPath = startPath || DEFAULT_BROWSE_DIR;
    (document.getElementById("browse-new-folder") as HTMLElement).classList.add("hidden");
    (document.getElementById("modal-browse-dir") as HTMLElement).classList.remove("hidden");
    loadBrowseDir(browseCurrentPath);
}

async function loadBrowseDir(path: string) {
    const list = document.getElementById("browse-list")!;
    list.innerHTML = '<div class="text-gray-400 text-sm text-center py-8">Loading...</div>';
    try {
        const data = await api<{
            current_path: string; relative_path: string; parent_path: string;
            name: string; directories: string[]; has_parent: boolean;
        }>(`/api/browse/?path=${encodeURIComponent(path)}`);
        browseCurrentPath = data.current_path;
        document.getElementById("browse-breadcrumb")!.textContent = data.relative_path || data.current_path;
        document.getElementById("browse-current-path")!.textContent = data.relative_path || data.current_path;

        // Parent button
        const upBtn = document.getElementById("btn-browse-up")! as HTMLButtonElement;
        upBtn.disabled = !data.has_parent;
        upBtn.style.opacity = data.has_parent ? "1" : "0.4";

        const items = data.directories;
        if (items.length === 0) {
            list.innerHTML = '<div class="text-gray-400 text-sm text-center py-8">No subdirectories</div>';
            return;
        }
        list.innerHTML = items.map(d =>
            `<div class="browse-item flex items-center gap-2 px-3 py-1.5 rounded cursor-pointer hover:bg-blue-50" data-name="${d}">
                <span class="text-base">📁</span>
                <span class="text-sm text-gray-800">${d}</span>
            </div>`
        ).join("");
        list.querySelectorAll(".browse-item").forEach(el => {
            el.addEventListener("dblclick", () => {
                const name = (el as HTMLElement).dataset.name!;
                const parent = browseCurrentPath === "/" ? "" : browseCurrentPath;
                loadBrowseDir(parent ? `${parent}/${name}` : name);
            });
        });
    } catch (e: any) {
        list.innerHTML = `<div class="text-red-400 text-sm text-center py-8">Error: ${e.message}</div>`;
    }
}

function handleBrowseSelect() {
    const target = document.getElementById(browseTargetInputId) as HTMLInputElement;
    if (target) {
        const rel = (document.getElementById("browse-current-path") as HTMLElement).textContent;
        target.value = rel || browseCurrentPath;
    }
    closeModal("modal-browse-dir");
}

function handleBrowseMkdir() {
    const nameInput = document.getElementById("browse-new-folder-name") as HTMLInputElement;
    const name = nameInput.value.trim();
    if (!name) return;
    api("/api/browse/mkdir", {
        method: "POST",
        body: JSON.stringify({ path: browseCurrentPath, name }),
    }).then(() => {
        nameInput.value = "";
        (document.getElementById("browse-new-folder") as HTMLElement).classList.add("hidden");
        loadBrowseDir(browseCurrentPath);
        toast("Folder created");
    }).catch((e: any) => toast(`Failed: ${e.message}`));
}

// ---- End of Browse functions ----

function toast(msg: string) {
    const el = document.getElementById("toast")!;
    document.getElementById("toast-message")!.textContent = msg;
    el.classList.remove("hidden");
    setTimeout(() => el.classList.add("hidden"), 3000);
}

function setupEventListeners() {
    document.querySelectorAll('[data-tab]').forEach(btn => {
        btn.addEventListener("click", () => switchTab((btn as HTMLElement).dataset.tab!));
    });
    document.getElementById("btn-new-watchlist")!.addEventListener("click", openNewWatchlist);
    document.getElementById("btn-add-stock")!.addEventListener("click", openAddStockModal);
    document.getElementById("btn-batch-import")!.addEventListener("click", openBatchModal);
    document.getElementById("btn-save-watchlist")!.addEventListener("click", saveWatchlist);
    document.getElementById("btn-cancel-add")!.addEventListener("click", () => closeModal("modal-add-stock"));
    document.getElementById("btn-confirm-add")!.addEventListener("click", confirmAddStock);
    document.getElementById("add-stock-market")!.addEventListener("change", updateAddStockPreview);
    document.getElementById("add-stock-code")!.addEventListener("input", updateAddStockPreview);
    document.getElementById("btn-cancel-batch")!.addEventListener("click", () => closeModal("modal-batch"));
    document.getElementById("btn-confirm-batch")!.addEventListener("click", confirmBatchImport);
    document.getElementById("btn-cancel-task")!.addEventListener("click", () => closeModal("modal-task"));
    document.getElementById("btn-new-task")!.addEventListener("click", () => openTaskModal());
    document.getElementById("task-file-list")!.addEventListener("click", async (e) => {
        const target = e.target as HTMLElement;
        const delBtn = target.closest(".tf-delete-btn");
        if (delBtn) {
            e.stopPropagation();
            const filename = (delBtn as HTMLElement).dataset.filename;
            if (!filename) return;
            if (!confirm(`Delete "${filename}" and all tasks within?`)) return;
            try {
                await api(`/api/task-files/${encodeURIComponent(filename)}`, { method: "DELETE" });
                toast(`Deleted ${filename}`);
                if (state.selectedTaskFile === filename) {
                    state.selectedTaskFile = "";
                    renderTaskFileSidebar();
                    const emptyMsg = document.getElementById("task-file-empty")!;
                    const listArea = document.getElementById("task-list-area")!;
                    emptyMsg.classList.remove("hidden");
                    emptyMsg.textContent = "Select a task file";
                    listArea.classList.add("hidden");
                }
                loadTaskFiles();
            } catch (err) {
                alert("Failed to delete task file");
            }
            return;
        }
        const btn = target.closest(".task-file-item");
        if (btn) {
            const filename = (btn as HTMLElement).dataset.filename;
            if (filename) selectTaskFile(filename);
        }
    });
    document.getElementById("btn-new-task-file")!.addEventListener("click", async () => {
        const name = prompt("New task file name (without extension):");
        if (!name) return;
        const filename = name.startsWith("tasks") ? name + ".yaml" : "tasks_" + name.replace(/\s+/g, "_") + ".yaml";
        try {
            await api("/api/task-files", { method: "POST", body: JSON.stringify({ filename }) });
            toast(`Created ${filename}`);
            await loadTaskFiles();
            selectTaskFile(filename);
        } catch (e: any) {
            alert(`Failed: ${e.message}`);
        }
    });
    document.getElementById("search-input")!.addEventListener("input", () => {
        if (searchTimeout) clearTimeout(searchTimeout);
        searchTimeout = setTimeout(handleSearch, 300);
    });
    document.addEventListener("click", (e) => {
        const sr = document.getElementById("search-results")!;
        const si = document.getElementById("search-input")!;
        if (!sr.contains(e.target as Node) && e.target !== si) sr.classList.add("hidden");
    });
    // Event delegation for watchlist actions: refresh-all, delete and select
    document.getElementById("btn-refresh-watchlist")?.addEventListener("click", () => {
        if (state.selectedWatchlist) {
            refreshSingleIndexWatchlist(state.selectedWatchlist);
        }
    });
    const watchlistList = document.getElementById("watchlist-list");
    if (watchlistList) {
        watchlistList.addEventListener("click", async (e) => {
            const target = e.target as HTMLElement;
            if (target.closest("#btn-refresh-all-indices")) {
                e.stopPropagation();
                await refreshAllIndexWatchlists();
                return;
            }
            // Delete button pressed?
            const delBtn = target.closest(".wl-delete-btn");
            if (delBtn) {
                e.stopPropagation();
                const filename = (delBtn as HTMLElement).dataset.filename;
                if (!filename) return;
    const wl = state.watchlists.find(w => w.filename === filename);
                const name = wl?.name ?? filename;
                if (!confirm(`Delete watchlist '${name}'? This cannot be undone.`)) return;
                try {
                    await api(`/api/watchlists/${filename}`, { method: "DELETE" });
                    toast(`Deleted ${name}`);
                    await loadWatchlists();
                    if (state.selectedWatchlist === filename) {
                        state.selectedWatchlist = null;
                        const content = document.getElementById("watchlist-content");
                        const empty = document.getElementById("watchlist-empty");
                        if (content) content.classList.add("hidden");
                        if (empty) empty.classList.remove("hidden");
                    }
                } catch (err) {
                    alert("Failed to delete watchlist");
                }
                return;
            }
            // Selection: clicking anywhere on the watchlist item (button area)
            const btn = target.closest('[data-filename]');
            if (btn) {
                const filename = (btn as HTMLElement).dataset.filename;
                if (filename) {
                    selectWatchlist(filename);
                }
            }
        });
    }

    const saveBtn = document.getElementById("btn-save-settings");
    if (saveBtn) saveBtn.addEventListener("click", saveSettings);

    const resetBtn = document.getElementById("btn-reset-settings");
    if (resetBtn) resetBtn.addEventListener("click", () => {
        populateSettingsForm(state.rawConfig);
        hideSaveSettings();
    });

    document.querySelectorAll("#settings-form input, #settings-form select").forEach(el => {
        el.addEventListener("input", markSettingsDirty);
        el.addEventListener("change", markSettingsDirty);
    });

    const toggleBtn = document.getElementById("btn-toggle-token");
    if (toggleBtn) toggleBtn.addEventListener("click", () => {
        const input = document.getElementById("cfg-tushare-token") as HTMLInputElement;
        const isPassword = input.type === "password";
        input.type = isPassword ? "text" : "password";
        toggleBtn.textContent = isPassword ? "🙈" : "👁️";
    });

    const copyBtn = document.getElementById("btn-copy-token");
    if (copyBtn) copyBtn.addEventListener("click", () => {
        const token = (document.getElementById("cfg-tushare-token") as HTMLInputElement).value;
        if (!token) { toast("Token is empty"); return; }
        navigator.clipboard.writeText(token).then(() => toast("Token copied to clipboard"));
    });

    // Library sub-tab switching
    document.querySelectorAll('[data-subtab]').forEach(btn => {
        btn.addEventListener("click", () => switchLibrarySubTab((btn as HTMLElement).dataset.subtab!));
    });
    document.getElementById("btn-save-params")!.addEventListener("click", saveIndicatorParams);
    document.getElementById("btn-cancel-params")!.addEventListener("click", () => closeModal("modal-indicator-params"));

    // Strategy research notes drawer wiring
    document.querySelectorAll<HTMLElement>("[data-notes-mode]").forEach(btn => {
        btn.addEventListener("click", () => {
            const mode = btn.dataset.notesMode as "preview" | "split" | "edit";
            if (mode) setStrategyNotesMode(mode);
        });
    });
    document.getElementById("btn-close-strategy-notes")?.addEventListener("click", requestCloseStrategyNotes);
    document.getElementById("btn-cancel-strategy-notes")?.addEventListener("click", requestCloseStrategyNotes);
    document.getElementById("strategy-notes-backdrop")?.addEventListener("click", requestCloseStrategyNotes);
    document.getElementById("btn-save-strategy-notes")?.addEventListener("click", () => { persistStrategyNotes(true); });
    document.getElementById("btn-notes-add-todo")?.addEventListener("click", insertTodoIntoNotes);
    document.getElementById("btn-notes-insert-template")?.addEventListener("click", () => applyNotesTemplate(state.notesMode === "edit" ? "edit" : "split"));
    document.getElementById("btn-notes-empty-template")?.addEventListener("click", () => applyNotesTemplate("split"));
    document.getElementById("btn-notes-empty-edit")?.addEventListener("click", () => setStrategyNotesMode("edit"));
    document.getElementById("strategy-notes-textarea")?.addEventListener("input", (e) => {
        const val = (e.target as HTMLTextAreaElement).value;
        state.notesDraftContent = val;
        state.notesDirty = val !== state.notesSavedContent;
        const previewEl = document.getElementById("strategy-notes-preview");
        if (previewEl) {
            previewEl.innerHTML = val.trim()
                ? mdToHtml(val)
                : '<p class="text-sm text-gray-400 italic">暂无内容，请在右侧输入 Markdown 笔记...</p>';
        }
        updateStrategyNotesStatsUI(val);
        updateStrategyNotesDirtyUI();
    });
    document.getElementById("strategy-notes-preview")?.addEventListener("change", async (e) => {
        const target = e.target as HTMLInputElement;
        if (!target || !target.classList.contains("md-task-checkbox")) return;
        const idx = Number(target.dataset.taskIndex);
        if (Number.isNaN(idx)) return;
        const hadManualEdits = state.notesDirty;
        state.notesDraftContent = toggleMarkdownTask(state.notesDraftContent, idx);
        state.notesDirty = state.notesDraftContent !== state.notesSavedContent;
        renderStrategyNotesWorkspace();
        if (!hadManualEdits) {
            await persistStrategyNotes(false);
            toast("已更新优化项状态");
        }
    });
    document.addEventListener("keydown", (e: KeyboardEvent) => {
        const modal = document.getElementById("modal-strategy-notes");
        if (!modal || modal.classList.contains("hidden")) return;
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
            e.preventDefault();
            if (state.notesDirty) persistStrategyNotes(true);
        } else if (e.key === "Escape") {
            e.preventDefault();
            requestCloseStrategyNotes();
        }
    });

    // RUNS: tab and modal wiring
    const runsTab = document.getElementById("tab-runs");
    if (runsTab) runsTab.addEventListener("click", () => switchTab("runs"));
    const newRunBtn = document.getElementById("btn-new-run");
    if (newRunBtn) newRunBtn.addEventListener("click", () => {
        resetRunModal();
        openModal("modal-new-run");
    });

    // Runs modal: cancel/back/check/execute
    document.getElementById("btn-cancel-run")?.addEventListener("click", () => {
        resetRunModal();
        closeModal("modal-new-run");
    });
    document.getElementById("btn-back-run")?.addEventListener("click", () => {
        document.getElementById("run-step-type")!.classList.remove("hidden");
        document.getElementById("run-step-config")!.classList.add("hidden");
        document.getElementById("run-step-preview")!.classList.add("hidden");
        document.getElementById("btn-back-run")!.classList.add("hidden");
        document.getElementById("btn-check-run")!.classList.add("hidden");
        document.getElementById("btn-execute-run")!.classList.add("hidden");
        selectedRunType = "";
    });
    document.getElementById("btn-check-run")?.addEventListener("click", preflightCheck);
    document.getElementById("btn-execute-run")?.addEventListener("click", executeRun);

    // Run type select cards
    document.querySelectorAll('[data-type]').forEach(btn => {
        btn.addEventListener("click", () => selectRunType((btn as HTMLElement).dataset.type!));
    });

    // CLI preview on form changes - all relevant inputs (static)
    document.getElementById("run-stock-code")?.addEventListener("input", updateCliPreview);
    document.getElementById("run-start-date")?.addEventListener("input", updateCliPreview);
    document.getElementById("run-end-date")?.addEventListener("input", updateCliPreview);
    document.getElementById("run-output-path")?.addEventListener("input", updateCliPreview);
    document.getElementById("run-watchlist-select")?.addEventListener("change", updateCliPreview);
    document.getElementById("run-task-config-select")?.addEventListener("change", updateCliPreview);
    document.getElementById("run-daily-mode")?.addEventListener("change", updateCliPreview);
    document.querySelectorAll(".run-indicator").forEach(el => {
        el.addEventListener("change", updateCliPreview);
    });
    // Event delegation for dynamically generated strategy checkboxes
    document.getElementById("run-strategy-checkboxes")?.addEventListener("change", (e) => {
        if (e.target instanceof HTMLInputElement) {
            updateCliPreview();
        }
    });
    document.getElementById("btn-clear-run-strategies")?.addEventListener("click", () => {
        document.querySelectorAll<HTMLInputElement>("#run-strategy-checkboxes input").forEach(input => {
            input.checked = false;
        });
        updateCliPreview();
    });

    // Run sub-tab switching
    document.querySelectorAll<HTMLElement>('[data-runtab]').forEach(button => {
        button.addEventListener("click", () => showRunTab(button.dataset.runtab!));
    });

    // Global helpers for onclick handlers
    (window as any).copyToClipboard = copyToClipboard;
    (window as any).runAgain = runAgain;
    (window as any).resumeRun = resumeRun;
    (window as any).deleteRun = deleteRun;
    (window as any).openFolder = openFolder;

    // Browse directory buttons
    document.getElementById("btn-browse-dir")?.addEventListener("click", () => {
        const input = document.getElementById("run-output-path") as HTMLInputElement;
        openBrowseDir("run-output-path", input?.value || "");
    });
    document.getElementById("btn-browse-close")?.addEventListener("click", () => closeModal("modal-browse-dir"));
    document.getElementById("btn-browse-cancel")?.addEventListener("click", () => closeModal("modal-browse-dir"));
    document.getElementById("btn-browse-select")?.addEventListener("click", handleBrowseSelect);
    document.getElementById("btn-browse-up")?.addEventListener("click", () => {
        // Navigate parent
        const slashIdx = browseCurrentPath.lastIndexOf("/");
        const parent = slashIdx > 0 ? browseCurrentPath.slice(0, slashIdx) : "/";
        loadBrowseDir(parent);
    });
    document.getElementById("btn-browse-new")?.addEventListener("click", () => {
        (document.getElementById("browse-new-folder") as HTMLElement).classList.toggle("hidden");
        (document.getElementById("browse-new-folder-name") as HTMLInputElement).focus();
    });
    document.getElementById("btn-browse-new-ok")?.addEventListener("click", handleBrowseMkdir);
    document.getElementById("browse-new-folder-name")?.addEventListener("keydown", (e: KeyboardEvent) => {
        if (e.key === "Enter") { e.preventDefault(); handleBrowseMkdir(); }
    });
}

init();
