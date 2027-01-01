/**
 * [INPUT] ./chatExport.ts::AgentInfo, ToolCallDetail, ToolSummary, UsageSummary, formatDuration, formatUsd.
 * [OUTPUT] HtmlLabels, esc, getStyles, getSyntaxTheme, getInteractiveJs, getLabels, renderUsageStats, renderToolActivityHtml, renderAgentCard, renderToolCallDetailsHtml.
 * [POS] HTML templates, CSS styles, and browser interactivity scripts for self-contained HTML chat exports.
 */
import {
  formatDuration,
  formatUsd,
  type AgentInfo,
  type ToolCallDetail,
  type ToolSummary,
  type UsageSummary,
} from './chatExport';

const HTML_ESCAPE_MAP: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

export function esc(text: string): string {
  return text.replace(/[&<>"']/g, (ch) => HTML_ESCAPE_MAP[ch] ?? ch);
}

/**
 * The body font size is declared in `rem` on purpose: when an em-chain is rooted in the browser default,
 * Chrome raises relative sizes that fall below its minimum logical font size, which stretches the script
 * sizes inside every formula. A `rem` root counts as an absolute size that adjustment leaves alone, and it
 * still follows the reader's default font size.
 */
export function getStyles(): string {
  return `
:root{--bg:#fff;--fg:#1a1a1a;--card:#f8f9fa;--card-user:#e8f0fe;--border:#e0e0e0;--muted:#666;--accent:#1d4ed8;--on-accent:#fff;--ok:#047857;--danger:#b91c1c;--code-bg:#f5f5f5;--widget-bg:#fafafa;--header-bg:#f0f4f8;--stats-bg:#e8eef6}
[data-theme="dark"]{--bg:#0f0f10;--fg:#e0e0e0;--card:#1a1a1e;--card-user:#1a2333;--border:#2a2a2e;--muted:#999;--accent:#60a5fa;--on-accent:#0f0f10;--ok:#10b981;--danger:#fc8181;--code-bg:#1e1e22;--widget-bg:#16161a;--header-bg:#14141a;--stats-bg:#1a1a22}
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;font-size:1rem;background:var(--bg);color:var(--fg);line-height:1.6;max-width:900px;margin:0 auto;padding:16px}
.export-header{background:var(--header-bg);border:1px solid var(--border);border-radius:12px;padding:20px;margin-bottom:24px}
.export-title{font-size:1.4em;font-weight:700;margin-bottom:4px}
.export-meta{color:var(--muted);font-size:0.85em}
.redacted-notice{margin-top:10px;padding:8px 12px;border-radius:6px;background:rgba(37,99,235,0.08);border:1px solid rgba(37,99,235,0.2);color:var(--accent);font-size:0.82em;font-weight:500}
.stats{display:flex;gap:16px;flex-wrap:wrap;margin-top:12px;padding:12px;background:var(--stats-bg);border-radius:8px;font-size:0.85em}
.stat-item{display:flex;gap:4px}.stat-label{color:var(--muted)}.stat-value{font-weight:600}
.theme-toggle{float:right;background:var(--card);border:1px solid var(--border);border-radius:6px;padding:4px 10px;cursor:pointer;color:var(--fg);font-size:0.8em;font-weight:500}
.message{padding:16px;border:1px solid var(--border);border-radius:10px;margin-bottom:12px}
.message.user{background:var(--card-user)}.message.assistant{background:var(--card)}
.msg-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;font-size:0.85em}
.role{font-weight:700;color:var(--accent)}.timestamp{color:var(--muted)}
.msg-body{overflow-wrap:break-word}
.msg-body p{margin:0.5em 0}.msg-body ul,.msg-body ol{padding-left:1.5em;margin:0.5em 0}
.msg-body table{border-collapse:collapse;width:100%;margin:0.5em 0}
.msg-body th,.msg-body td{border:1px solid var(--border);padding:6px 10px;text-align:left}
.msg-body th{background:var(--stats-bg);font-weight:600}
.msg-body blockquote{border-left:3px solid var(--accent);padding-left:12px;color:var(--muted);margin:0.5em 0}
.msg-body a{color:var(--accent);text-decoration:none}.msg-body a:hover{text-decoration:underline}
.msg-body img{max-width:100%;border-radius:8px;margin:0.5em 0}
.code-block{position:relative;margin:0.8em 0;border-radius:8px;overflow:hidden;background:var(--code-bg);border:1px solid var(--border)}
.code-header{display:flex;justify-content:space-between;align-items:center;padding:6px 12px;background:rgba(0,0,0,0.03);border-bottom:1px solid var(--border);font-size:0.75em}
[data-theme="dark"] .code-header{background:rgba(255,255,255,0.04)}
.code-lang{color:var(--muted);text-transform:uppercase;font-family:"SF Mono",Menlo,Monaco,"Courier New",monospace;font-weight:600}
.copy-code-btn{background:transparent;border:1px solid var(--border);border-radius:4px;padding:2px 8px;font-size:0.9em;color:var(--muted);cursor:pointer;transition:all 0.15s ease;user-select:none}
.copy-code-btn:hover{color:var(--fg);border-color:var(--muted);background:var(--card)}
.copy-code-btn.copied{color:var(--ok);border-color:var(--ok);font-weight:600}
.code-block pre{margin:0;padding:14px;overflow-x:auto;font-size:0.88em;line-height:1.5}
.code-block code{font-family:"SF Mono",Menlo,Monaco,"Courier New",monospace}
.msg-body code:not(.hljs){background:var(--code-bg);padding:2px 5px;border-radius:4px;font-size:0.9em;font-family:"SF Mono",Menlo,Monaco,"Courier New",monospace}
.widget-container{margin:0.8em 0;border:1px solid var(--border);border-radius:8px;overflow:hidden}
.widget-iframe{width:100%;min-height:200px;max-height:600px;border:none;background:var(--widget-bg)}
.widget-source{padding:4px 10px;font-size:0.75em;color:var(--muted);border-top:1px solid var(--border)}
.widget-source summary{cursor:pointer;padding:4px 0}
.widget-source pre{margin:4px 0;max-height:200px;overflow:auto;font-size:0.85em;background:var(--code-bg);padding:8px;border-radius:4px}
.sources{margin-top:10px;padding:10px;background:var(--stats-bg);border-radius:8px;font-size:0.85em}
.sources-title{font-weight:600;margin-bottom:4px;color:var(--muted)}.sources ul{padding-left:1.2em;margin:0}
.sources li{margin:2px 0}.sources a{color:var(--accent)}
.tool-activity{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:16px;margin-bottom:16px}
.tool-activity-title{font-weight:700;font-size:0.95em;margin-bottom:10px;color:var(--fg)}
.tool-table{width:100%;border-collapse:collapse;font-size:0.85em}
.tool-table th{text-align:left;padding:6px 10px;border-bottom:2px solid var(--border);color:var(--muted);font-weight:600}
.tool-table td{padding:6px 10px;border-bottom:1px solid var(--border)}
.tool-table tr:last-child td{border-bottom:none;font-weight:700}
.tool-table .tool-name{font-family:"SF Mono",Menlo,Monaco,"Courier New",monospace;font-size:0.9em}
.agent-card{display:flex;align-items:center;gap:12px;margin-top:12px;padding:10px 14px;background:var(--stats-bg);border-radius:8px;font-size:0.88em}
.agent-card .agent-name{font-weight:700;color:var(--fg)}.agent-card .agent-model{background:var(--accent);color:var(--on-accent);padding:2px 8px;border-radius:4px;font-size:0.78em;font-weight:600}
.agent-card .agent-desc{color:var(--muted);font-size:0.85em;margin-top:2px}
.tool-details{margin-top:8px;font-size:0.82em}
.tool-details summary{cursor:pointer;color:var(--muted);padding:4px 0;font-weight:600}
.tool-details summary:hover{color:var(--fg)}
.tool-details ul{list-style:none;padding:6px 0 0 12px;margin:0;border-left:2px solid var(--border)}
.tool-details li{padding:3px 0;color:var(--fg);font-family:"SF Mono",Menlo,Monaco,"Courier New",monospace;font-size:0.92em}
.tool-details .tool-dur{color:var(--muted);font-size:0.9em}
.tool-details .tool-fail{color:var(--danger);font-weight:600}
.thinking-block{margin-bottom:10px;padding:8px 12px;background:var(--stats-bg);border:1px solid var(--border);border-radius:8px;font-size:0.85em}
.thinking-block summary{cursor:pointer;font-weight:600;color:var(--muted);user-select:none}
.thinking-block summary:hover{color:var(--fg)}
.thinking-content{margin-top:8px;white-space:pre-wrap;color:var(--fg);font-family:"SF Mono",Menlo,Monaco,"Courier New",monospace;font-size:0.92em;line-height:1.5}
.footer{text-align:center;padding:20px;color:var(--muted);font-size:0.8em;border-top:1px solid var(--border);margin-top:24px}
@media(max-width:640px){body{padding:8px}.export-header{padding:14px}.message{padding:12px}.stats{flex-direction:column;gap:6px}}
@media print{.theme-toggle,.copy-code-btn{display:none!important}.widget-source{display:none}.code-block,pre,.message,.tool-activity{page-break-inside:avoid;break-inside:avoid}body,.export-container,.message{max-width:none;background:#fff!important;color:#0f172a!important;box-shadow:none!important}[data-theme="dark"] body,[data-theme="dark"] .export-container,[data-theme="dark"] .message{background:#fff!important;color:#0f172a!important}}
`;
}

export function getSyntaxTheme(): string {
  return `
.hljs{color:var(--fg);background:transparent}
.token.keyword,.token.atrule,.token.selector-tag,.token.important,.token.boolean{color:#cf222e}
[data-theme="dark"] .token.keyword,[data-theme="dark"] .token.atrule,[data-theme="dark"] .token.selector-tag,[data-theme="dark"] .token.important,[data-theme="dark"] .token.boolean{color:#ff7b72}
.token.string,.token.char,.token.attr-value,.token.regex,.token.variable,.token.url{color:#032f62}
[data-theme="dark"] .token.string,[data-theme="dark"] .token.char,[data-theme="dark"] .token.attr-value,[data-theme="dark"] .token.regex,[data-theme="dark"] .token.variable,[data-theme="dark"] .token.url{color:#a5d6ff}
.token.comment,.token.prolog,.token.doctype,.token.cdata{color:#57606a}
[data-theme="dark"] .token.comment,[data-theme="dark"] .token.prolog,[data-theme="dark"] .token.doctype,[data-theme="dark"] .token.cdata{color:#8b949e}
.token.number,.token.function,.token.class-name,.token.builtin,.token.constant,.token.symbol{color:#005cc5}
[data-theme="dark"] .token.number,[data-theme="dark"] .token.function,[data-theme="dark"] .token.class-name,[data-theme="dark"] .token.builtin,[data-theme="dark"] .token.constant,[data-theme="dark"] .token.symbol{color:#79c0ff}
.token.operator,.token.entity,.token.tag,.token.attr-name,.token.selector{color:#b24400}
[data-theme="dark"] .token.operator,[data-theme="dark"] .token.entity,[data-theme="dark"] .token.tag,[data-theme="dark"] .token.attr-name,[data-theme="dark"] .token.selector{color:#ffa657}
`;
}

export function getInteractiveJs(): string {
  return `
(function(){
  var t=document.getElementById('theme-toggle');
  var root=document.documentElement;
  if(t){
    t.addEventListener('click',function(){
      var d=root.getAttribute('data-theme')==='dark'?'light':'dark';
      root.setAttribute('data-theme',d);
      t.textContent=d==='dark'?'Light':'Dark';
    });
  }
  window.addEventListener('message',function(e){
    if(!e.data||e.data.type!=='wh'||typeof e.data.h!=='number')return;
    document.querySelectorAll('.widget-iframe').forEach(function(f){
      if(f.contentWindow===e.source){
        f.style.height=Math.min(Math.max(e.data.h,100),600)+'px';
      }
    });
  });
  function showCopied(btn){
    var orig=btn.textContent;
    btn.textContent='Copied!';
    btn.classList.add('copied');
    setTimeout(function(){
      btn.textContent=orig;
      btn.classList.remove('copied');
    },1500);
  }
  function fallbackCopy(text,btn){
    try{
      var ta=document.createElement('textarea');
      ta.value=text;
      ta.style.position='fixed';
      ta.style.opacity='0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      showCopied(btn);
    }catch(err){}
  }
  document.addEventListener('click',function(e){
    var target=e.target;
    if(!target||typeof target.closest!=='function')return;
    var btn=target.closest('.copy-code-btn');
    if(!btn)return;
    var block=btn.closest('.code-block');
    if(!block)return;
    var code=block.querySelector('pre code');
    if(!code)return;
    var text=code.innerText||code.textContent||'';
    if(navigator.clipboard&&navigator.clipboard.writeText){
      navigator.clipboard.writeText(text).then(function(){
        showCopied(btn);
      }).catch(function(){
        fallbackCopy(text,btn);
      });
    }else{
      fallbackCopy(text,btn);
    }
  });
})();
`;
}

export interface HtmlLabels {
  msgs: string;
  user: string;
  asst: string;
  tokens: string;
  input: string;
  output: string;
  exported: string;
  toolActivity: string;
  tool: string;
  calls: string;
  duration: string;
  total: string;
  apiCalls: string;
  cost: string;
  thinking: string;
}

export function getLabels(lang: 'en' | 'zh'): HtmlLabels {
  return lang === 'zh'
    ? {
        msgs: '消息',
        user: '用户',
        asst: '助手',
        tokens: 'Tokens',
        input: '输入',
        output: '输出',
        exported: '导出自 Myrm',
        toolActivity: '工具调用',
        tool: '工具',
        calls: '调用次数',
        duration: '耗时',
        total: '总计',
        apiCalls: 'API 调用',
        cost: '费用',
        thinking: '深度思考',
      }
    : {
        msgs: 'Messages',
        user: 'User',
        asst: 'Assistant',
        tokens: 'Tokens',
        input: 'Input',
        output: 'Output',
        exported: 'Exported from Myrm',
        toolActivity: 'Tool Activity',
        tool: 'Tool',
        calls: 'Calls',
        duration: 'Duration',
        total: 'Total',
        apiCalls: 'API Calls',
        cost: 'Cost',
        thinking: 'Thinking',
      };
}

export function renderUsageStats(usage: UsageSummary | null | undefined, labels: HtmlLabels): string {
  if (!usage || (usage.totalCalls === 0 && usage.totalTokens === 0)) {
    return '';
  }
  const parts: string[] = [];
  if (usage.totalCalls > 0) {
    parts.push(
      `<div class="stat-item"><span class="stat-label">${labels.apiCalls}:</span><span class="stat-value">${usage.totalCalls}</span></div>`,
    );
  }
  if (usage.totalUsd > 0) {
    parts.push(
      `<div class="stat-item"><span class="stat-label">${labels.cost}:</span><span class="stat-value">${formatUsd(usage.totalUsd)}</span></div>`,
    );
  }
  return parts.join('\n');
}

export function renderToolActivityHtml(tools: ToolSummary | null | undefined, labels: HtmlLabels): string {
  if (!tools || tools.toolsUsed.length === 0) {
    return '';
  }
  let rows = '';
  for (const t of tools.toolsUsed) {
    rows += `<tr><td class="tool-name">${esc(t.name)}</td><td>${t.count}</td><td>${formatDuration(t.totalMs)}</td></tr>`;
  }
  rows += `<tr><td><strong>${labels.total}</strong></td><td><strong>${tools.totalToolCalls}</strong></td><td><strong>${formatDuration(tools.totalDurationMs)}</strong></td></tr>`;

  return `<div class="tool-activity">
<div class="tool-activity-title">${labels.toolActivity}</div>
<table class="tool-table">
<thead><tr><th>${labels.tool}</th><th>${labels.calls}</th><th>${labels.duration}</th></tr></thead>
<tbody>${rows}</tbody>
</table>
</div>`;
}

export function renderAgentCard(agent: AgentInfo | null | undefined, _labels: HtmlLabels): string {
  if (!agent) {
    return '';
  }
  const modelBadge = agent.model ? `<span class="agent-model">${esc(agent.model)}</span>` : '';
  const desc = agent.description ? `<div class="agent-desc">${esc(agent.description)}</div>` : '';
  return `<div class="agent-card">
<div><span class="agent-name">${esc(agent.name)}</span> ${modelBadge}${desc}</div>
</div>`;
}

export function renderToolCallDetailsHtml(
  details: ToolCallDetail[] | null | undefined,
  turnIndex: number,
  labels: HtmlLabels,
): string {
  if (!details || details.length === 0) {
    return '';
  }
  const turnCalls = details.filter((d) => d.turnIndex === turnIndex);
  if (turnCalls.length === 0) {
    return '';
  }

  const totalMs = turnCalls.reduce((sum, d) => sum + (d.durationMs ?? 0), 0);
  let items = '';
  for (const tc of turnCalls) {
    const dur = tc.durationMs !== null ? ` <span class="tool-dur">${formatDuration(tc.durationMs)}</span>` : '';
    const args = tc.argsSummary ? `(${esc(tc.argsSummary)})` : '';
    const mark = tc.success === false ? '<span class="tool-fail">&#x2717;</span> ' : '';
    items += `<li>${mark}${esc(tc.name)}${args}${dur}</li>`;
  }

  return `<details class="tool-details">
<summary>${turnCalls.length} ${labels.toolActivity} (${formatDuration(totalMs)})</summary>
<ul>${items}</ul>
</details>`;
}
