/** @vitest-environment jsdom */

import html from "../../../src/quantflow/web/static/index.html?raw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const scan = {
    id: "scan-1",
    name: "AAPL.US Scan",
    run_type: "stock_scan",
    status: "completed",
    created_at: "2025-06-05T20:00:00Z",
    config: { code: "AAPL.US", start_date: "2025-06-02", end_date: "2025-06-05" },
};

let runs: Array<typeof scan>;
let routes: Map<string, unknown>;
let fetchApi: ReturnType<typeof vi.fn>;

function element<T extends HTMLElement = HTMLElement>(selector: string): T {
    const node = document.querySelector<T>(selector);
    if (!node) throw new Error(`Missing page element ${selector}`);
    return node;
}

async function renderApp() {
    await import("@app");
    await vi.advanceTimersByTimeAsync(0);
}

function edit(selector: string, value: string) {
    const field = element<HTMLInputElement>(selector);
    field.value = value;
    field.dispatchEvent(new Event("input", { bubbles: true }));
    return field;
}

beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2025-06-05T20:00:00Z"));
    const page = new DOMParser().parseFromString(html, "text/html");
    document.body.innerHTML = page.body.innerHTML;
    runs = [];
    routes = new Map<string, unknown>([
        ["GET /api/strategies", { strategies: [{ id: "daily_bull_oversold", name: "Oversold" }] }],
        ["GET /api/watchlists", []],
        ["GET /api/task-files", []],
        ["GET /api/tasks", { tasks: [] }],
        ["GET /api/config", { raw: { web: { port: 8080 } } }],
        ["GET /api/library/strategies", { strategies: [] }],
        ["GET /api/library/indicators", { indicators: [] }],
        ["GET /api/runs/scan-1", { run: scan }],
        ["GET /api/runs/scan-1/logs?tail=500", { lines: ["Finished stock scan"] }],
        ["GET /api/runs/scan-1/files", { files: [] }],
        ["GET /api/runs/scan-1/indicator-data", { data: null }],
    ]);
    fetchApi = vi.fn(async (path: string, options?: RequestInit) => {
        const route = `${options?.method ?? "GET"} ${path}`;
        if (route === "GET /api/runs/") return Response.json({ runs });
        if (!routes.has(route)) return Response.json({ detail: `Unexpected endpoint ${route}` }, { status: 404 });
        const value = routes.get(route);
        return value instanceof Response ? value : Response.json(value);
    });
    vi.stubGlobal("fetch", fetchApi);
    vi.stubGlobal("confirm", vi.fn(() => true));
});

afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
});

