/**
 * Extension wiki clip REST client (capture → multipart POST → job poll).
 */

import { buildWikiClipPostUrl, wikiHttpBaseFromServerUrl } from "./deep_links.js";
import { resolveClipRejectMessageKey } from "./clip_notify_payload.js";
import { msg } from "../i18n.js";

async function ensureClipContentScript(tabId) {
  await chrome.scripting.executeScript({
    target: { tabId },
    files: ["src/content/clip_image_urls.js", "src/content/clip.js"],
  });
}

export async function pollClipJob(baseUrl, token, jobId) {
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  for (let i = 0; i < 60; i += 1) {
    const resp = await fetch(`${baseUrl.replace(/\/$/, "")}/api/v1/wiki/clip/${jobId}`, { headers });
    if (!resp.ok) throw new Error(msg("errClipStatusFailed", resp.status));
    const data = await resp.json();
    if (data.state === "succeeded") return data;
    if (data.state === "failed") {
      // A clip the server judged not worth keeping is an outcome, not a transport failure: the caller shows its copy.
      if (data.rejected_reason) return data;
      throw new Error(data.error_message || msg("errClipFailed"));
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(msg("errClipTimedOut"));
}

/**
 * @returns {Promise<{ ok: boolean, conflict?: boolean, security_blocked?: boolean, rejected_reason?: string, relative_path?: string, error?: string }>}
 */
export async function submitClipToWiki(tab, mode, clipConfig) {
  const { serverUrl, authToken, clipAgentId } = clipConfig;
  if (!serverUrl) {
    return { ok: false, error: msg("errConfigureServerUrl") };
  }
  try {
    await ensureClipContentScript(tab.id);
    const captured = await chrome.tabs.sendMessage(tab.id, { type: "clip_to_wiki", mode });
    if (!captured?.ok) throw new Error(captured?.error || msg("errCaptureFailed"));
    const payload = captured.payload;
    const form = new FormData();
    form.append("source_url", payload.source_url);
    form.append("title", payload.title);
    form.append("clip_mode", payload.clip_mode);
    form.append("html", payload.html);
    form.append("markdown", payload.markdown || "");
    form.append("folder_path", payload.folder_path || "");
    form.append("queue_compile", payload.queue_compile ? "true" : "false");
    const assetUrls = (payload.assets || []).map((a) => a.source_url);
    form.append("asset_urls", JSON.stringify(assetUrls));
    for (const asset of payload.assets || []) {
      const blob = new Blob([asset.data], { type: asset.content_type });
      form.append("asset_files", blob, "asset.bin");
    }
    const headers = authToken ? { Authorization: `Bearer ${authToken}` } : {};
    const postResp = await fetch(buildWikiClipPostUrl(serverUrl, clipAgentId), {
      method: "POST",
      headers,
      body: form,
    });
    if (!postResp.ok) {
      const text = await postResp.text();
      throw new Error(text || msg("errClipUploadFailed", postResp.status));
    }
    const accepted = await postResp.json();
    const result = await pollClipJob(
      wikiHttpBaseFromServerUrl(serverUrl),
      authToken,
      accepted.job_id,
    );
    if (result.state === "failed") {
      const rejectKey = resolveClipRejectMessageKey(result.rejected_reason);
      return {
        ok: false,
        rejected_reason: result.rejected_reason,
        error: rejectKey ? msg(rejectKey) : result.error_message || msg("errClipFailed"),
      };
    }
    if (result.conflict) {
      return { ok: false, conflict: true, error: msg("errAlreadyClipped") };
    }
    if (result.security_blocked) {
      return { ok: false, security_blocked: true, error: msg("errSecurityBlocked") };
    }
    return { ok: true, relative_path: result.relative_path || "" };
  } catch (err) {
    return { ok: false, error: err?.message || String(err) };
  }
}
