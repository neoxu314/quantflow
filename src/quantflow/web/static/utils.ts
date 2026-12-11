/**
 * Pure utility functions for QuantFlow Web UI.
 * These functions have no side effects and are easily testable.
 */

/**
 * Market code suffix mapping.
 * Used to construct full stock codes (e.g., "AAPL" + ".US" = "AAPL.US").
 */
export const MARKET_SUFFIX: Record<string, string> = {
    "US": ".US",
    "HK": ".HK",
    "SH": ".SH",
    "SZ": ".SZ",
    "JP": ".T",
    "KR": ".KS",
};

export function isActiveRunStatus(status: string): boolean {
    return ["queued", "running", "cancelling"].includes(status);
}

/**
 * Settings form field ID to config data path mapping.
 * Used to populate and collect form values from/to nested config object.
 */
export const SETTINGS_FIELD_MAP: Record<string, string> = {
    "cfg-cn-primary": "data.markets.cn.primary",
    "cfg-cn-fallback": "data.markets.cn.fallback",
    "cfg-hk-primary": "data.markets.hk.primary",
    "cfg-hk-fallback": "data.markets.hk.fallback",
    "cfg-us-primary": "data.markets.us.primary",
    "cfg-us-fallback": "data.markets.us.fallback",
    "cfg-jp-primary": "data.markets.jp.primary",
    "cfg-jp-fallback": "data.markets.jp.fallback",
    "cfg-kr-primary": "data.markets.kr.primary",
    "cfg-kr-fallback": "data.markets.kr.fallback",
    "cfg-sector-primary": "data.markets.sector.primary",
    "cfg-adjust": "data.defaults.adjust",
    "cfg-lookback-multiplier": "lookback.calendar_multiplier",
    "cfg-lookback-buffer": "lookback.buffer_days",
    "cfg-yf-chunk": "yfinance.batch.chunk_size",
    "cfg-yf-min": "yfinance.batch.sleep_min",
    "cfg-yf-max": "yfinance.batch.sleep_max",
    "cfg-yq-chunk": "yahooquery.batch.chunk_size",
    "cfg-yq-min": "yahooquery.batch.sleep_min",
    "cfg-yq-max": "yahooquery.batch.sleep_max",
    "cfg-yq-workers": "yahooquery.batch.max_workers",
    "cfg-web-host": "web.host",
    "cfg-web-port": "web.port",
    "cfg-tushare-token": "tushare.token",
    "cfg-log-console-level": "logging.console_level",
    "cfg-log-file-enabled": "logging.file_enabled",
    "cfg-log-file-level": "logging.file_level",
    "cfg-log-format": "logging.format",
};

/**
 * Get a value from a nested object using dot-separated path.
 * 
 * @param obj - The object to retrieve value from
 * @param path - Dot-separated path (e.g., "data.markets.cn.primary")
 * @returns The value at the path, or undefined if path doesn't exist
 * 
 * @example
 * getNestedValue({ a: { b: { c: 1 } } }, "a.b.c") // returns 1
 * getNestedValue({ a: { b: {} } }, "a.b.c") // returns undefined
 * getNestedValue({}, "a.b.c") // returns undefined
 */
export function getNestedValue(obj: Record<string, unknown>, path: string): unknown {
    return path.split(".").reduce<unknown>(
        (o, k) => (o && typeof o === "object" ? (o as Record<string, unknown>)[k] : undefined),
        obj
    );
}

/**
 * Set a value in a nested object using dot-separated path.
 * Creates intermediate objects if they don't exist.
 * 
 * @param obj - The object to modify
 * @param path - Dot-separated path (e.g., "data.markets.cn.primary")
 * @param value - The value to set
 * 
 * @example
 * const obj = {};
 * setNestedValue(obj, "a.b.c", 1);
 * // obj is now { a: { b: { c: 1 } } }
 * 
 * setNestedValue(obj, "a.b.d", 2);
 * // obj is now { a: { b: { c: 1, d: 2 } } }
 */
export function setNestedValue(obj: Record<string, unknown>, path: string, value: unknown): void {
    const parts = path.split(".");
    let current: Record<string, unknown> = obj;
    for (let i = 0; i < parts.length - 1; i++) {
        const key = parts[i];
        if (!(key in current) || typeof current[key] !== "object") {
            current[key] = {};
        }
        current = current[key] as Record<string, unknown>;
    }
    current[parts[parts.length - 1]] = value;
}