describe("Runs in the real application", () => {
    it("renders the initial empty state", async () => {
        await renderApp();
        expect(element("#runs-list").textContent).toContain("No runs yet");
    });

    it("loads details, renders literal names and restores previous scan dates", async () => {
        runs = [{ ...scan, name: "<em>AAPL.US Scan</em>" }];
        await renderApp();
        const item = element('[data-run-id="scan-1"]');
        expect(item.textContent).toContain("<em>AAPL.US Scan</em>");
        expect(item.querySelector("em")).toBeNull();
        item.click();
        await vi.advanceTimersByTimeAsync(0);
        expect(element("#runtab-config").textContent).toContain("completed");
        const again = element<HTMLButtonElement>("#runtab-config button");
        expect(again.textContent).toContain("Run Again");
        // jsdom does not run the inline onclick attributes in the shipped HTML.
        (window as Window & { runAgain: (id: string) => void }).runAgain("scan-1");
        expect(element<HTMLInputElement>("#run-start-date").value).toBe("2025-06-02");
        expect(element<HTMLInputElement>("#run-end-date").value).toBe("2025-06-05");
        expect(element("#run-cli-preview").textContent).toContain("--code AAPL.US");
    });

    it("posts the values entered in the real scan form", async () => {
        routes.set("POST /api/runs/", { ok: true });
        await renderApp();
        element("#btn-new-run").click();
        element('[data-type="stock_scan"]').click();
        expect(element<HTMLInputElement>("#run-start-date").value).toBe("2025-06-05");
        edit("#run-stock-code", "MSFT.US");
        edit("#run-start-date", "2025-06-02");
        edit("#run-end-date", "2025-06-04");
        expect(element("#run-cli-preview").textContent).toContain("--start 2025-06-02 --end 2025-06-04");
        element("#btn-execute-run").click();
        await vi.advanceTimersByTimeAsync(0);
        const submitted = fetchApi.mock.calls.find(([url, options]) => url === "/api/runs/" && options.method === "POST");
        expect(JSON.parse(submitted![1].body)).toMatchObject({
            run_type: "stock_scan", code: "MSFT.US", start_date: "2025-06-02", end_date: "2025-06-04",
        });
        expect(element("#modal-new-run").classList.contains("hidden")).toBe(true);
    });

    it("keeps the run visible when the API rejects deletion", async () => {
        runs = [scan];
        routes.set("DELETE /api/runs/scan-1", Response.json({ detail: "busy" }, { status: 409 }));
        await renderApp();
        await (window as Window & { deleteRun: (id: string) => Promise<void> }).deleteRun("scan-1");
        expect(fetchApi).toHaveBeenCalledWith("/api/runs/scan-1", expect.objectContaining({ method: "DELETE" }));
        expect(element('[data-run-id="scan-1"]').textContent).toContain("AAPL.US Scan");
        expect(element("#toast-message").textContent).toBe("Delete failed: busy");
    });

    it("removes a run after confirmation and API success", async () => {
        runs = [scan];
        routes.set("DELETE /api/runs/scan-1", { ok: true });
        await renderApp();
        await (window as Window & { deleteRun: (id: string) => Promise<void> }).deleteRun("scan-1");
        expect(fetchApi).toHaveBeenCalledWith("/api/runs/scan-1", expect.objectContaining({ method: "DELETE" }));
        expect(document.querySelector('[data-run-id="scan-1"]')).toBeNull();
        expect(element("#toast-message").textContent).toBe("Run deleted");
    });
});

it("saves settings using the form and keeps the token field empty", async () => {
    routes.set("GET /api/config", { raw: { web: { port: 8080 } }, tushare: { tokenConfigured: true } });
    routes.set("PUT /api/config", { success: true });
    await renderApp();
    expect(element<HTMLInputElement>("#cfg-tushare-token").value).toBe("");
    edit("#cfg-web-port", "8084");
    element("#btn-save-settings").click();
    await vi.advanceTimersByTimeAsync(0);
    const saved = fetchApi.mock.calls.find(([url, options]) => url === "/api/config" && options.method === "PUT");
    expect(JSON.parse(saved![1].body).raw.web.port).toBe(8084);
    expect(JSON.parse(saved![1].body).raw.tushare?.token).toBeFalsy();
});

it("uses real SSE progress and refreshes the disk log on completion", async () => {
    let stream: TestStream;
    class TestStream extends EventTarget {
        close = vi.fn();

        constructor(readonly endpoint: string) {
            super();
            stream = this;
        }
    }
    vi.stubGlobal("EventSource", TestStream);
    runs = [{ ...scan, status: "running" }];
    routes.set("GET /api/runs/scan-1", { run: runs[0] });
    const logEndpoint = "GET /api/runs/scan-1/logs?tail=500";
    routes.set(logEndpoint, { exists: true, content: "Real file: scan started" });
    await renderApp();
    element('[data-run-id="scan-1"]').click();
    await vi.advanceTimersByTimeAsync(0);
    expect(stream!.endpoint).toBe("/api/runs/scan-1/logs:sse");

    stream!.dispatchEvent(new MessageEvent("progress", {
        data: JSON.stringify({ percentage: 50, current: 1, total: 2 }),
    }));
    expect(element("#run-progress-text").textContent).toBe("50% (1/2)");
    expect(element("#run-progress-bar").style.width).toBe("50%");
    expect(element("#run-log-container").textContent).toBe("Real file: scan started");

    runs = [scan];
    routes.set("GET /api/runs/scan-1", { run: scan });
    routes.set(logEndpoint, { exists: true, content: "Real file: scan completed" });
    stream!.dispatchEvent(new MessageEvent("status", { data: JSON.stringify({ status: "completed" }) }));
    await vi.advanceTimersByTimeAsync(0);
    expect(stream!.close).toHaveBeenCalledOnce();
    expect(element("#runtab-config").textContent).toContain("completed");
    expect(element("#run-log-container").textContent).toBe("Real file: scan completed");
});

