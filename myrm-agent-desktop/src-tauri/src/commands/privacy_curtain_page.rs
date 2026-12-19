//! 工位防窥帷幕——看板页面：文案缓存、HTML 模板，以及承载页面的自定义协议。
//!
//! 页面经应用自注册的自定义协议（`myrm-curtain`）提供，而不是 `data:` URL（原因见
//! `utils::protocol_page`）：页内的 `curtain_report_physical_input` 只有在 Local 来源下才被
//! `capabilities/curtain.json` 放行，`data:` 页的输入上报会被拒，帷幕将失去"交互即回锁"。
//!
//! [INPUT]
//! - 前端经 `set_texts` 注入的看板文案（POS: 按当前 locale 缓存，Rust 侧仅存默认英文兜底）
//! - commands::privacy_curtain_state（POS: 状态桥；页面据其中的回锁失败记录渲染失败说明）
//! - utils::protocol_page（POS: 自定义协议页面共用的入口 URL / HTML 转义 / 不缓存响应）
//!
//! [OUTPUT]
//! - CurtainTexts / set_texts: 看板四段文案及其缓存
//! - SCHEME / url / response: 自定义协议名、页面入口 URL、协议响应（app/chain.rs 注册协议，privacy_curtain.rs 建窗）
//! - relock_notice_script: 把回锁失败状态同步到已显示页面的脚本（privacy_curtain.rs 对全部帷幕窗求值）
//!
//! [POS]
//! 帷幕"显示什么"的唯一来源；窗口生命周期与 IPC 命令在 `privacy_curtain.rs`。
//! 页面在每次协议请求时按最新文案与状态桥渲染，watcher 自动拉起时无前端调用方在场也能展示用户语言。
//! 回锁失败期间「任何操作将立即锁定」不成立：页面根节点带 `relock-failed` 类，提示行让位给失败说明；
//! 页面渲染与 `relock_notice_script` 共用这一个类名。

use std::sync::Mutex;

use tauri::http::Response;
use tauri::{AppHandle, Runtime};

use crate::commands::privacy_curtain_state::{try_read_state, CurtainState};
use crate::utils::protocol_page::{html_escape, html_response, page_url};

/// 自定义协议名；`app/chain.rs` 注册协议与本模块 `url` 共用同一常量。
pub(crate) const SCHEME: &str = "myrm-curtain";

/// 页面根节点上标记「最近一次回锁失败」的类：样式据此二选一显示提示与失败说明。
const RELOCK_FAILED_CLASS: &str = "relock-failed";

/// 看板四段文案（由前端按当前 locale 注入缓存，Rust 侧仅存默认英文兜底）。
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CurtainTexts {
    pub primary: String,
    pub sub: String,
    pub hint: String,
    /// 回锁失败期间取代 `hint` 的失败说明。页面对路过者可见，故不含错误码与系统文本，细节在设置页。
    pub relock_failed: String,
}

fn default_texts() -> CurtainTexts {
    CurtainTexts {
        primary: "AI is working — screen protected".to_string(),
        sub: "This workstation is running an automated session. Content stays hidden until the owner returns.".to_string(),
        hint: "Any interaction locks this screen instantly".to_string(),
        relock_failed: "Couldn't lock this screen — see Myrm settings for details".to_string(),
    }
}

static CACHED_TEXTS: Mutex<Option<CurtainTexts>> = Mutex::new(None);

fn current_texts() -> CurtainTexts {
    CACHED_TEXTS
        .lock()
        .ok()
        .and_then(|guard| guard.clone())
        .unwrap_or_else(default_texts)
}

/// 前端按当前 locale 注入看板文案（watcher 自动拉起时无前端调用方在场，靠此缓存）。
pub(crate) fn set_texts(texts: CurtainTexts) {
    if let Ok(mut guard) = CACHED_TEXTS.lock() {
        *guard = Some(texts);
    }
}

// ── 看板 HTML ──────────────────────────────────────────────────────