/**
 * Format stock code with market suffix.
 * If the code already contains a dot, returns it unchanged.
 * 
 * @param rawCode - The raw stock code (e.g., "AAPL")
 * @param market - The market identifier (e.g., "US")
 * @returns The formatted code (e.g., "AAPL.US")
 * 
 * @example
 * formatStockCode("AAPL", "US") // returns "AAPL.US"
 * formatStockCode("AAPL.US", "US") // returns "AAPL.US" (already formatted)
 * formatStockCode("AAPL", "UNKNOWN") // returns "AAPL" (no suffix for unknown market)
 */
export function formatStockCode(rawCode: string, market: string): string {
    if (rawCode.includes(".")) {
        return rawCode;
    }
    const suffix = MARKET_SUFFIX[market] || "";
    return `${rawCode}${suffix}`;
}


/** Escape plain text before interpolating it into HTML text and attribute values. */
export function escapeHtml(value: unknown): string {
    return String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

const TASK_LINE_RE = /^(\s*[-*]\s+\[)([ xX])(\]\s+.*)$/;

export function mdToHtml(md: string): string {
    let taskIdx = 0;
    let html = escapeHtml(md.replace(/\r\n/g, "\n"))
        .replace(/^### (.+)$/gm, '<h3 class="text-base font-semibold text-gray-900 mt-4 mb-1">$1</h3>')
        .replace(/^## (.+)$/gm, '<h2 class="text-lg font-semibold text-gray-900 mt-5 mb-2 pb-1 border-b border-gray-100">$1</h2>')
        .replace(/^# (.+)$/gm, '<h1 class="text-xl font-bold text-gray-900 mt-6 mb-2">$1</h1>')
        .replace(/^---+\s*$/gm, '<hr class="my-4 border-gray-200">')
        .replace(/^&gt;\s*(.+)$/gm, '<blockquote class="border-l-4 border-blue-200 bg-blue-50/50 pl-3 py-1.5 my-2 text-sm text-gray-700 rounded-r">$1</blockquote>')
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*(.+?)\*/g, "<em>$1</em>")
        .replace(/`([^`]+)`/g, '<code class="bg-gray-100 px-1 rounded text-xs">$1</code>')
        .replace(/^\s*[-*]\s+\[( |x|X)\]\s+(.+?)(?=\n|$)/gm, (_match, mark: string, text: string) => {
            const checked = mark.toLowerCase() === "x";
            const idx = taskIdx++;
            const checkedAttr = checked ? " checked" : "";
            const textCls = checked ? "line-through text-gray-400" : "text-gray-800";
            return `<li class="flex items-start gap-2 my-1.5 list-none text-sm"><input type="checkbox" class="md-task-checkbox mt-0.5 h-4 w-4 rounded border-gray-300 text-blue-600 cursor-pointer flex-shrink-0" data-task-index="${idx}"${checkedAttr}><span class="${textCls}">${text}</span></li>`;
        })
        .replace(/^\*\s+(.+?)(?=\n|$)/gm, '<li class="ml-4 list-disc">$1</li>')
        .replace(/^[-•]\s+(.+?)(?=\n|$)/gm, '<li class="ml-4 list-disc">$1</li>')
        .replace(/^\d+\.\s+(.+?)(?=\n|$)/gm, '<li class="ml-5 list-decimal text-sm text-gray-700 my-0.5">$1</li>');
    html = html.replace(/((?:\|.+\|\n?)+)/g, (match) => {
        const rows = match.trim().split("\n").filter(r => !r.match(/^\|-+[-| ]+$/));
        if (rows.length < 2) return match;
        let t = '<table class="min-w-full divide-y divide-gray-200 text-sm mt-2 mb-4"><tbody>';
        rows.forEach(row => {
            const cells = row.split("|").filter(c => c.trim()).map(c => c.trim());
            t += '<tr class="bg-white">';
            cells.forEach(cell => { t += `<td class="px-4 py-2 border border-gray-200">${cell}</td>`; });
            t += "</tr>";
        });
        return t + "</tbody></table>";
    });
    html = html.replace(/^(?!<\/?[a-zA-Z\/\d])((?!$).+)$/gm, '<p class="text-sm text-gray-700 mb-1">$1</p>');
    return html;
}

export function countMarkdownTasks(md: string): { open: number; done: number } {
    let open = 0;
    let done = 0;
    for (const line of md.replace(/\r\n/g, "\n").split("\n")) {
        const m = line.match(TASK_LINE_RE);
        if (!m) continue;
        if (m[2].toLowerCase() === "x") done += 1;
        else open += 1;
    }
    return { open, done };
}

export function toggleMarkdownTask(md: string, taskIndex: number): string {
    if (taskIndex < 0) return md;
    let current = 0;
    return md
        .replace(/\r\n/g, "\n")
        .split("\n")
        .map(line => {
            const m = line.match(TASK_LINE_RE);
            if (!m) return line;
            if (current === taskIndex) {
                current += 1;
                const nextMark = m[2].toLowerCase() === "x" ? " " : "x";
                return `${m[1]}${nextMark}${m[3]}`;
            }
            current += 1;
            return line;
        })
        .join("\n");
}

export function buildStrategyNotesTemplate(strategyName: string): string {
    return [
        `# ${strategyName} 研发笔记`,
        "",
        "## 待优化目标",
        "- [ ] 记录待验证的改进点与预期效果",
        "- [ ] 补充样本测试与对比回测指标",
        "",
        "## 讨论结论与设计权衡",
        "- 核心逻辑与参数取舍说明",
        "",
        "## 实盘案例与验证记录",
        "- 代表性成功案例 / 误报或漏报案例复盘",
        "",
    ].join("\n");
}

function valuesEqual(a: unknown, b: unknown): boolean {
    if (Array.isArray(a) && Array.isArray(b)) {
        return a.length === b.length && a.every((v, idx) => valuesEqual(v, b[idx]));
    }
    return a === b;
}

export type ParamDiffMap = Record<string, Record<string, { from: unknown; to: unknown }>>;

export function computeParamDiff(
    baseline: Record<string, Record<string, unknown>>,
    draft: Record<string, Record<string, unknown>>
): ParamDiffMap {
    const diff: ParamDiffMap = {};
    for (const [indName, draftParams] of Object.entries(draft || {})) {
        const baseParams = baseline?.[indName] || {};
        const indDiff: Record<string, { from: unknown; to: unknown }> = {};
        for (const [key, newVal] of Object.entries(draftParams || {})) {
            const oldVal = baseParams[key];
            if (!valuesEqual(oldVal, newVal)) {
                indDiff[key] = { from: oldVal, to: newVal };
            }
        }
        if (Object.keys(indDiff).length > 0) {
            diff[indName] = indDiff;
        }
    }
    return diff;
}

export function parseParamInputValue(
    raw: string | boolean,
    templateValue: unknown
): { ok: boolean; value?: unknown; error?: string } {
    if (typeof templateValue === "boolean") {
        if (typeof raw === "boolean") return { ok: true, value: raw };
        const norm = String(raw).trim().toLowerCase();
        if (norm === "true") return { ok: true, value: true };
        if (norm === "false") return { ok: true, value: false };
        return { ok: false, error: "Expected boolean value" };
    }
    if (Array.isArray(templateValue)) {
        const parts = String(raw)
            .split(",")
            .map(s => s.trim())
            .filter(Boolean);
        if (parts.length === 0) {
            return { ok: false, error: "List parameter cannot be empty" };
        }
        const nums: number[] = [];
        for (const p of parts) {
            const n = Number(p);
            if (!Number.isFinite(n)) {
                return { ok: false, error: `Invalid number in list: ${p}` };
            }
            nums.push(n);
        }
        return { ok: true, value: nums };
    }
    const text = String(raw).trim();
    if (!text) {
        return { ok: false, error: "Parameter cannot be empty" };
    }
    const num = Number(text);
    if (!Number.isFinite(num)) {
        return { ok: false, error: `Invalid number: ${text}` };
    }
    return { ok: true, value: num };
}

export function formatDeltaBadge(baseCount: number, simCount: number): string {
    const delta = simCount - baseCount;
    if (delta > 0) return `+${delta}`;
    return String(delta);
}

export function summarizeChangedParams(diff: ParamDiffMap): string[] {
    const chips: string[] = [];
    for (const [indName, params] of Object.entries(diff || {})) {
        for (const [key, change] of Object.entries(params)) {
            const fromStr = Array.isArray(change.from) ? `[${change.from.join(",")}]` : String(change.from ?? "-");
            const toStr = Array.isArray(change.to) ? `[${change.to.join(",")}]` : String(change.to ?? "-");
            chips.push(`${indName}.${key}: ${fromStr} → ${toStr}`);
        }
    }
    return chips;
}