it("reports errors from opening the run folder", async () => {
    routes.set("POST /api/runs/scan-1/open-folder", { ok: false, message: "Folder is missing" });
    await renderApp();
    await (window as Window & { openFolder: (id: string) => Promise<void> }).openFolder("scan-1");
    expect(fetchApi).toHaveBeenCalledWith("/api/runs/scan-1/open-folder", expect.objectContaining({ method: "POST" }));
    expect(element("#toast-message").textContent).toBe("Folder is missing");
});

describe("Library strategy research notes drawer", () => {
    it("renders todo badges on strategy cards, toggles checkboxes and saves edited notes", async () => {
        const strategyInfo = {
            id: "daily_bull_oversold_macd_atr_cn",
            name: "DailyBullishOversoldMacdAtrCnBuy",
            type: "buy",
            description: "CN oversold strategy",
            min_lookback_days: 114,
            required_indicators: ["DualLine", "KDJ", "MACD", "MACDATR", "Distribution"],
            has_notes: true,
            open_todo_count: 1,
            done_todo_count: 1,
            notes_updated_at: "2026-12-10T07:00:00Z",
        };
        let savedMarkdown = "# Notes\n\n## 待优化目标\n- [ ] 双线斜率过滤\n- [x] 出货冷却期\n";
        routes.set("GET /api/library/strategies", { strategies: [strategyInfo] });
        routes.set("GET /api/library/strategies/daily_bull_oversold_macd_atr_cn/notes", {
            strategy_id: "daily_bull_oversold_macd_atr_cn",
            strategy_name: "DailyBullishOversoldMacdAtrCnBuy",
            content: savedMarkdown,
            has_notes: true,
            open_todo_count: 1,
            done_todo_count: 1,
            updated_at: "2026-12-10T07:00:00Z",
            path: "docs/strategy_notes/daily_bull_oversold_macd_atr_cn.md",
        });

        await renderApp();

        const notesBtn = element<HTMLButtonElement>('[data-strategy-id="daily_bull_oversold_macd_atr_cn"]');
        expect(notesBtn.textContent).toContain("1 待优化");

        notesBtn.click();
        await vi.advanceTimersByTimeAsync(0);

        expect(element("#modal-strategy-notes").classList.contains("hidden")).toBe(false);
        expect(element("#strategy-notes-preview").textContent).toContain("双线斜率过滤");

        // Toggle checkbox directly in preview mode -> triggers immediate PUT
        routes.set(
            "PUT /api/library/strategies/daily_bull_oversold_macd_atr_cn/notes",
            {
                success: true,
                strategy_id: "daily_bull_oversold_macd_atr_cn",
                strategy_name: "DailyBullishOversoldMacdAtrCnBuy",
                content: "# Notes\n\n## 待优化目标\n- [x] 双线斜率过滤\n- [x] 出货冷却期\n",
                has_notes: true,
                open_todo_count: 0,
                done_todo_count: 2,
                updated_at: "2026-12-10T07:05:00Z",
                path: "docs/strategy_notes/daily_bull_oversold_macd_atr_cn.md",
            }
        );

        const firstCheckbox = element<HTMLInputElement>('#strategy-notes-preview input[data-task-index="0"]');
        firstCheckbox.checked = true;
        firstCheckbox.dispatchEvent(new Event("change", { bubbles: true }));
        await vi.advanceTimersByTimeAsync(0);

        const putCall = fetchApi.mock.calls.find(
            ([url, options]) =>
                url === "/api/library/strategies/daily_bull_oversold_macd_atr_cn/notes"
                && options?.method === "PUT"
        );
        expect(putCall).toBeTruthy();
        expect(JSON.parse(putCall![1].body).content).toContain("- [x] 双线斜率过滤");
        expect(element('[data-strategy-id="daily_bull_oversold_macd_atr_cn"]').textContent).toContain("已完成 2 项");
    });

    it("supports creating notes from template in edit/split mode and saving", async () => {
        routes.set("GET /api/library/strategies", {
            strategies: [
                {
                    id: "daily_bull_oversold",
                    name: "DailyBullishOversoldBuy",
                    type: "buy",
                    description: "Base oversold strategy",
                    min_lookback_days: 114,
                    required_indicators: ["DualLine", "KDJ"],
                    has_notes: false,
                    open_todo_count: 0,
                    done_todo_count: 0,
                    notes_updated_at: null,
                },
            ],
        });
        routes.set("GET /api/library/strategies/daily_bull_oversold/notes", {
            strategy_id: "daily_bull_oversold",
            strategy_name: "DailyBullishOversoldBuy",
            content: "",
            has_notes: false,
            open_todo_count: 0,
            done_todo_count: 0,
            updated_at: null,
            path: "docs/strategy_notes/daily_bull_oversold.md",
        });

        await renderApp();
        element<HTMLButtonElement>('[data-strategy-id="daily_bull_oversold"]').click();
        await vi.advanceTimersByTimeAsync(0);

        expect(element("#strategy-notes-empty").classList.contains("hidden")).toBe(false);
        element("#btn-notes-empty-template").click();
        expect(element("#strategy-notes-empty").classList.contains("hidden")).toBe(true);
        const textarea = element<HTMLTextAreaElement>("#strategy-notes-textarea");
        expect(textarea.value).toContain("DailyBullishOversoldBuy 研发笔记");

        routes.set("PUT /api/library/strategies/daily_bull_oversold/notes", {
            success: true,
            strategy_id: "daily_bull_oversold",
            strategy_name: "DailyBullishOversoldBuy",
            content: textarea.value,
            has_notes: true,
            open_todo_count: 2,
            done_todo_count: 0,
            updated_at: "2026-12-10T07:10:00Z",
            path: "docs/strategy_notes/daily_bull_oversold.md",
        });

        element("#btn-save-strategy-notes").click();
        await vi.advanceTimersByTimeAsync(0);
        expect(element("#toast-message").textContent).toBe("研发笔记已保存");
        expect(element('[data-strategy-id="daily_bull_oversold"]').textContent).toContain("2 待优化");
    });
});