fn curtain_html(texts: &CurtainTexts, relock_failed: bool) -> String {
    let root_class = if relock_failed {
        format!(r#" class="{RELOCK_FAILED_CLASS}""#)
    } else {
        String::new()
    };
    format!(
        r#"<!DOCTYPE html>
<html{root_class}>
<head>
  <meta charset="utf-8" />
  <style>
    html, body {{ margin: 0; width: 100%; height: 100%; background: #000; overflow: hidden; }}
    .wrap {{
      position: fixed; inset: 0; display: flex; flex-direction: column;
      align-items: center; justify-content: center; gap: 18px;
      font-family: -apple-system, "SF Pro Display", system-ui, sans-serif;
      color: #e5e7eb; user-select: none; cursor: default;
    }}
    .brand {{ font-size: 15px; letter-spacing: 0.35em; color: #6b7280; text-transform: uppercase; }}
    .dot {{ width: 10px; height: 10px; border-radius: 50%; background: #10b981;
           animation: pulse 2.4s ease-in-out infinite; }}
    .primary {{ font-size: 28px; font-weight: 600; color: #f9fafb; text-align: center; padding: 0 24px; }}
    .sub {{ font-size: 15px; color: #9ca3af; max-width: 560px; text-align: center;
           line-height: 1.6; padding: 0 24px; }}
    .hint {{ margin-top: 26px; font-size: 12px; color: #4b5563; border: 1px solid #1f2937;
            border-radius: 999px; padding: 8px 18px; letter-spacing: 0.02em; }}
    .notice {{ display: none; margin-top: 26px; max-width: 560px; font-size: 12px; text-align: center;
              color: #fbbf24; border: 1px solid #78350f; border-radius: 999px; padding: 8px 18px;
              letter-spacing: 0.02em; }}
    .{RELOCK_FAILED_CLASS} .hint {{ display: none; }}
    .{RELOCK_FAILED_CLASS} .notice {{ display: block; }}
    @keyframes pulse {{ 0%, 100% {{ opacity: 0.35; }} 50% {{ opacity: 1; }} }}
    /* 系统偏好减少动态效果时把动画收到瞬时：帷幕经自定义协议单独成页，宿主样式表的守卫到不了这里。 */
    @media (prefers-reduced-motion: reduce) {{
      *, *::before, *::after {{
        animation-duration: 0.01ms !important;
        animation-iteration-count: 1 !important;
        transition-duration: 0.01ms !important;
      }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="brand">Myrm</div>
    <div class="dot"></div>
    <div class="primary">{}</div>
    <div class="sub">{}</div>
    <div class="hint">{}</div>
    <div class="notice">{}</div>
  </div>
  <script>
    var throttled = 0;
    function report(source) {{
      try {{ window.__TAURI_INTERNALS__.invoke('curtain_report_physical_input', {{ source: source }}); }} catch (e) {{}}
    }}
    ['pointerdown', 'keydown', 'wheel'].forEach(function (ev) {{
      addEventListener(ev, function () {{ report(ev); }}, true);
    }});
    addEventListener('pointermove', function () {{
      var now = Date.now();
      if (now - throttled > 500) {{ throttled = now; report('pointermove'); }}
    }}, true);
  </script>
</body>
</html>"#,
        html_escape(&texts.primary),
        html_escape(&texts.sub),
        html_escape(&texts.hint),
        html_escape(&texts.relock_failed),
    )
}

/// 把回锁失败状态同步到已显示的帷幕页：只切换根节点的类，样式规则在页面里。
/// 之后新建的页面由 `response` 按状态桥渲染，不经这里。
pub(crate) fn relock_notice_script(failed: bool) -> String {
    format!("document.documentElement.classList.toggle('{RELOCK_FAILED_CLASS}', {failed});")
}

// ── 自定义协议 ─────────────────────────────────────────────────────

/// 帷幕窗口的入口 URL。
pub(crate) fn url() -> Result<tauri::Url, String> {
    page_url(SCHEME, &[])
}

/// 自定义协议的响应：按最新文案与状态桥渲染看板页面（文案随语言切换而变，响应不缓存）。
/// 回锁失败期间页面重建（显示器布局变化、手动再拉起）时，据状态桥仍显示失败说明。
pub(crate) fn response<R: Runtime>(app: &AppHandle<R>) -> Response<Vec<u8>> {
    render(is_relock_failed(try_read_state(app).as_ref()))
}

fn render(relock_failed: bool) -> Response<Vec<u8>> {
    html_response(curtain_html(&current_texts(), relock_failed))
}

/// 状态桥里有回锁失败记录即按失败渲染。读不到状态时按常态渲染：下一次回锁结果会经
/// `relock_notice_script` 补上失败态，这里不对读不出来的状态下结论。
fn is_relock_failed(state: Option<&CurtainState>) -> bool {
    state.is_some_and(|state| state.relock_error.is_some())
}

#[cfg(test)]
mod tests {
    use super::{
        curtain_html, default_texts, is_relock_failed, relock_notice_script, render, set_texts,
        url, CurtainTexts, SCHEME,
    };
    use crate::commands::privacy_curtain_state::CurtainState;
    use crate::utils::protocol_page::html_escape;

    #[test]
    fn html_escapes_untrusted_texts() {
        let texts = CurtainTexts {
            primary: "<script>alert(1)</script>".to_string(),
            sub: "a & b".to_string(),
            hint: "\"quoted\"".to_string(),
            relock_failed: "<b>failed</b>".to_string(),
        };
        let html = curtain_html(&texts, false);
        assert!(html.contains("&lt;script&gt;"));
        assert!(html.contains("a &amp; b"));
        assert!(!html.contains("\"quoted\""));
        assert!(html.contains("&lt;b&gt;failed&lt;/b&gt;"));
        assert!(!html.contains("<b>failed</b>"));
    }

    #[test]
    fn default_texts_are_non_empty() {
        let texts = default_texts();
        assert!(!texts.primary.is_empty());
        assert!(!texts.sub.is_empty());
        assert!(!texts.hint.is_empty());
        assert!(!texts.relock_failed.is_empty());
    }

    /// `useCurtainTexts` sends the four texts under these camelCase keys. One renamed or missing key makes
    /// the whole payload fail to deserialize, and the page then keeps its English defaults in every language.
    #[test]
    fn frontend_payload_deserializes_into_the_four_texts() {
        let payload = serde_json::json!({
            "primary": "p",
            "sub": "s",
            "hint": "h",
            "relockFailed": "r",
        });
        let texts: CurtainTexts =
            serde_json::from_value(payload).expect("the hook's payload deserializes");
        assert_eq!(
            [texts.primary, texts.sub, texts.hint, texts.relock_failed],
            ["p", "s", "h", "r"]
        );
    }

    /// Only the failed render marks the root; the stylesheet and both lines are in every page, so
    /// the live toggle needs nothing but the class.
    #[test]
    fn failed_render_marks_the_root_and_normal_render_does_not() {
        let texts = default_texts();
        let failed = curtain_html(&texts, true);
        let normal = curtain_html(&texts, false);
        assert!(failed.contains("<html class=\"relock-failed\">"));
        assert!(normal.contains("<html>"));
        assert!(!normal.contains("class=\"relock-failed\""));
        for html in [&failed, &normal] {
            assert!(html.contains(&format!(
                "<div class=\"hint\">{}</div>",
                html_escape(&texts.hint)
            )));
            assert!(html.contains(&format!(
                "<div class=\"notice\">{}</div>",
                html_escape(&texts.relock_failed)
            )));
        }
    }

    /// While the root carries the class the hint (which would claim an instant lock) is hidden and
    /// the notice is shown; without it the notice stays hidden.
    #[test]
    fn stylesheet_swaps_the_hint_for_the_notice_under_the_class() {
        let html = curtain_html(&default_texts(), false);
        assert!(html.contains(".notice { display: none;"));
        assert!(html.contains(".relock-failed .hint { display: none; }"));
        assert!(html.contains(".relock-failed .notice { display: block; }"));
    }

    /// The live toggle and the server-side render must name the same class.
    #[test]
    fn notice_script_toggles_the_class_the_page_is_rendered_with() {
        assert_eq!(
            relock_notice_script(true),
            "document.documentElement.classList.toggle('relock-failed', true);"
        );
        assert_eq!(
            relock_notice_script(false),
            "document.documentElement.classList.toggle('relock-failed', false);"
        );
    }

    #[test]
    fn page_renders_failed_only_for_a_recorded_failure() {
        let failed = CurtainState {
            active: true,
            relock_error: Some("refused".to_string()),
            ..CurtainState::default()
        };
        let healthy = CurtainState {
            active: true,
            ..CurtainState::default()
        };
        assert!(is_relock_failed(Some(&failed)));
        assert!(!is_relock_failed(Some(&healthy)));
    }

    /// An unreadable bridge is not a failure record: render the normal page and let the next
    /// relock outcome push the failed state.
    #[test]
    fn unreadable_state_renders_the_normal_page() {
        assert!(!is_relock_failed(None));
    }

    #[test]
    fn page_url_targets_the_registered_scheme() {
        let url = url().expect("page url");
        if cfg!(windows) {
            assert_eq!(url.scheme(), "http");
            assert_eq!(url.host_str(), Some("myrm-curtain.localhost"));
        } else {
            assert_eq!(url.scheme(), SCHEME);
            assert_eq!(url.host_str(), Some("localhost"));
        }
    }

    /// 仅本用例触碰进程级文案缓存，其余用例走纯函数，互不干扰。
    #[test]
    fn served_page_reflects_injected_texts() {
        set_texts(CurtainTexts {
            primary: "primary-token".to_string(),
            sub: "sub-token".to_string(),
            hint: "hint-token".to_string(),
            relock_failed: "relock-failed-token".to_string(),
        });
        let body = String::from_utf8(render(true).into_body()).expect("utf-8 body");
        assert!(body.contains("primary-token"));
        assert!(body.contains("sub-token"));
        assert!(body.contains("hint-token"));
        assert!(body.contains("relock-failed-token"));
        assert!(body.contains("<html class=\"relock-failed\">"));
    }

    /// The curtain is its own document served over a custom scheme, so the app's global
    /// stylesheet cannot reach it; the page must carry its own reduced-motion guard.
    #[test]
    fn page_carries_its_own_reduced_motion_guard() {
        let html = curtain_html(&default_texts(), false);
        assert!(html.contains("@media (prefers-reduced-motion: reduce)"));
        assert!(html.contains("animation-iteration-count: 1 !important"));
        assert!(html.contains("transition-duration: 0.01ms !important"));
    }

    /// The guard uses the universal selector so the dot's own animation is covered without
    /// naming it; a rule listing `.dot` would miss any later addition.
    #[test]
    fn reduced_motion_guard_is_universal() {
        let html = curtain_html(&default_texts(), false);
        assert!(html.contains("*, *::before, *::after {"));
    }
}