describe("New Run Watchlist strategy selection", () => {
    it("leaves all strategies unchecked by default and supports clear button", async () => {
        routes.set("GET /api/strategies", {
            strategies: [
                { id: "daily_bull_oversold", name: "DailyBullishOversoldBuy", type: "buy" },
                { id: "daily_bull_oversold_macd_atr_cn", name: "DailyBullishOversoldMacdAtrCnBuy", type: "buy" },
                { id: "kdj_dead_cross", name: "KDJDeadCrossSell", type: "sell" },
            ],
        });
        routes.set("GET /api/watchlists", [
            { filename: "cn.yaml", name: "CN", itemCount: 5, path: "watchlists/cn.yaml" },
        ]);

        await renderApp();
        element("#btn-new-run").click();
        element('[data-type="watchlist_run"]').click();

        const boxes = Array.from(
            document.querySelectorAll<HTMLInputElement>("#run-strategy-checkboxes input")
        );
        expect(boxes).toHaveLength(3);
        expect(boxes.every(b => !b.checked)).toBe(true);
        expect(element("#run-cli-preview").textContent).not.toContain("--strategies");

        boxes[1].checked = true;
        boxes[1].dispatchEvent(new Event("change", { bubbles: true }));
        expect(element("#run-cli-preview").textContent).toContain(
            "--strategies daily_bull_oversold_macd_atr_cn"
        );

        element("#btn-clear-run-strategies").click();
        expect(boxes.every(b => !b.checked)).toBe(true);
        expect(element("#run-cli-preview").textContent).not.toContain("--strategies");
    });
});

describe("Watchlists grouping, readonly index mode and refresh controls", () => {
    it("groups custom and index watchlists, locks index editing, and supports single/global refresh", async () => {
        const initialLists = [
            {
                filename: "personal.yaml",
                name: "My_Custom",
                itemCount: 1,
                path: "watchlists/personal.yaml",
                kind: "custom",
                readonly: false,
            },
            {
                filename: "hushen_300.yaml",
                name: "沪深300_Components",
                itemCount: 300,
                path: "watchlists/hushen_300.yaml",
                kind: "index",
                readonly: true,
                market: "CN",
                marketLabel: "A股指数",
                updatedAt: "2026-06-01T00:00:00Z",
                scheduleLabel: "每半年调样（6月/12月中旬）",
                nextRebalanceDate: "2026-12-14",
                updateRecommended: true,
                updateReason: "已过 2026-06-15 定期调样生效日，建议更新",
            },
        ];
        routes.set("GET /api/watchlists", initialLists);
        routes.set("GET /api/watchlists/hushen_300.yaml", {
            filename: "hushen_300.yaml",
            name: "沪深300_Components",
            description: "HS 300",
            items: [{ code: "600519.SH", name: "贵州茅台", tags: ["沪深300"] }],
            kind: "index",
            readonly: true,
            market: "CN",
            marketLabel: "A股指数",
            updatedAt: "2026-06-01T00:00:00Z",
            scheduleLabel: "每半年调样（6月/12月中旬）",
            nextRebalanceDate: "2026-12-14",
            updateRecommended: true,
            updateReason: "已过 2026-06-15 定期调样生效日，建议更新",
        });

        await renderApp();

        const sidebarText = element("#watchlist-list").textContent || "";
        expect(sidebarText).toContain("自定义自选 (1)");
        expect(sidebarText).toContain("指数成分股 (1)");
        expect(sidebarText).toContain("建议更新");
        expect(document.querySelector('.wl-delete-btn[data-filename="personal.yaml"]')).not.toBeNull();
        expect(document.querySelector('.wl-delete-btn[data-filename="hushen_300.yaml"]')).toBeNull();

        // Select read-only index watchlist
        element('[data-filename="hushen_300.yaml"]').click();
        await vi.advanceTimersByTimeAsync(0);

        expect(element("#watchlist-kind-badge").textContent).toContain("只读");
        expect(element("#btn-add-stock").classList.contains("hidden")).toBe(true);
        expect(element("#btn-batch-import").classList.contains("hidden")).toBe(true);
        expect(element("#btn-refresh-watchlist").classList.contains("hidden")).toBe(false);
        expect(element("#watchlist-index-banner").textContent).toContain("已过 2026-06-15");
        expect(document.querySelectorAll("#stock-table .delete-stock-btn")).toHaveLength(0);

        // Single index refresh
        routes.set("POST /api/watchlists/hushen_300.yaml/refresh", {
            ok: true,
            filename: "hushen_300.yaml",
            name: "沪深300_Components",
            itemCount: 300,
            addedCount: 2,
            removedCount: 2,
        });
        element("#btn-refresh-watchlist").click();
        await vi.advanceTimersByTimeAsync(0);
        expect(element("#toast-message").textContent).toContain("已更新：共 300 只（+2 / -2）");

        // Global refresh all indices
        routes.set("POST /api/watchlists/refresh-indices", {
            success: true,
            total: 7,
            succeeded: 7,
            failed: 0,
            results: [],
        });
        element("#btn-refresh-all-indices").click();
        await vi.advanceTimersByTimeAsync(0);
        expect(element("#toast-message").textContent).toContain("全部 7 个指数成分股已更新到最新");
    });

    it("loads funnel diagnostics, runs read-only simulation, toggles baseline, and triggers replay", async () => {
        const wlRun = {
            id: "wl-run-1",
            name: "zhongzheng_1000 Monitor",
            run_type: "watchlist_run",
            status: "completed",
            created_at: "2026-12-10T09:53:47Z",
            signal_count: 0,
            config: {
                watchlist: "watchlists/zhongzheng_1000.yaml",
                strategies: ["daily_bull_oversold_macd_atr_cn"],
            },
        };
        const replayRun = {
            ...wlRun,
            id: "wl-run-2",
            name: "zhongzheng_1000 Monitor (replay)",
            signal_count: 3,
            config: {
                ...wlRun.config,
                replayed_from: "wl-run-1",
                indicator_overrides: { MACDATR: { threshold_k: 0.3 } },
            },
        };
        runs = [wlRun];
        routes.set("GET /api/library/strategies", {
            strategies: [
                {
                    id: "daily_bull_oversold_macd_atr_cn",
                    name: "DailyBullishOversoldMacdAtrCN",
                    type: "buy",
                    description: "",
                    min_lookback_days: 120,
                    required_indicators: ["DualLine", "KDJ", "MACD", "MACDATR", "DualLineTrend", "Distribution"],
                },
            ],
        });
        routes.set("GET /api/runs/wl-run-1", { run: wlRun });
        routes.set("GET /api/runs/wl-run-1/logs?tail=500", { exists: true, content: "[Funnel] ..." });
        routes.set("GET /api/runs/wl-run-1/files", { files: [] });
        routes.set("GET /api/runs/wl-run-1/report", { report: "# Report" });
        routes.set("GET /api/runs/wl-run-1/diagnostics", {
            supported: true,
            source_run_id: "wl-run-1",
            run_type: "watchlist_run",
            task_name: "web-中证1000_Components",
            available_tasks: ["web-中证1000_Components"],
            as_of: "2026-12-10T09:53:47Z",
            adjust: "qfq",
            strategies: ["daily_bull_oversold_macd_atr_cn"],
            indicator_params: {
                MACDATR: { atr_period: 14, threshold_k: 0.5 },
            },
            summary: { signal: 0, analyzed: 978, total: 1000 },
            diagnostics: [
                {
                    strategy: "DailyBullishOversoldMacdAtrCN",
                    strategy_id: "daily_bull_oversold_macd_atr_cn",
                    signal_type: "buy",
                    analyzed: 978,
                    matched: 0,
                    steps: [
                        {
                            id: "macd_atr_deep",
                            label: "MACDATR 深度负动量",
                            sequential_passed: 0,
                            sequential_dropped: 6,
                            independent_passed: 1,
                            independent_rate: 0.001,
                            leave_one_out_signals: 5,
                            leave_one_out_gain: 5,
                        },
                    ],
                    near_misses: [
                        {
                            code: "301101.SZ",
                            name: "明月镜片",
                            failed_step_id: "macd_atr_deep",
                            failed_step_label: "MACDATR 深度负动量",
                            failed_detail: "MACD/ATR=-0.362",
                        },
                    ],
                    near_miss_total: 1,
                },
            ],
        });
        routes.set("POST /api/runs/wl-run-1/simulate", {
            ok: true,
            source_run_id: "wl-run-1",
            task_name: "web-中证1000_Components",
            available_tasks: ["web-中证1000_Components"],
            as_of: "2026-12-10T09:53:47Z",
            adjust: "qfq",
            baseline: {
                strategies: ["daily_bull_oversold_macd_atr_cn"],
                indicator_params: { MACDATR: { atr_period: 14, threshold_k: 0.5 } },
                signal_count: 0,
                analyzed: 978,
                total: 1000,
                diagnostics: [],
            },
            simulated: {
                strategies: ["daily_bull_oversold_macd_atr_cn"],
                indicator_params: { MACDATR: { atr_period: 14, threshold_k: 0.3 } },
                changed_params: { MACDATR: { threshold_k: { from: 0.5, to: 0.3 } } },
                signal_count: 1,
                buy_signal_count: 1,
                sell_signal_count: 0,
                summary: { signal: 1, analyzed: 978, total: 1000 },
                diagnostics: [
                    {
                        strategy: "DailyBullishOversoldMacdAtrCN",
                        strategy_id: "daily_bull_oversold_macd_atr_cn",
                        signal_type: "buy",
                        analyzed: 978,
                        matched: 1,
                        steps: [
                            {
                                id: "macd_atr_deep",
                                label: "MACDATR 深度负动量",
                                sequential_passed: 1,
                                sequential_dropped: 5,
                                independent_passed: 13,
                                independent_rate: 0.013,
                                leave_one_out_signals: 5,
                                leave_one_out_gain: 4,
                            },
                        ],
                        near_misses: [],
                        near_miss_total: 0,
                    },
                ],
                signals: [
                    {
                        code: "301101.SZ",
                        name: "明月镜片",
                        price: 42.5,
                        matched_buy_strategies: ["DailyBullishOversoldMacdAtrCN"],
                        matched_sell_strategies: [],
                        reasons: ["Oversold J=-0.7"],
                    },
                ],
                duration_ms: 420,
            },
        });
        routes.set("POST /api/runs/wl-run-1/replay", {
            ok: true,
            run_id: "wl-run-2",
            replayed_from: "wl-run-1",
            status: "active",
        });
        routes.set("GET /api/runs/wl-run-2", { run: replayRun });
        routes.set("GET /api/runs/wl-run-2/logs?tail=500", { exists: false, content: "" });
        routes.set("GET /api/runs/wl-run-2/files", { files: [] });
        routes.set("GET /api/runs/wl-run-2/report", { report: "# Replayed" });

        await renderApp();

        // Diagnostics is NOT fetched when viewing Config tab
        element('[data-run-id="wl-run-1"]').click();
        await vi.advanceTimersByTimeAsync(0);
        expect(fetchApi.mock.calls.some(([url]) => String(url).includes("/diagnostics"))).toBe(false);
        expect(element("#run-subtab-diagnostics").classList.contains("hidden")).toBe(false);

        // Switch to Funnel & Simulate tab
        element("#run-subtab-diagnostics").click();
        await vi.advanceTimersByTimeAsync(0);
        expect(element("#runtab-diagnostics").textContent).toContain("MACDATR 深度负动量");
        expect(element("#runtab-diagnostics").textContent).toContain("明月镜片");

        // Edit MACDATR.threshold_k and run read-only simulation
        const kInput = element<HTMLInputElement>('.sim-param-input[data-ind="MACDATR"][data-param="threshold_k"]');
        kInput.value = "0.3";
        kInput.dispatchEvent(new Event("input", { bubbles: true }));
        element("#btn-run-simulate").click();
        await vi.advanceTimersByTimeAsync(0);

        expect(element("#runtab-diagnostics").textContent).toContain("只读试算预览（未修改原 Run）");
        expect(element("#runtab-diagnostics").textContent).toContain("0 → 1 (+1)");
        expect(element("#runtab-diagnostics").textContent).toContain("试算命中股票 (1)");
        expect(element(".sim-trial-chip").textContent).toContain("试算 #1");

        // Toggle back to original result view
        element("#btn-view-baseline").click();
        expect(element("#runtab-diagnostics").textContent).toContain("原始运行结果");

        // Trigger Replay to create a new run
        runs = [replayRun, wlRun];
        element("#btn-replay-run").click();
        await vi.advanceTimersByTimeAsync(0);
        const replayCall = fetchApi.mock.calls.find(([url, opts]) => url === "/api/runs/wl-run-1/replay" && opts?.method === "POST");
        expect(replayCall).toBeTruthy();
        expect(JSON.parse(replayCall![1].body)).toMatchObject({
            strategies: ["daily_bull_oversold_macd_atr_cn"],
            indicator_params: { MACDATR: { threshold_k: 0.3 } },
        });
        expect(element("#runtab-config").textContent).toContain("wl-run-1");
    });
});
