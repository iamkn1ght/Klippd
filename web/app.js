/* Klippd web app. No build step: plain modules, hash routing, real API calls. */

const API_BASE = String(window.KLIPPD_CONFIG?.apiBaseUrl || "").replace(/\/+$/, "");
const API = API_BASE ? `${API_BASE}/api/v1` : "/api/v1";
const app = document.getElementById("app");
const toastBox = document.getElementById("toasts");
const modal = document.getElementById("modal");
const modalBody = document.getElementById("modal-body");

const state = {
  token: localStorage.getItem("klippd.token") || "",
  me: null,
  workspaceId: localStorage.getItem("klippd.workspace") || "",
  role: "viewer",
  workspaces: [],
  platforms: [],
  connections: [],
  poll: null,
  lowData: localStorage.getItem("klippd.lowData") === "1",
};

/* --------------------------------------------------------------- helpers */
const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function toast(message, kind = "") {
  const node = document.createElement("div");
  node.className = `toast ${kind}`;
  node.textContent = message;
  toastBox.appendChild(node);
  setTimeout(() => node.remove(), kind === "err" ? 7000 : 4000);
}

function fmtDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function fmtDuration(ms) {
  if (ms == null) return "—";
  const total = Math.round(ms / 1000);
  const minutes = Math.floor(total / 60);
  const seconds = String(total % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

function fmtNumber(value) {
  if (value == null) return null;
  return new Intl.NumberFormat().format(value);
}

function badge(status) {
  const map = {
    approved: "ok", published: "ok", succeeded: "ok", ready: "ok", completed: "ok", paid: "ok",
    accepted: "ok", connected: "ok", queued: "live", scheduled: "live", publishing: "live",
    actioned: "ok", in_review: "warn", running: "live", submitting: "live", submitted: "live", importing: "live", analysing: "live",
    generating_clips: "live", processing: "warn", awaiting_platform_action: "warn",
    retrying: "warn", ready_for_review: "warn", partially_approved: "warn",
    outcome_unknown: "warn", failed: "bad", publish_failed: "bad", rejected: "bad",
    needs_reauthorization: "bad", disconnected: "bad", cancelled: "bad",
  };
  return `<span class="badge ${map[status] || ""}">${esc(String(status).replaceAll("_", " "))}</span>`;
}

const WAKE_NOTICE_AFTER_MS = 4000;
const API_TIMEOUT_MS = 180000;
let activeSlowRequests = 0;

function setWakeNotice(visible) {
  const notice = document.getElementById("wake-notice");
  if (notice) notice.hidden = !visible;
}

async function fetchWithWake(target, init = {}) {
  activeSlowRequests += 1;
  const noticeTimer = setTimeout(() => setWakeNotice(true), WAKE_NOTICE_AFTER_MS);
  const controller = new AbortController();
  const timeoutTimer = setTimeout(() => controller.abort(), API_TIMEOUT_MS);
  try {
    return await fetch(target, { ...init, signal: controller.signal });
  } catch (error) {
    if (error?.name === "AbortError") {
      const slow = new Error("The server is waking up or taking too long. Wait a minute and try again.");
      slow.code = "server_slow";
      throw slow;
    }
    if (error instanceof TypeError) {
      const unreachable = new Error("The server is waking up or cannot be reached. Wait a minute and try again.");
      unreachable.code = "server_unreachable";
      throw unreachable;
    }
    throw error;
  } finally {
    clearTimeout(noticeTimer);
    clearTimeout(timeoutTimer);
    activeSlowRequests = Math.max(0, activeSlowRequests - 1);
    if (activeSlowRequests === 0) setWakeNotice(false);
  }
}

async function api(path, options = {}) {
  const { method = "GET", body, headers = {}, raw = false } = options;
  const target = path.startsWith("http") || path.startsWith("/api/") ? path : API + path;
  const init = { method, headers: { ...headers } };
  if (state.token) init.headers.Authorization = `Bearer ${state.token}`;
  if (body !== undefined && !raw) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const response = await fetchWithWake(target, init);
  if (response.status === 401) {
    signOut(false);
    throw new Error("Your session ended. Sign in again.");
  }
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!response.ok) {
    const message = data?.error?.message || `Request failed (${response.status}).`;
    const error = new Error(message);
    error.code = data?.error?.code;
    throw error;
  }
  return data;
}

async function download(path, filename) {
  const response = await fetchWithWake(API + path, { headers: { Authorization: `Bearer ${state.token}` } });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    toast(payload?.error?.message || "The download failed.", "err");
    return;
  }
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  URL.revokeObjectURL(link.href);
}

function openModal(html) {
  modalBody.innerHTML = html;
  modal.hidden = false;
}
function closeModal() {
  modal.hidden = true;
  modalBody.innerHTML = "";
  modal.dispatchEvent(new Event("klippd:modal-closed"));
}
modal.addEventListener("click", (event) => { if (event.target === modal) closeModal(); });

function applyLowData() {
  document.body.classList.toggle("low-data", Boolean(state.lowData));
}

async function copyText(value, okMessage = "Caption copied.") {
  const text = String(value || "");
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    toast(okMessage, "ok");
  } catch (_) {
    toast("Could not copy the caption. Select the text and copy it by hand.", "err");
  }
}

async function exportClipAsset(assetId, filename) {
  try {
    const result = await api(`/assets/${assetId}/download-url`);
    const link = document.createElement("a");
    link.href = result.url;
    link.download = filename || "klippd-clip.mp4";
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
    toast("Clip download started.", "ok");
    void maybePromptReview();
  } catch (error) {
    toast(error.message, "err");
  }
}

/* --------------------------------------------------------------- reviews */
function reviewFormMarkup(existing) {
  const r = existing || {};
  return `
    <form id="review-form" class="stack review-form">
      <div class="field"><label for="rv-name">Name to show</label><input class="input" id="rv-name" maxlength="80" required value="${esc(r.name || state.me?.display_name || "")}" /></div>
      <div class="field"><label for="rv-descriptor">Descriptor <span class="hint">(optional, for example "Campaign clipper, Nairobi")</span></label><input class="input" id="rv-descriptor" maxlength="120" value="${esc(r.descriptor || "")}" /></div>
      <div class="field"><label for="rv-rating">Rating <span class="hint">(optional)</span></label>
        <select class="input" id="rv-rating">
          <option value="">No rating</option>
          ${[5, 4, 3, 2, 1].map((n) => `<option value="${n}" ${Number(r.rating) === n ? "selected" : ""}>${n} of 5</option>`).join("")}
        </select>
      </div>
      <div class="field"><label for="rv-text">Your review</label><textarea class="input" id="rv-text" rows="4" minlength="10" maxlength="1500" required>${esc(r.text || "")}</textarea></div>
      <label class="check"><input type="checkbox" id="rv-publish" ${r.consent_publish ? "checked" : ""} /> <span>I agree that Klippd may publish this review on the site.</span></label>
      <label class="check"><input type="checkbox" id="rv-show-name" ${r.consent_show_name ? "checked" : ""} /> <span>Show my name with the review. If off, it shows as "Klippd user".</span></label>
      <div class="row">
        <button class="btn primary" type="submit">${existing ? "Send changes for review" : "Send review"}</button>
        ${existing ? `<button class="btn danger" type="button" id="review-delete">Delete my review</button>` : ""}
      </div>
      <p class="tiny muted">A person reads every review before it appears. A new or edited review waits for review again.</p>
    </form>`;
}

function wireReviewForm(container, onDone) {
  const form = container.querySelector("#review-form");
  if (!form) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = {
      name: document.getElementById("rv-name").value.trim(),
      descriptor: document.getElementById("rv-descriptor").value.trim() || null,
      rating: document.getElementById("rv-rating").value ? Number(document.getElementById("rv-rating").value) : null,
      text: document.getElementById("rv-text").value.trim(),
      consent_publish: document.getElementById("rv-publish").checked,
      consent_show_name: document.getElementById("rv-show-name").checked,
    };
    if (!body.consent_publish) {
      toast("Tick the box to allow Klippd to publish your review.", "err");
      return;
    }
    try {
      await api("/reviews", { method: "POST", body });
      toast("Review sent. A person will read it before it appears.", "ok");
      if (onDone) onDone();
    } catch (error) {
      toast(error.message, "err");
    }
  });
  container.querySelector("#review-delete")?.addEventListener("click", async () => {
    if (!confirm("Delete your review? It is removed at once.")) return;
    try {
      await api("/reviews/mine", { method: "DELETE" });
      toast("Review deleted.", "ok");
      if (onDone) onDone();
    } catch (error) {
      toast(error.message, "err");
    }
  });
}

async function maybePromptReview() {
  try {
    const data = await api("/reviews/mine");
    if (!data.eligible || data.review) return;
    openModal(`
      <div class="review-modal">
        <h2>You exported a clip.</h2>
        <p class="small muted" style="margin:8px 0 14px">Would you tell other clippers how Klippd worked for you? Reviews are optional. A person reads every review before it appears.</p>
        ${reviewFormMarkup(null)}
        <div class="row" style="margin-top:10px"><button class="btn ghost" id="review-later" type="button">Not now</button></div>
      </div>`);
    wireReviewForm(modalBody, () => closeModal());
    document.getElementById("review-later")?.addEventListener("click", () => closeModal());
  } catch (_) {
    // The export already worked. The review prompt is optional.
  }
}

async function loadLandingReviews() {
  const box = document.getElementById("landing-reviews");
  if (!box) return;
  let rows = [];
  try {
    rows = await api("/reviews/public");
  } catch (_) {
    return;
  }
  if (!Array.isArray(rows) || rows.length === 0) return;
  if (!document.body.contains(box)) return;
  box.innerHTML = `
    <section class="lg-reviews" id="reviews" aria-label="Reviews from clippers">
      <div class="lg-container">
        <div class="lg-reviews-head">
          <h2>What clippers say.</h2>
          <p>Approved reviews from signed-in users who exported at least one clip. A person reads every review before it appears.</p>
        </div>
        <div class="lg-review-cards">
          ${rows.map((review) => `
            <article class="lg-review-card">
              ${Number(review.rating) ? `<p class="lg-review-stars" aria-label="${esc(Number(review.rating))} out of 5">${esc("★".repeat(Number(review.rating)) + "☆".repeat(5 - Number(review.rating)))}</p>` : ""}
              <blockquote>${esc(review.text)}</blockquote>
              <footer><strong>${esc(review.name || "Klippd user")}</strong>${review.descriptor ? `<span>${esc(review.descriptor)}</span>` : ""}</footer>
            </article>`).join("")}
        </div>
      </div>
    </section>`;
}

function videoMarkup(url) {
  return `<video controls playsinline preload="${state.lowData ? "none" : "metadata"}" src="${esc(url)}"></video>`;
}

async function loadVideoInto(container, assetId) {
  if (!container) return;
  container.innerHTML = `<div class="none">Loading preview…</div>`;
  try {
    const result = await api(`/assets/${assetId}/download-url`);
    container.innerHTML = videoMarkup(result.url);
  } catch (error) {
    container.innerHTML = `<div class="none">Preview unavailable: ${esc(error.message)}</div>`;
  }
}

function stopPoll() {
  if (state.poll) { clearTimeout(state.poll); state.poll = null; }
}

/* ------------------------------------------------------------------ seo */
const SITE = {
  name: "Klippd",
  title: "Klippd — cut long videos into clips that pass the campaign rules",
  description:
    "Klippd cuts long videos into vertical 9:16 clips with captions, checks every clip against the campaign rules before export, and keeps your earnings log.",
  image: "/img/social.png",
};

function setMeta(options = {}) {
  const title = options.title ? `${options.title} · ${SITE.name}` : SITE.title;
  const description = options.description || SITE.description;
  const noindex = Boolean(options.noindex);
  const origin = location.origin;

  document.title = title;

  const meta = (key, attr, value) => {
    let node = document.head.querySelector(`meta[${attr}="${key}"]`);
    if (!node) {
      node = document.createElement("meta");
      node.setAttribute(attr, key);
      document.head.appendChild(node);
    }
    node.setAttribute("content", value);
  };
  meta("description", "name", description);
  meta("robots", "name", noindex ? "noindex, nofollow" : "index, follow");
  meta("og:title", "property", title);
  meta("og:description", "property", description);
  meta("og:url", "property", origin + location.pathname);
  meta("og:image", "property", origin + SITE.image);
  meta("twitter:title", "name", title);
  meta("twitter:description", "name", description);
  meta("twitter:image", "name", origin + SITE.image);

  let canonical = document.head.querySelector('link[rel="canonical"]');
  if (noindex) {
    canonical?.remove();
  } else {
    if (!canonical) {
      canonical = document.createElement("link");
      canonical.rel = "canonical";
      document.head.appendChild(canonical);
    }
    canonical.href = origin + location.pathname;
  }
}

/* ------------------------------------------------------------------ auth */
function signOut(redirect = true) {
  state.token = "";
  state.me = null;
  localStorage.removeItem("klippd.token");
  if (redirect) location.hash = "#/";
  render();
}

/* --------------------------------------------------------------- landing */
const STAGE_LABELS = {
  probe_asset: "Check the video",
  make_proxy: "Make a preview copy",
  extract_audio: "Extract the audio",
  transcribe: "Write the transcript",
  analyse: "Find the best moments",
  render_clip: "Render the clip",
  import_url: "Import the link",
  publish_post: "Publish the clip",
  sync_metrics: "Update the numbers",
};
const STAGE_STATUS = {
  pending: "Waiting",
  queued: "Waiting",
  retrying: "Trying again",
  running: "In progress",
  awaiting_provider: "Waiting for the provider",
  succeeded: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};

function stageLabel(job) {
  return STAGE_LABELS[job.job_type] || String(job.job_type || "Step").replaceAll("_", " ");
}

function processingHeadline(stages) {
  if (!stages.length) return "Waiting for the worker to start.";
  const failed = stages.find((job) => job.status === "failed");
  if (failed) return `Stopped at: ${stageLabel(failed)}.`;
  const active = stages.find((job) => ["running", "retrying"].includes(job.status));
  if (active) return `Now: ${stageLabel(active)}.`;
  const waiting = stages.find((job) => ["pending", "queued"].includes(job.status));
  if (waiting) return `Next: ${stageLabel(waiting)}.`;
  return "All processing stages finished.";
}

function onboardingMarkup() {
  return `
    <div class="onboard">
      <div class="onboard-video">
        <video controls playsinline preload="none" src="/sample/klippd-sample.mp4"></video>
      </div>
      <div class="onboard-copy">
        <div class="eyebrow">Quick start</div>
        <h2>From long video to clips you approve.</h2>
        <ol class="onboard-steps">
          <li><strong>Upload one long video.</strong> Confirm you have the right to use it.</li>
          <li><strong>Let the worker cut and caption clips.</strong> The stages card shows each step in plain words.</li>
          <li><strong>Review, then share.</strong> Swipe or use A to approve, R to reject, E to edit. Export or copy the caption in one tap.</li>
        </ol>
        <p class="small muted">The sample video on the left is made in code for Klippd. It has no third-party footage or music.</p>
        <div class="row" style="margin-top:14px">
          <button class="btn primary" id="onboard-start">Create my first project</button>
          <button class="btn ghost" id="onboard-close">Close</button>
        </div>
        <p class="tiny muted" style="margin-top:10px">Low-data mode is in the sidebar. Turn it on to stop previews loading until you tap.</p>
      </div>
    </div>`;
}

function openOnboarding() {
  openModal(onboardingMarkup());
  const finish = () => {
    localStorage.setItem("klippd.onboarded", "1");
    closeModal();
  };
  document.getElementById("onboard-close")?.addEventListener("click", finish);
  modal.addEventListener("klippd:modal-closed", () => {
    localStorage.setItem("klippd.onboarded", "1");
  }, { once: true });
  document.getElementById("onboard-start")?.addEventListener("click", () => {
    finish();
    if (location.hash === "#/projects" || location.hash === "") {
      document.getElementById("new-project")?.click();
    } else {
      location.hash = "#/projects";
    }
  });
}

function landingView() {
  applyLowData();
  const arrow = `<svg viewBox="0 0 20 20" width="15" height="15" fill="none" aria-hidden="true"><path d="M3.5 10h12M11 5.5l4.5 4.5-4.5 4.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" /></svg>`;
  const arrowCircle = `<span class="lg-arrow-circle" aria-hidden="true">${arrow}</span>`;
  const okIcon = `<svg class="lg-ico lg-ico-ok" viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M3 8.4l3.1 3.1L13 4.8" fill="none" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" /></svg>`;
  const badIcon = `<svg class="lg-ico lg-ico-bad" viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M3.5 3.5l9 9M12.5 3.5l-9 9" fill="none" stroke-width="1.9" stroke-linecap="round" /></svg>`;
  const symbol = (size = 32) => `<svg class="lg-sym" viewBox="0 0 36 36" width="${size}" height="${size}" aria-hidden="true"><rect class="sym-bg" width="36" height="36" rx="10" /><rect class="sym-ink" x="10" y="8" width="4.4" height="20" rx="2.2" /><path class="sym-ink" d="M17 18.4l7.4-9.4h5.2l-8.2 9.4 8.6 9.6h-5.4z" /></svg>`;

  const steps = [
    ["01", "Upload a long video", "Pick a video file from your device. Each source can be up to 90 minutes. Your upload is resumable, so a lost connection does not start it again."],
    ["02", "Get a transcript", "Klippd writes the transcript with timings when a speech provider is set up. With no provider, you can paste your own transcript lines."],
    ["03", "Get suggested clips", "Klippd finds moments in the transcript and cuts them to vertical 9:16 clips with captions."],
    ["04", "Run the rule check", "Every clip is checked against the campaign rules: length, vertical format, required text and hashtags, platform, overlay and the fan-page rule."],
    ["05", "Approve the clip", "You see each clip before export. Approve, reject or edit it. With the keyboard use A to approve, R to reject and E to edit."],
    ["06", "Export and log posts", "Export a pack with the clips, captions and the requirements sheet. Then log the post link and views to see an earnings estimate."],
  ];

  const checks = [
    ["Length", "34 seconds, inside the 20 to 60 second limit", true],
    ["Format", "Vertical 1080 x 1920 (9:16)", true],
    ["Required text", "The caption includes \"Link in bio\"", true],
    ["Required hashtag", "#klippdpartner is in the caption", true],
    ["Platform", "TikTok is an allowed destination", true],
    ["Overlay", "The campaign overlay logo is switched on", true],
    ["Fan-page rule", "The destination account is not a fan page", false],
  ];

  // Starting prices only. Real cost per source minute is not measured yet.
  // No monthly minute cap is enforced in code today (KLIPPD_WORKSPACE_MONTHLY_MINUTES_CAP=0).
  const plans = [
    {
      name: "Starter",
      price: "KES 0",
      minutes: "120 source minutes per month",
      hot: false,
      cta: "Join the beta",
      kicker: "For your first campaigns",
      good: [
        "Long videos up to 90 minutes per source",
        "Vertical 9:16 clips with captions",
        "Rule check before export",
        "Export pack with captions and requirements",
      ],
    },
    {
      name: "Clipper",
      price: "KES 900",
      minutes: "600 source minutes per month",
      hot: true,
      cta: "Join the beta",
      kicker: "For clippers running campaigns each week",
      good: [
        "Everything in Starter",
        "Campaign presets for length, hashtags, overlay and platform",
        "Fan-page and duplicate-link checks",
        "Earnings log with post links, views and estimates",
      ],
    },
    {
      name: "Studio",
      price: "KES 2,500",
      minutes: "2,400 source minutes per month",
      hot: false,
      cta: "Join the beta",
      kicker: "For teams and creators repurposing a back catalogue",
      good: [
        "Everything in Clipper",
        "Roles for owners, editors, reviewers and viewers",
        "Staff-reviewed takedown and contact channel",
        "Source video deleted after export, on by default",
      ],
    },
  ];

  app.innerHTML = `
  <div class="lg">
    <header class="lg-nav">
      <div class="lg-container lg-nav-inner">
        <a class="lg-logo" href="#/" aria-label="Klippd home">${symbol(32)}<span class="lg-logo-word">Klippd</span></a>
        <nav class="lg-nav-links" aria-label="Sections">
          <a href="#/" data-scroll="how">How it works</a>
          <a href="#/" data-scroll="rules">Rule check</a>
          <a href="#/" data-scroll="earnings">Earnings log</a>
          <a href="#/" data-scroll="pricing">Pricing</a>
          <a href="#/" data-scroll="limits">Limits</a>
        </nav>
        <div class="lg-nav-cta">
          <a class="lg-signin" href="#/signin">Sign in</a>
          <a class="lg-btn lg-btn-brand" href="#/signup">Create account</a>
        </div>
      </div>
    </header>

    <main>
      <section class="lg-hero">
        <div class="lg-container lg-hero-grid">
          <div class="lg-hero-copy">
            <h1>Cut long videos into short clips that pass the campaign rules.</h1>
            <p class="lg-hero-sub">Klippd is for clippers who cut long videos into short clips for campaigns, and for creators who repurpose their own videos. It checks every clip against the campaign's rules before you export, and keeps your earnings log.</p>
            <div class="lg-hero-cta">
              <a class="lg-btn lg-btn-brand lg-btn-lg" href="#/signup">Create account ${arrowCircle}</a>
              <a class="lg-btn lg-btn-ghost lg-btn-lg" href="#/" data-scroll="rules">See the rule check</a>
            </div>
            <p class="lg-hero-note">Free during beta. Paid plans start when the beta ends. Beta pricing, may change. A person approves every clip.</p>
          </div>

          <div class="lg-shot" aria-label="Example Klippd clip screen">
            <div class="lg-shot-bar">
              <span class="lg-shot-dots" aria-hidden="true"><i></i><i></i><i></i></span>
              <span>Campaign: April launch</span>
              <span class="lg-pill pending">Pending review</span>
            </div>
            <div class="lg-shot-body">
              <div class="lg-phone">
                <div class="lg-phone-video">
                  <span class="lg-phone-tag">9:16</span>
                  <div class="lg-phone-caption">"Start with the price, not the features."</div>
                  <div class="lg-phone-bars" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
                </div>
                <div class="lg-phone-meta"><span>Clip 2 of 5</span><span>0:34</span></div>
              </div>
              <div class="lg-shot-side">
                <p class="lg-shot-label">Rule check</p>
                <ul class="lg-check-list">
                  <li class="pass">${okIcon}<span>Length: 34 seconds</span></li>
                  <li class="pass">${okIcon}<span>Vertical 9:16</span></li>
                  <li class="pass">${okIcon}<span>Required hashtag</span></li>
                  <li class="pass">${okIcon}<span>Required text</span></li>
                  <li class="fail">${badIcon}<span>Fan-page rule</span></li>
                </ul>
                <div class="lg-shot-actions">
                  <span class="lg-btn lg-btn-brand lg-btn-sm">Approve</span>
                  <span class="lg-btn lg-btn-ghost lg-btn-sm">Edit</span>
                </div>
                <p class="lg-example">Example data</p>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="lg-flow" id="how">
        <div class="lg-container lg-flow-grid">
          <div class="lg-flow-head">
            <h2>From long video to export pack in six steps.</h2>
            <p>You bring the video and the campaign brief. Klippd finds the moments, cuts the clips and checks the rules. You keep the final say on every clip.</p>
          </div>
          <ol class="lg-steps">
            ${steps.map(([num, title, text]) => `
              <li class="lg-step">
                <span class="lg-step-num">${num}</span>
                <div><h3>${title}</h3><p>${text}</p></div>
              </li>`).join("")}
          </ol>
        </div>
      </section>

      <section class="lg-rules" id="rules">
        <div class="lg-container lg-rules-grid">
          <div>
            <h2>It checks every clip against the campaign rules before you export.</h2>
            <p class="lg-lede">Set the rules once in a campaign preset. Each clip gets a pass or fail line for every rule, so you see what to fix before you post.</p>
            <ul class="lg-rule-points">
              <li>Length, in seconds, inside the range you set.</li>
              <li>Vertical 9:16 format.</li>
              <li>Required text and required hashtags in the caption.</li>
              <li>Allowed platform for the campaign.</li>
              <li>Overlay required on the clip.</li>
              <li>Fan-page rule for the destination account.</li>
            </ul>
          </div>
          <div class="lg-panel" aria-label="Example rule check results">
            <div class="lg-panel-head">
              <strong>Rule check</strong>
              <span class="lg-example">Example data</span>
            </div>
            <ul class="lg-check-list lg-check-list-lg">
              ${checks.map(([name, detail, pass]) => `
                <li class="${pass ? "pass" : "fail"}">
                  ${pass ? okIcon : badIcon}
                  <div><b>${name} <span class="lg-result">${pass ? "Pass" : "Fail"}</span></b><span>${detail}</span></div>
                </li>`).join("")}
            </ul>
            <div class="lg-panel-foot">
              <span class="lg-pill approved">Approved</span>
              <span class="lg-pill pending">Pending</span>
              <span class="lg-pill rejected">Rejected</span>
              <span class="lg-pill neutral">Neutral</span>
            </div>
          </div>
        </div>
      </section>

      <section class="lg-review-section">
        <div class="lg-container lg-review-grid">
          <div class="lg-panel" aria-label="Example review queue">
            <div class="lg-panel-head">
              <strong>Review queue</strong>
              <span class="lg-example">Example data</span>
            </div>
            <ul class="lg-queue">
              <li>
                <div class="lg-queue-thumb" aria-hidden="true"><span>0:34</span></div>
                <div class="lg-queue-copy"><b>Start with the price</b><span>Clip 2 · 9:16 · captions on</span></div>
                <span class="lg-pill approved">Approved</span>
              </li>
              <li>
                <div class="lg-queue-thumb" aria-hidden="true"><span>0:41</span></div>
                <div class="lg-queue-copy"><b>Why we raised the price</b><span>Clip 3 · 9:16 · captions on</span></div>
                <span class="lg-pill pending">Pending</span>
              </li>
              <li>
                <div class="lg-queue-thumb" aria-hidden="true"><span>0:22</span></div>
                <div class="lg-queue-copy"><b>One bag, one week</b><span>Clip 4 · 9:16 · too short</span></div>
                <span class="lg-pill rejected">Rejected</span>
              </li>
            </ul>
            <div class="lg-keys" aria-label="Keyboard shortcuts">
              <span><kbd>A</kbd> Approve</span><span><kbd>R</kbd> Reject</span><span><kbd>E</kbd> Edit</span>
            </div>
          </div>
          <div>
            <h2>You approve every clip, then export the pack.</h2>
            <p class="lg-lede">Clips wait in review. Approve, reject or edit one by one, or open the swipe review and use A, R and E on the keyboard. Export one clip or the whole pack with captions and the requirement results. Copy the caption in one tap and log the post when it goes live.</p>
            <p class="lg-note">Low-data mode stops previews from loading on slow connections. Turn it on in the sidebar once you sign in.</p>
          </div>
        </div>
      </section>

      <section class="lg-earnings" id="earnings">
        <div class="lg-container lg-earnings-grid">
          <div>
            <h2>Log the post, see an earnings estimate.</h2>
            <p class="lg-lede">Add the post link and the views you see on the platform. Klippd uses the campaign rate per 1,000 views to show an estimate, marks it as an estimate, and blocks the same post link from being added twice.</p>
            <p class="lg-note">Estimates are worked out from the rate and views you enter. They are not a payment promise and not a platform report.</p>
          </div>
          <div class="lg-panel lg-earnings-panel" aria-label="Example earnings view">
            <div class="lg-panel-head">
              <strong>Earnings this week</strong>
              <span class="lg-example">Example data</span>
            </div>
            <div class="lg-earn-total">
              <span class="lg-earn-label">Estimated total</span>
              <strong>KES 2,400</strong>
              <span class="lg-earn-sub">Estimate at KES 60 per 1,000 views</span>
            </div>
            <div class="lg-earn-row">
              <div><b>Best clip</b><span>Why we raised the price</span></div>
              <div class="lg-earn-num"><b>12,400</b><span>views · KES 744</span></div>
            </div>
            <div class="lg-earn-row">
              <div><b>Near qualifying</b><span>Change the packaging</span></div>
              <div class="lg-earn-num"><b>9,700</b><span>300 views short of 10,000</span></div>
            </div>
            <p class="lg-panel-foot-note">Estimates only. Example data shown.</p>
          </div>
        </div>
      </section>

      <section class="lg-pricing" id="pricing">
        <div class="lg-container">
          <div class="lg-pricing-head">
            <h2>Simple pricing for the beta.</h2>
            <p>Free during beta. Paid plans start when the beta ends. Beta pricing, may change.</p>
          </div>
          <div class="lg-plans">
            ${plans.map((plan) => `
              <article class="lg-plan${plan.hot ? " hot" : ""}">
                <p class="lg-plan-tag">Planned price</p>
                <h3>${plan.name}</h3>
                <p class="lg-plan-kicker">${plan.kicker}</p>
                <div class="lg-plan-price">
                  <strong>${plan.price} <small>per month</small></strong>
                  <span>Planned limit: ${plan.minutes}</span>
                </div>
                <div class="lg-plan-divider" aria-hidden="true"></div>
                <p class="lg-plan-good">What you get</p>
                <ul class="lg-plan-list">
                  ${plan.good.map((item) => `<li>${okIcon}<span>${item}</span></li>`).join("")}
                </ul>
                <a class="lg-plan-btn" href="#/signup">${plan.cta}${arrowCircle}</a>
              </article>`).join("")}
          </div>
          <p class="lg-plan-note">Prices and monthly minute figures are planned, not final. Real cost per source minute is not measured yet. No monthly minute cap is enforced today: the figures above are planned limits, not active caps. There is no checkout on the site, and every button joins the free beta.</p>
          <div class="lg-price-banner">
            <p><strong>Not sure which plan fits?</strong> Tell us what you clip and how often, and we will help you choose.</p>
            <a class="lg-btn lg-btn-dark" href="/contact">Ask us ${arrow}</a>
          </div>
        </div>
      </section>

      <section class="lg-limits" id="limits">
        <div class="lg-container">
          <h2>What works today, and what is not here yet.</h2>
          <div class="lg-limits-grid">
            <div class="lg-panel">
              <h3>Available today</h3>
              <ul class="lg-limits-list">
                <li>${okIcon}<span>Email and password accounts, with an 18+ age check.</span></li>
                <li>${okIcon}<span>Direct video upload up to 90 minutes per source.</span></li>
                <li>${okIcon}<span>Transcript through a configured speech provider, or a manual transcript you paste in.</span></li>
                <li>${okIcon}<span>Vertical 9:16 clips with captions, cut with FFmpeg.</span></li>
                <li>${okIcon}<span>Suggested clips from a simple text heuristic. It is a ranking aid, not a prediction.</span></li>
                <li>${okIcon}<span>Campaign presets and the rule check before export.</span></li>
                <li>${okIcon}<span>Review queue, swipe review with A/R/E keys, export pack and copy caption.</span></li>
                <li>${okIcon}<span>Earnings log with post links, views and estimates.</span></li>
                <li>${okIcon}<span>Low-data mode for slow connections.</span></li>
                <li>${okIcon}<span>Source video deleted after export, on by default. 1 GB storage allowance per workspace.</span></li>
              </ul>
            </div>
            <div class="lg-panel">
              <h3>Coming after platform approval</h3>
              <ul class="lg-limits-list">
                <li>${badIcon}<span>Google Drive import. Not live yet. Today you upload the video file from your device.</span></li>
                <li>${badIcon}<span>TikTok publishing through the platform API. Needs an approved developer app.</span></li>
                <li>${badIcon}<span>YouTube publishing through the platform API. Not connected yet.</span></li>
                <li>${badIcon}<span>Automatic account and clip analytics from connected platforms.</span></li>
              </ul>
              <p class="lg-note">A pasted YouTube link only fills the title, thumbnail and chapters. You still supply the video file.</p>
            </div>
          </div>
        </div>
      </section>

      <section class="lg-faq-section" id="faq">
        <div class="lg-container lg-faq-grid">
          <div>
            <h2>Questions before you start.</h2>
            <p class="lg-lede">Short answers about the beta.</p>
          </div>
          <div class="lg-faq">
            <details>
              <summary>Do I review every clip?</summary>
              <p>Yes. A new clip waits in the review queue. You approve or reject it, and the decision is recorded. Export and publishing wait for that yes.</p>
            </details>
            <details>
              <summary>Where do the rule checks come from?</summary>
              <p>From the campaign preset you set: clip length, vertical format, required text and hashtags, allowed platform, overlay and the fan-page rule. You can review and edit the brief before you save it.</p>
            </details>
            <details>
              <summary>Is it free?</summary>
              <p>Klippd is free during beta. Paid plans start when the beta ends. Beta pricing, may change. The prices shown are planned and there is no checkout on the site.</p>
            </details>
            <details>
              <summary>What can I import today?</summary>
              <p>A video file from your device, up to 90 minutes. Google Drive import and platform publishing are coming after platform approval.</p>
            </details>
            <details>
              <summary>What happens to my source video?</summary>
              <p>By default Klippd deletes the source video, preview proxy and extracted audio after you export the pack. Rendered clips stay. You can also delete the source yourself from the project.</p>
            </details>
          </div>
        </div>
      </section>

      <div id="landing-reviews"></div>

      <section class="lg-cta">
        <div class="lg-container">
          <div class="lg-cta-box">
            <h2>Start clipping with the rules built in.</h2>
            <p>Free during beta. Paid plans start when the beta ends. Beta pricing, may change.</p>
            <a class="lg-btn lg-btn-dark" href="#/signup">Create account ${arrowCircle}</a>
          </div>
        </div>
      </section>
    </main>

    <footer class="lg-footer">
      <div class="lg-container lg-footer-grid">
        <div class="lg-footer-brand">
          <a class="lg-logo" href="#/" aria-label="Klippd home">${symbol(30)}<span class="lg-logo-word">Klippd</span></a>
          <p>Long videos in, clips that pass the campaign rules out. You approve every clip.</p>
        </div>
        <div>
          <h4>Product</h4>
          <a href="#/" data-scroll="how">How it works</a>
          <a href="#/" data-scroll="rules">Rule check</a>
          <a href="#/" data-scroll="earnings">Earnings log</a>
          <a href="#/" data-scroll="pricing">Pricing</a>
          <a href="#/" data-scroll="limits">Limits</a>
        </div>
        <div>
          <h4>Account</h4>
          <a href="#/signin">Sign in</a>
          <a href="#/signup">Create account</a>
          <a href="/contact">Contact</a>
        </div>
        <div>
          <h4>Legal</h4>
          <a href="/terms">Terms (draft)</a>
          <a href="/privacy">Privacy (draft)</a>
          <a href="/takedown">Takedown (draft)</a>
        </div>
      </div>
      <div class="lg-container lg-footer-base">
        <span>© 2026 Klippd</span>
        <span>Missing numbers stay shown as not available.</span>
      </div>
    </footer>
  </div>`;

  app.querySelectorAll("[data-scroll]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      document.getElementById(link.dataset.scroll)?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  document.body.classList.add("lg-body");
  setMeta();
  void loadLandingReviews();
  window.scrollTo(0, 0);
}

function authView(initial = "signin") {
  const workshops = state.workspaces.length > 0;
  setMeta({
    title: initial === "signup" ? "Create account" : "Sign in",
    description: "Sign in to Klippd to review, approve and publish clips. Every cut waits for a person.",
    noindex: true,
  });
  app.innerHTML = `
    <div class="auth">
      <div class="auth-art">
        <div class="brand"><div class="brand-mark"><svg viewBox="0 0 36 36" width="32" height="32" aria-hidden="true"><rect class="sym-bg" width="36" height="36" rx="10"/><rect class="sym-ink" x="10" y="8" width="4.4" height="20" rx="2.2"/><path class="sym-ink" d="M17 18.4l7.4-9.4h5.2l-8.2 9.4 8.6 9.6h-5.4z"/></svg></div><div class="brand-name">Kl<span>ippd</span></div></div>
        <div>
          <h1>One long video.<br /><em>Many clips.</em><br />No posts without approval.</h1>
          <p>Klippd cuts a recording into short vertical clips, asks a person to review each one, then publishes what is approved and shows the numbers the platform really returns.</p>
          <div class="steps">
            <div class="step">Upload the source video. Confirm your rights.</div>
            <div class="step">Klippd proposes clips with a reason for each.</div>
            <div class="step">A reviewer approves or rejects. Approval is recorded.</div>
            <div class="step">Publish once, confirm, then read metrics.</div>
          </div>
        </div>
        <p class="tiny">No fake connections. No invented numbers. Missing data shows as “not available”.</p>
      </div>
      <div class="auth-form">
        <div class="auth-box">
          <a class="auth-back" href="#/">← Back to home</a>
          <div class="tabs" id="auth-tabs">
            <button data-mode="signin" class="${initial === "signup" ? "" : "on"}">Sign in</button>
            <button data-mode="signup" class="${initial === "signup" ? "on" : ""}">Create account</button>
          </div>
          <form id="auth-form" class="stack">
            <div class="field">
              <label for="email">Email</label>
              <input class="input" id="email" name="email" type="email" autocomplete="email" required placeholder="you@studio.com" />
            </div>
            <div class="field">
              <label for="password">Password <span class="hint">8 characters or more</span></label>
              <div class="password-row">
                <input class="input" id="password" name="password" type="password" autocomplete="${initial === "signup" ? "new-password" : "current-password"}" required minlength="8" />
                <button type="button" class="btn ghost small" id="toggle-password" aria-label="Show password">Show</button>
              </div>
            </div>
            <div class="field" id="dob-field" ${initial === "signup" ? "" : "hidden"}>
              <label for="date_of_birth">Date of birth <span class="hint">You must be 18 or older</span></label>
              <input class="input" id="date_of_birth" name="date_of_birth" type="date" autocomplete="bday" />
            </div>
            <button class="btn primary" type="submit" id="auth-submit">${initial === "signup" ? "Create account" : "Sign in"}</button>
            <p class="tiny muted">Klippd stores a password hash, never the password. No workspace name to fill in.</p>
          </form>
        </div>
      </div>
    </div>`;

  let mode = initial;
  const tabs = document.getElementById("auth-tabs");
  tabs.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-mode]");
    if (!button) return;
    mode = button.dataset.mode;
    tabs.querySelectorAll("button").forEach((item) => item.classList.toggle("on", item === button));
    document.getElementById("dob-field").hidden = mode !== "signup";
    document.getElementById("auth-submit").textContent = mode === "signin" ? "Sign in" : "Create account";
    setMeta({
      title: mode === "signin" ? "Sign in" : "Create account",
      description: "Sign in to Klippd to review, approve and publish clips. Every cut waits for a person.",
      noindex: true,
    });
  });

  document.getElementById("toggle-password")?.addEventListener("click", () => {
    const field = document.getElementById("password");
    const show = field.type === "password";
    field.type = show ? "text" : "password";
    document.getElementById("toggle-password").textContent = show ? "Hide" : "Show";
    document.getElementById("toggle-password").setAttribute("aria-label", show ? "Hide password" : "Show password");
  });

  document.getElementById("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const button = document.getElementById("auth-submit");
    button.disabled = true;
    try {
      const payload =
        mode === "signin"
          ? { email: form.get("email"), password: form.get("password") }
          : {
              email: form.get("email"),
              password: form.get("password"),
              date_of_birth: form.get("date_of_birth") || null,
            };
      const result = await api(`/auth/${mode}`, { method: "POST", body: payload });
      state.token = result.access_token;
      localStorage.setItem("klippd.token", state.token);
      await bootstrap();
      location.hash = "#/projects";
      render();
    } catch (error) {
      toast(error.message, "err");
    } finally {
      button.disabled = false;
    }
  });
  void workshops;
}

/* ----------------------------------------------------------------- shell */
async function bootstrap() {
  if (!state.token) return;
  state.me = await api("/auth/me");
  const entries = await api("/workspaces");
  state.workspaces = entries;
  if (entries.length === 0) return;
  const stored = entries.find((entry) => entry.workspace.id === state.workspaceId);
  const chosen = stored || entries[0];
  state.workspaceId = chosen.workspace.id;
  state.role = chosen.role;
  localStorage.setItem("klippd.workspace", state.workspaceId);
}

function shell(content, active) {
  // Five main items only. Publishing appears when live publishing is available.
  // Analytics sits under Earnings; Quality is hidden.
  const nav = [
    ["#/projects", "Projects"],
    ["#/campaigns", "Campaigns"],
    ["#/earnings", "Earnings"],
    ["#/connections", "Accounts"],
    ["#/settings", "Settings"],
  ];
  if (state.me?.is_staff) nav.push(["#/admin", "Admin"]);
  const workspace = state.workspaces.find((entry) => entry.workspace.id === state.workspaceId)?.workspace;
  return `
    <div class="shell">
      <aside class="sidebar">
        <div class="brand"><div class="brand-mark"><svg viewBox="0 0 36 36" width="32" height="32" aria-hidden="true"><rect class="sym-bg" width="36" height="36" rx="10"/><rect class="sym-ink" x="10" y="8" width="4.4" height="20" rx="2.2"/><path class="sym-ink" d="M17 18.4l7.4-9.4h5.2l-8.2 9.4 8.6 9.6h-5.4z"/></svg></div><div class="brand-name">Kl<span>ippd</span></div></div>
        <nav class="nav">
          ${nav.map(([href, label]) => `<a href="${href}" class="${active === href ? "active" : ""}">${label}</a>`).join("")}
        </nav>
        <div class="sidebar-foot">
          <div class="who"><strong>${esc(state.me?.display_name || "")}</strong>${esc(state.me?.email || "")}
            <div class="ws">${esc(workspace?.name || "")} · ${esc(state.role)}</div>
          </div>
          <div class="sidebar-tools">
            <label class="low-data-toggle" title="Do not load previews until you tap">
              <input type="checkbox" id="low-data-toggle" ${state.lowData ? "checked" : ""} />
              <span>Low-data</span>
            </label>
            <button class="btn ghost small" id="signout">Sign out</button>
          </div>
        </div>
      </aside>
      <main class="main">${content}</main>
    </div>`;
}

function mount(html, active) {
  applyLowData();
  app.innerHTML = shell(html, active);
  document.getElementById("signout")?.addEventListener("click", () => signOut());
  document.getElementById("low-data-toggle")?.addEventListener("change", (event) => {
    state.lowData = event.target.checked;
    localStorage.setItem("klippd.lowData", state.lowData ? "1" : "0");
    applyLowData();
    toast(state.lowData ? "Low-data mode on. Previews load only when you tap." : "Low-data mode off. Previews load with the page.", "ok");
    if (location.hash.startsWith("#/clips/")) render();
  });
}

/* -------------------------------------------------------------- projects */
async function projectsView() {
  stopPoll();
  const [data, failedJobs] = await Promise.all([
    api(`/workspaces/${state.workspaceId}/projects?limit=50`),
    api(`/workspaces/${state.workspaceId}/system/jobs?status=failed&limit=20`).catch(() => []),
  ]);
  const rows = data.items;
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Workspace</div>
        <h1>Projects</h1>
        <p class="sub">Each project starts from one source video. Klippd finds candidate clips, renders them, and sends them to review.</p>
      </div>
      <div class="page-actions"><button class="btn ghost" id="open-onboarding">How it works</button><button class="btn primary" id="new-project">New project</button></div>
    </div>
    ${failedJobs.length ? `
      <div class="job-banner">
        <strong>${failedJobs.length} of your jobs failed</strong>
        <span class="muted">${esc(failedJobs[0].error_message || failedJobs[0].job_type.replaceAll("_", " "))}</span>
        <button class="btn ghost small" id="retry-jobs" style="margin-left:auto">Retry</button>
      </div>` : ""}
    <div class="card">
      ${rows.length === 0
        ? `<div class="empty"><strong>No projects yet</strong>Create one, then upload a long video to cut into clips.</div>`
        : rows.map((project) => `
          <a class="project-row" href="#/projects/${project.id}">
            <div class="thumb">▶</div>
            <div class="grow">
              <h3>${esc(project.title)}</h3>
              <div class="meta">${esc(project.description || "No description")} · Updated ${fmtDate(project.updated_at)}</div>
            </div>
            ${badge(project.status)}
          </a>`).join("")}
    </div>
    <p class="tiny muted" style="margin-top:14px">${data.total} project(s).</p>`;

  mount(content, "#/projects");
  document.getElementById("open-onboarding")?.addEventListener("click", openOnboarding);
  if (rows.length === 0 && !localStorage.getItem("klippd.onboarded")) openOnboarding();
  document.getElementById("retry-jobs")?.addEventListener("click", async () => {
    try {
      for (const job of failedJobs) {
        await api(`/workspaces/${state.workspaceId}/system/jobs/${job.id}/retry`, { method: "POST" });
      }
      toast(`${failedJobs.length} job(s) queued again.`, "ok");
      projectsView();
    } catch (error) { toast(error.message, "err"); }
  });
  document.getElementById("new-project").addEventListener("click", async () => {
    openModal(`
      <h2>New project</h2>
      <p class="small muted" style="margin-bottom:16px">Give it a name you will recognise later.</p>
      <form id="new-project-form">
        <div class="field"><label for="title">Title</label><input class="input" id="title" required maxlength="200" placeholder="Podcast episode 42" /></div>
        <div class="field"><label for="description">Description <span class="hint">optional</span></label><textarea class="textarea" id="description" maxlength="2000"></textarea></div>
        <div class="row" style="justify-content:flex-end">
          <button type="button" class="btn ghost" id="cancel-project">Cancel</button>
          <button class="btn primary" type="submit">Create project</button>
        </div>
      </form>`);
    document.getElementById("cancel-project").addEventListener("click", closeModal);
    document.getElementById("new-project-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        const project = await api(`/workspaces/${state.workspaceId}/projects`, {
          method: "POST",
          body: { title: document.getElementById("title").value.trim(), description: document.getElementById("description").value.trim() || null },
        });
        closeModal();
        location.hash = `#/projects/${project.id}`;
      } catch (error) { toast(error.message, "err"); }
    });
  });
}

/* --------------------------------------------------------- project detail */
async function projectView(projectId) {
  stopPoll();
  await loadProject(projectId, { first: true });
}

async function loadProject(projectId, { first = false } = {}) {
  let project, processing, clips, candidates, transcript;
  try {
    [project, processing, clips, candidates, transcript] = await Promise.all([
      api(`/workspaces/${state.workspaceId}/projects/${projectId}`),
      api(`/workspaces/${state.workspaceId}/projects/${projectId}/processing`),
      api(`/workspaces/${state.workspaceId}/projects/${projectId}/clips`),
      api(`/workspaces/${state.workspaceId}/projects/${projectId}/candidates`),
      api(`/workspaces/${state.workspaceId}/projects/${projectId}/transcript`).catch(() => null),
    ]);
  } catch (error) {
    app.innerHTML = shell(`<div class="empty"><strong>Project not found</strong>${esc(error.message)}</div>`, "#/projects");
    document.getElementById("signout")?.addEventListener("click", () => signOut());
    return;
  }

  const [importOptions, campaigns] = await Promise.all([
    api(`/workspaces/${state.workspaceId}/imports/options`).catch(() => null),
    api(`/workspaces/${state.workspaceId}/campaigns`).catch(() => []),
  ]);

  const stages = processing.stages.slice(-8);
  const stageDone = stages.filter((job) => job.status === "succeeded").length;
  const stagePct = stages.length ? Math.round((stageDone / stages.length) * 100) : 0;
  const stageHeadline = processingHeadline(stages);
  const terminal = ["ready_for_review", "partially_approved", "approved", "publishing", "published", "completed", "failed", "archived"].includes(project.status);
  const counts = clips.reduce((acc, clip) => { acc[clip.status] = (acc[clip.status] || 0) + 1; return acc; }, {});
  const needsTranscript = project.status === "failed" && project.error_code === "provider_not_configured";
  const hasSource = stages.some((job) => job.job_type === "probe_asset" && job.status === "succeeded");
  const reviewable = clips.filter((clip) => ["ready_for_review", "editing", "candidate", "rejected", "approved"].includes(clip.status));
  const statusFilter = window.__clipFilter || "all";
  const shown = clips.filter((clip) => statusFilter === "all" || clip.status === statusFilter);

  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow"><a href="#/projects" style="text-decoration:none">← Projects</a></div>
        <h1>${esc(project.title)}</h1>
        <p class="sub">${esc(project.description || "No description")} · Created ${fmtDate(project.created_at)}</p>
      </div>
      <div class="page-actions">
        ${badge(project.status)}
        ${hasSource && transcript ? `<button class="btn" id="rerun-analysis">Run analysis again</button>` : ""}
        ${clips.length && !project.suspended_at ? `<button class="btn ghost" id="export-pack">Export pack</button>` : ""}
        ${hasSource ? `<button class="btn ghost" id="delete-source">Delete source file</button>` : ""}
        <button class="btn ghost" id="project-settings">Settings</button>
      </div>
    </div>

    ${project.suspended_at ? `
      <div class="card card-pad" style="margin-bottom:20px;border-color:var(--err)" id="project-suspended-note">
        <strong>This project is suspended during a rights or safety review.</strong>
        <p class="small muted" style="margin-top:6px">Reason: ${esc(project.suspension_reason || "Not given")}. Downloads and publishing are blocked until staff reverse the suspension.</p>
      </div>` : ""}

    ${hasSource ? `
      <div class="card card-pad" style="margin-bottom:20px" id="source-auto-delete-note">
        <p class="small muted">${processing.auto_delete_source_after_export
          ? "Automatic source delete is on. After an editor downloads the export pack, the source video, proxy and audio are deleted to save storage. Rendered clips stay. You can also delete the source now with Delete source file."
          : "Automatic source delete is off. Source files stay until you delete them with Delete source file."}</p>
      </div>` : ""}

    ${!hasSource && clips.length === 0 ? `
      <div class="card card-pad" style="margin-bottom:22px">
        <h2>1. Upload the source video</h2>
        <p class="small muted" style="margin:6px 0 16px">MP4, MOV, WebM, MKV, AVI or MPEG. Long videos are fine; processing runs in the background.</p>
        <div class="drop" id="drop">
          <strong>Drop a video here</strong>
          <p class="small muted">or choose a file from your computer</p>
          <input type="file" id="file" accept="video/*" style="margin-top:14px" />
          <div class="progress" id="upload-progress" hidden><div></div></div>
          <p class="tiny muted" id="upload-status" style="margin-top:10px"></p>
        </div>
        <label class="check" style="margin-top:14px">
          <input type="checkbox" id="rights" />
          <span>I own this video or have permission to use it. I will not upload content I have no rights to.</span>
        </label>
        <div class="row" style="margin-top:14px">
          <button class="btn primary" id="upload-btn" disabled>Upload and analyse</button>
        </div>
      </div>

      <div class="card card-pad" style="margin-bottom:22px">
        <h2>Import from Google Drive or upload a file</h2>
        <p class="small muted" style="margin:6px 0 14px">${importOptions?.google_drive?.enabled ? "Choose one file. Klippd asks for the drive.file scope only." : "Google Drive import needs the Drive keys on this server. Until then, upload the file above."}</p>
        <div class="row">
          <button class="btn small ghost" id="drive-btn" ${importOptions?.google_drive?.enabled ? "" : "disabled"}>Choose a Drive file</button>
        </div>
        <div class="divider"></div>
        <h3>YouTube link <span class="tiny muted">metadata only</span></h3>
        <p class="small muted" style="margin:6px 0 10px">Klippd reads the title, thumbnail and chapters. YouTube does not provide the video file, so upload the file you have the rights to use.</p>
        <div class="row">
          <input class="input" id="yt-url" placeholder="https://youtube.com/watch?v=…" />
          <button class="btn small ghost" id="yt-btn">Read metadata</button>
        </div>
        <div id="yt-result"></div>
      </div>` : ""}

    ${processing.stages.length > 0 || project.error_message ? `
      <div class="project-grid">
      <div class="card card-pad">
        <div class="row" style="align-items:center">
          <h2 style="flex:2">Processing stages</h2>
          ${badge(project.status)}
        </div>
        <p class="small" style="margin-top:10px"><strong>${esc(stageHeadline)}</strong> <span class="muted">${stageDone} of ${stages.length} done</span></p>
        <div class="stage-progress" aria-hidden="true"><div style="width:${stagePct}%"></div></div>
        <div style="margin-top:12px">
          ${stages.length === 0 ? `<p class="small muted">Waiting for the worker. Start the worker with <span class="mono">python -m app.worker</span>.</p>` : stages.map((job, index) => `
            <div class="stage ${job.status}">
              <div class="icon">${job.status === "succeeded" ? "✓" : job.status === "failed" ? "!" : ""}</div>
              <div>
                <div class="name">${index + 1}. ${esc(stageLabel(job))} <span class="muted">· ${esc(STAGE_STATUS[job.status] || job.status.replaceAll("_", " "))}</span></div>
                <div class="detail">${job.error_message ? esc(job.error_message) : job.status === "succeeded" ? "Done" : job.status === "running" ? `Progress ${job.progress || 0}%` : job.attempt_count ? `Attempt ${job.attempt_count}` : "Waiting for the worker"}</div>
              </div>
            </div>`).join("")}
        </div>
        ${needsTranscript ? `
          <div class="divider"></div>
          <h3>No speech-to-text key on this server</h3>
          <p class="small muted" style="margin:6px 0 12px">Add a real transcript below and the analysis will continue. Use one line per sentence: <span class="mono">00:00–00:05 | The text that was said</span>.</p>
          <div class="field"><textarea class="textarea" id="manual-transcript" placeholder="00:00–00:05 | This is the first thing I said.&#10;00:05–00:11 | Here is the next complete idea." style="min-height:140px"></textarea></div>
          <button class="btn primary" id="save-transcript">Save transcript and analyse</button>` : ""}
      </div>
      ${clips.length === 0 ? `
        <div class="card card-pad">
          <h3>No clips were made</h3>
          <p class="small muted" style="margin-top:8px">Klippd cuts clips from the words spoken in the video. It needs a transcript first, then the analysis picks the moments.</p>
          ${needsTranscript ? `<p class="small muted" style="margin-top:12px">This server has no speech-to-text key. Paste the transcript in the box on the left and press <em>Save transcript and analyse</em>. The clips appear here after the worker runs.</p>` : project.status === "failed" ? `<p class="small muted" style="margin-top:12px">The pipeline stopped: ${esc(project.error_message || "unknown error")}. Retry the failed job in Settings, or upload the file again.</p>` : `<p class="small muted" style="margin-top:12px">The worker is still working. This page refreshes itself.</p>`}
        </div>` : ""}
      </div>` : ""}

    ${clips.length > 0 ? `
      <div class="row" style="align-items:center;margin-bottom:12px">
        <h2 style="flex:2">Clips for review</h2>
        <div class="page-actions">
          ${reviewable.some((clip) => !clip.suspended_at) ? `<button class="btn ghost small" id="swipe-review">Swipe review</button>` : ""}
          <button class="btn ghost small" id="bulk-approve">Approve selected</button>
          <button class="btn ghost small" id="bulk-reject">Reject selected</button>
        </div>
      </div>
      <div class="chips">
        ${["all", ...Object.keys(counts)].map((status) => `<button class="chip ${statusFilter === status ? "on" : ""}" data-filter="${status}">${status === "all" ? "All" : esc(status.replaceAll("_", " "))} ${status === "all" ? clips.length : counts[status]}</button>`).join("")}
      </div>
      <div class="stack" id="clip-list">
        ${shown.map((clip) => `
          <div class="card clip-card" data-clip="${clip.id}">
            <div class="preview" data-preview="${clip.rendered_asset_id || ""}">
              <div class="none">${clip.rendered_asset_id ? `<button class="btn small" data-load="${clip.rendered_asset_id}">Load preview</button>` : "No file rendered yet"}</div>
            </div>
            <div>
              <div class="meta"><span>${fmtDuration(clip.duration_ms)}</span><span>${esc(clip.aspect_ratio)}</span><span>${esc(clip.start_ms / 1000)}s → ${esc(clip.end_ms / 1000)}s</span></div>
              <h3>${esc(clip.title)}</h3>
              <div class="meta" style="margin-top:8px">${badge(clip.status)} ${clip.approved_at ? `<span>Approved ${fmtDate(clip.approved_at)}</span>` : ""}</div>
              ${clip.error_message ? `<p class="small inline-err">${esc(clip.error_message)}</p>` : ""}
              ${clip.suspended_at ? `<p class="small inline-err">Suspended during a review: ${esc(clip.suspension_reason || "reason not given")}</p>` : ""}
              <div class="actions">
                <a class="btn small" href="#/clips/${clip.id}">Open editor</a>
                ${!clip.suspended_at && clip.rendered_asset_id ? `<button class="btn ghost small" data-export-clip="${clip.id}" data-export-asset="${clip.rendered_asset_id}" data-export-name="${esc(clip.title)}">Export clip</button>` : ""}
                <button class="btn ghost small" data-copy-caption="${clip.id}" data-caption="${esc(clip.title)}">Copy caption</button>
                ${!clip.suspended_at && ["ready_for_review", "editing", "candidate", "rejected"].includes(clip.status) ? `
                  <button class="btn primary small" data-approve="${clip.id}">Approve</button>
                  <button class="btn ghost small" data-reject="${clip.id}">Reject</button>` : ""}
                ${!clip.suspended_at && clip.status === "approved" ? `<button class="btn primary small" data-publish="${clip.id}">Publish</button>` : ""}
                ${!clip.suspended_at && clip.status === "approved" ? `<button class="btn ghost small" data-revoke="${clip.id}">Revoke approval</button>` : ""}
                <label class="check small" style="margin-left:auto"><input type="checkbox" data-select="${clip.id}" /> Select</label>
              </div>
            </div>
          </div>`).join("")}
      </div>` : ""}

    <p class="tiny muted" style="margin-top:20px">Candidates found: ${candidates.length}. A clip you edit loses its approval and must be reviewed again.</p>`;

  mount(content, "#/projects");

  /* ---- wiring */
  const fileInput = document.getElementById("file");
  const rights = document.getElementById("rights");
  const uploadBtn = document.getElementById("upload-btn");
  rights?.addEventListener("change", () => { uploadBtn.disabled = !rights.checked || !fileInput.files.length; });
  fileInput?.addEventListener("change", () => { uploadBtn.disabled = !rights?.checked || !fileInput.files.length; });
  uploadBtn?.addEventListener("click", async () => {
    if (!fileInput.files.length) return;
    try {
      await uploadVideo(projectId, fileInput.files[0]);
    } catch (error) { toast(error.message, "err"); }
  });

  const drop = document.getElementById("drop");
  drop?.addEventListener("dragover", (event) => { event.preventDefault(); drop.classList.add("drag"); });
  drop?.addEventListener("dragleave", () => drop.classList.remove("drag"));
  drop?.addEventListener("drop", (event) => {
    event.preventDefault();
    drop.classList.remove("drag");
    if (event.dataTransfer.files.length) {
      fileInput.files = event.dataTransfer.files;
      uploadBtn.disabled = !rights.checked;
    }
  });

  document.getElementById("save-transcript")?.addEventListener("click", async () => {
    const text = document.getElementById("manual-transcript").value;
    const segments = parseTranscript(text);
    if (!segments.length) { toast("Use the format 00:00–00:05 | text", "err"); return; }
    try {
      await api(`/workspaces/${state.workspaceId}/projects/${projectId}/transcript`, {
        method: "POST",
        body: { segments, language: "en" },
      });
      toast("Transcript saved. Analysis started.");
      loadProject(projectId);
    } catch (error) { toast(error.message, "err"); }
  });

  document.getElementById("rerun-analysis")?.addEventListener("click", async () => {
    try {
      await api(`/workspaces/${state.workspaceId}/projects/${projectId}/analysis`, { method: "POST" });
      toast("Analysis queued.");
      loadProject(projectId);
    } catch (error) { toast(error.message, "err"); }
  });

  document.querySelectorAll("[data-filter]").forEach((chip) => chip.addEventListener("click", () => {
    window.__clipFilter = chip.dataset.filter;
    loadProject(projectId);
  }));

  document.querySelectorAll("[data-approve]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/clips/${button.dataset.approve}/approve`, { method: "POST", body: { confirm: true, note: null } });
      toast("Clip approved.", "ok");
      loadProject(projectId);
    } catch (error) { toast(error.message, "err"); }
  }));

  document.querySelectorAll("[data-reject]").forEach((button) => button.addEventListener("click", async () => {
    const reason = prompt("Why is this clip rejected? (optional)");
    if (reason === null) return;
    try {
      await api(`/clips/${button.dataset.reject}/reject`, { method: "POST", body: { reason: reason || null } });
      toast("Clip rejected.");
      loadProject(projectId);
    } catch (error) { toast(error.message, "err"); }
  }));

  document.querySelectorAll("[data-revoke]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/clips/${button.dataset.revoke}/revoke-approval`, { method: "POST" });
      toast("Approval revoked.");
      loadProject(projectId);
    } catch (error) { toast(error.message, "err"); }
  }));

  document.querySelectorAll("[data-publish]").forEach((button) => button.addEventListener("click", () => {
    location.hash = `#/clips/${button.dataset.publish}`;
  }));

  document.querySelectorAll("[data-load]").forEach((button) => button.addEventListener("click", async () => {
    const assetId = button.dataset.load;
    await loadVideoInto(button.closest(".preview"), assetId);
  }));

  document.querySelectorAll("[data-export-clip]").forEach((button) => button.addEventListener("click", () => {
    const safeName = String(button.dataset.exportName || "klippd-clip").replace(/[^a-z0-9 _-]/gi, "").trim().replace(/\s+/g, "-") || "klippd-clip";
    exportClipAsset(button.dataset.exportAsset, `${safeName}.mp4`);
  }));

  document.querySelectorAll("[data-copy-caption]").forEach((button) => button.addEventListener("click", () => {
    copyText(button.dataset.caption || "");
  }));

  document.getElementById("swipe-review")?.addEventListener("click", () => openSwipeReview(projectId));

  document.getElementById("bulk-approve")?.addEventListener("click", async () => {
    const ids = [...document.querySelectorAll("[data-select]:checked")].map((box) => box.dataset.select);
    if (!ids.length) { toast("Select at least one clip.", "err"); return; }
    try {
      await api(`/clips/bulk-approve`, { method: "POST", body: { clip_ids: ids } });
      toast(`${ids.length} clip(s) approved.`, "ok");
      loadProject(projectId);
    } catch (error) { toast(error.message, "err"); }
  });

  document.getElementById("bulk-reject")?.addEventListener("click", async () => {
    const ids = [...document.querySelectorAll("[data-select]:checked")].map((box) => box.dataset.select);
    if (!ids.length) { toast("Select at least one clip.", "err"); return; }
    try {
      await api(`/clips/bulk-reject`, { method: "POST", body: { clip_ids: ids } });
      toast(`${ids.length} clip(s) rejected.`);
      loadProject(projectId);
    } catch (error) { toast(error.message, "err"); }
  });

  document.getElementById("project-settings")?.addEventListener("click", () => projectSettingsModal(project, campaigns));
  document.getElementById("export-pack")?.addEventListener("click", () => {
    download(`/workspaces/${state.workspaceId}/projects/${projectId}/export-pack`, `klippd-pack-${projectId.slice(0, 8)}.zip`);
  });
  document.getElementById("export-pack")?.addEventListener("click", () => void maybePromptReview());

  document.getElementById("delete-source")?.addEventListener("click", async () => {
    if (!confirm("Delete the source video, proxy and audio? Rendered clips stay.")) return;
    try {
      await api(`/workspaces/${state.workspaceId}/projects/${projectId}/delete-source`, {
        method: "POST",
        body: { confirm: true },
      });
      toast("Source file deleted. Rendered clips are kept.", "ok");
      loadProject(projectId, { first: true });
    } catch (error) { toast(error.message, "err"); }
  });

  document.getElementById("yt-btn")?.addEventListener("click", async () => {
    const url = document.getElementById("yt-url").value.trim();
    if (!url) { toast("Paste a YouTube link first.", "err"); return; }
    const box = document.getElementById("yt-result");
    box.innerHTML = `<p class="small muted" style="margin-top:10px">Reading the link…</p>`;
    try {
      const meta = await api(`/workspaces/${state.workspaceId}/projects/${projectId}/imports/youtube`, { method: "POST", body: { url } });
      box.innerHTML = `
        <div class="card card-pad" style="margin-top:12px">
          <div class="row"><strong style="flex:2">${esc(meta.title)}</strong><span class="tiny muted">${meta.duration_seconds ? fmtDuration(meta.duration_seconds * 1000) : "Duration not available"}</span></div>
          <p class="tiny muted" style="margin-top:4px">${esc(meta.channel_title || "")}</p>
          ${meta.chapters.length ? `<div class="chips" style="margin-top:10px">${meta.chapters.map((chapter) => `<span class="chip">${fmtDuration(chapter.start_seconds * 1000)} · ${esc(chapter.title)}</span>`).join("")}</div>` : ""}
          <p class="small muted" style="margin-top:8px">${esc(meta.note || "")}</p>
        </div>`;
    } catch (error) {
      box.innerHTML = `<p class="small inline-err" style="margin-top:10px">${esc(error.message)}</p>`;
    }
  });

  document.getElementById("drive-btn")?.addEventListener("click", async () => {
    try {
      await pickDriveFile(importOptions, async (file, name) => {
        await uploadVideo(projectId, file, name);
      });
    } catch (error) { toast(error.message, "err"); }
  });

  /* ---- polling */
  const active = !terminal || processing.stages.some((job) => ["pending", "running", "retrying", "queued"].includes(job.status));
  if (active && first) {
    state.poll = setTimeout(async () => {
      const routing = location.hash === `#/projects/${projectId}`;
      if (routing) await loadProject(projectId, { first: false });
    }, state.lowData ? 10000 : 2500);
  }
}

function projectSettingsModal(project, campaigns = []) {
  const settings = project.settings || {};
  openModal(`
    <h2>Project settings</h2>
    <form id="settings-form">
      <div class="field"><label for="s-campaign">Campaign preset</label>
        <select class="select" id="s-campaign">
          <option value="">No campaign</option>
          ${campaigns.map((campaign) => `<option value="${campaign.id}" ${project.campaign_id === campaign.id ? "selected" : ""}>${esc(campaign.name)}</option>`).join("")}
        </select>
      </div>
      <div class="row">
        <div class="field"><label for="s-target">Target clips <span class="hint">5 to 50</span></label><input class="input" id="s-target" type="number" min="5" max="50" value="${settings.target_clips ?? 8}" /></div>
        <div class="field"><label for="s-aspect">Aspect ratio</label>
          <select class="select" id="s-aspect">
            ${["9:16", "1:1", "16:9", "4:5"].map((ratio) => `<option ${settings.aspect_ratio === ratio ? "selected" : ""}>${ratio}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="row">
        <div class="field"><label for="s-min">Min seconds</label><input class="input" id="s-min" type="number" min="5" max="300" value="${settings.min_clip_seconds ?? 15}" /></div>
        <div class="field"><label for="s-max">Max seconds</label><input class="input" id="s-max" type="number" min="6" max="600" value="${settings.max_clip_seconds ?? 60}" /></div>
      </div>
      <div class="field"><label for="s-caption">Caption style</label><input class="input" id="s-caption" value="${esc(settings.caption_style || "default")}" /></div>
      <div class="row">
        <div class="field"><label for="s-start">Source start <span class="hint">seconds, optional</span></label><input class="input" id="s-start" type="number" min="0" value="${settings.source_start_seconds ?? ""}" /></div>
        <div class="field"><label for="s-end">Source end <span class="hint">seconds, optional</span></label><input class="input" id="s-end" type="number" min="1" value="${settings.source_end_seconds ?? ""}" /></div>
      </div>
      <div class="divider"></div>
      <h3 class="inline-err">Danger zone</h3>
      <p class="small muted" style="margin:6px 0 12px">Purging deletes the source video, renders, clips, posts and metrics. It cannot be undone.</p>
      <div class="row" style="justify-content:space-between">
        <button type="button" class="btn danger" id="purge-project">Delete project data</button>
        <div style="display:flex;gap:10px;justify-content:flex-end">
          <button type="button" class="btn ghost" id="close-settings">Close</button>
          <button class="btn primary" type="submit">Save</button>
        </div>
      </div>
    </form>`);
  document.getElementById("close-settings").addEventListener("click", closeModal);
  document.getElementById("purge-project").addEventListener("click", async () => {
    if (!confirm("Delete all data for this project? This cannot be undone.")) return;
    try {
      await api(`/workspaces/${state.workspaceId}/projects/${project.id}/purge`, { method: "POST", body: { confirm: true } });
      closeModal();
      toast("Project data deleted.");
      location.hash = "#/projects";
    } catch (error) { toast(error.message, "err"); }
  });
  document.getElementById("settings-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await api(`/workspaces/${state.workspaceId}/projects/${project.id}`, {
        method: "PATCH",
        body: {
          campaign_id: document.getElementById("s-campaign").value || null,
          settings: {
            target_clips: Number(document.getElementById("s-target").value),
            aspect_ratio: document.getElementById("s-aspect").value,
            min_clip_seconds: Number(document.getElementById("s-min").value),
            max_clip_seconds: Number(document.getElementById("s-max").value),
            caption_style: document.getElementById("s-caption").value || "default",
            source_start_seconds: document.getElementById("s-start").value === "" ? null : Number(document.getElementById("s-start").value),
            source_end_seconds: document.getElementById("s-end").value === "" ? null : Number(document.getElementById("s-end").value),
          },
        },
      });
      closeModal();
      toast("Settings saved. New renders use them.", "ok");
      loadProject(project.id);
    } catch (error) { toast(error.message, "err"); }
  });
}

function parseTranscript(text) {
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const segments = [];
  for (const line of lines) {
    const match = line.match(/^(\d{1,2}):(\d{2})\s*[–-]\s*(\d{1,2}):(\d{2})\s*[|:\-]?\s*(.+)$/);
    if (!match) continue;
    const start = (Number(match[1]) * 60 + Number(match[2])) * 1000;
    const end = (Number(match[3]) * 60 + Number(match[4])) * 1000;
    if (end <= start) continue;
    segments.push({ start_ms: start, end_ms: end, text: match[5].trim() });
  }
  return segments;
}

async function uploadVideo(projectId, file) {
  const progress = document.getElementById("upload-progress");
  const bar = progress.querySelector("div");
  const label = document.getElementById("upload-status");
  progress.hidden = false;
  label.textContent = "Preparing the upload…";

  const init = await api(`/workspaces/${state.workspaceId}/projects/${projectId}/uploads`, {
    method: "POST",
    body: { filename: file.name, mime_type: file.type || "video/mp4", size: file.size, rights_confirmed: true },
  });

  const token = new URL(init.upload_url).searchParams.get("token");
  if (file.size > 32 * 1024 * 1024) {
    await uploadResumable(init, token, file, bar, label);
  } else {
    await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", init.upload_url);
      xhr.setRequestHeader("Content-Type", file.type || "video/mp4");
      xhr.upload.onprogress = (event) => {
        if (!event.lengthComputable) return;
        const percent = Math.round((event.loaded / event.total) * 100);
        bar.style.width = `${percent}%`;
        label.textContent = `Uploading ${percent}% (${(event.loaded / 1048576).toFixed(1)} of ${(event.total / 1048576).toFixed(1)} MB)`;
      };
      xhr.onload = () => (xhr.status < 300 ? resolve() : reject(new Error(`Upload failed (${xhr.status}).`)));
      xhr.onerror = () => reject(new Error("The upload connection failed."));
      xhr.send(file);
    });
  }

  label.textContent = "Upload finished. Reading the video…";
  await api(`/uploads/${init.upload_id}/complete?token=${encodeURIComponent(token)}`, { method: "POST" });
  toast("Video uploaded. The worker will process it.", "ok");
  loadProject(projectId, { first: true });
}

async function uploadResumable(init, token, file, bar, label) {
  const chunkSize = 8 * 1024 * 1024;
  const base = `${API}/uploads/${init.upload_id}`;
  let offset = 0;
  while (offset < file.size) {
    const chunk = file.slice(offset, Math.min(offset + chunkSize, file.size));
    try {
      const response = await fetchWithWake(`${base}/chunk?token=${encodeURIComponent(token)}&offset=${offset}`, {
        method: "PUT",
        headers: { "Content-Type": "application/octet-stream" },
        body: chunk,
      });
      if (!response.ok) throw new Error(`Chunk failed (${response.status}).`);
      const result = await response.json();
      offset = result.received_size;
    } catch (error) {
      // Ask the server how much it holds, then continue from there.
      const status = await fetchWithWake(`${base}/status?token=${encodeURIComponent(token)}`);
      if (!status.ok) throw error;
      const state = await status.json();
      if (state.received_size <= offset) throw error;
      offset = state.received_size;
    }
    const percent = Math.round((offset / file.size) * 100);
    bar.style.width = `${percent}%`;
    label.textContent = `Uploading ${percent}% (${(offset / 1048576).toFixed(1)} of ${(file.size / 1048576).toFixed(1)} MB)`;
  }
  label.textContent = "Upload finished. Reading the video…";
  const finalize = await fetchWithWake(`${base}/finalize?token=${encodeURIComponent(token)}`, { method: "POST" });
  if (!finalize.ok) {
    const payload = await finalize.json().catch(() => null);
    throw new Error(payload?.error?.message || "The upload could not be finalized.");
  }
}

/* ------------------------------------------------------- google drive */
function loadScript(src) {
  return new Promise((resolve, reject) => {
    if ([...document.scripts].some((script) => script.src === src)) { resolve(); return; }
    const script = document.createElement("script");
    script.src = src;
    script.async = true;
    script.onload = resolve;
    script.onerror = () => reject(new Error("Could not load the Google library."));
    document.head.appendChild(script);
  });
}

async function pickDriveFile(options, onFile) {
  const drive = options?.google_drive;
  if (!drive?.enabled) throw new Error("Google Drive import is not configured on this server.");
  await loadScript("https://apis.google.com/js/api.js");
  await new Promise((resolve, reject) => {
    window.gapi.load("picker", { callback: resolve, onerror: () => reject(new Error("The picker did not load.")) });
  });
  await loadScript("https://accounts.google.com/gsi/client");
  const tokenClient = window.google.accounts.oauth2.initTokenClient({
    client_id: drive.client_id,
    scope: drive.scope || "https://www.googleapis.com/auth/drive.file",
    callback: () => {},
  });
  const accessToken = await new Promise((resolve, reject) => {
    tokenClient.callback = (response) => {
      if (response.error) reject(new Error(response.error));
      else resolve(response.access_token);
    };
    tokenClient.requestAccessToken({ prompt: "" });
  });
  const picked = await new Promise((resolve) => {
    const view = new window.google.picker.DocsView(window.google.picker.ViewId.DOCS)
      .setMimeTypes("video/mp4,video/quicktime,video/webm");
    const builder = new window.google.picker.PickerBuilder()
      .setOAuthToken(accessToken)
      .setDeveloperKey(drive.api_key)
      .addView(view)
      .setCallback((data) => {
        if (data.action === window.google.picker.Action.PICKED) resolve(data.docs[0]);
        if (data.action === window.google.picker.Action.CANCEL) resolve(null);
      });
    if (drive.project_number) builder.setAppId(drive.project_number);
    builder.build().setVisible(true);
  });
  if (!picked) return;
  const response = await fetch(`https://www.googleapis.com/drive/v3/files/${picked.id}?alt=media`, {
    headers: { Authorization: `Bearer ${accessToken}` },
  });
  if (!response.ok) throw new Error("The Drive file could not be downloaded.");
  const blob = await response.blob();
  if (!blob.size) throw new Error("The Drive file is empty.");
  const file = new File([blob], picked.name || "drive-video.mp4", { type: blob.type || "video/mp4" });
  await onFile(file, file.name);
}

/* ---------------------------------------------------------- swipe review */
async function openSwipeReview(projectId) {
  openModal(`<div class="empty">Loading clips for swipe review…</div>`);
  let clips = [];
  let index = 0;
  let busy = false;
  let acted = false;
  let keyHandler = null;

  const cleanup = () => {
    if (keyHandler) {
      document.removeEventListener("keydown", keyHandler);
      keyHandler = null;
    }
  };

  const finishReview = () => {
    const reviewed = clips.length - index;
    modalBody.innerHTML = `
      <div class="swipe-modal">
        <div class="eyebrow">Swipe review</div>
        <h2>Review complete</h2>
        <p class="small muted" style="margin:8px 0 16px">You reviewed ${reviewed} of ${clips.length} clips. New decisions are saved in the approval record.</p>
        <button class="btn primary" id="swipe-close">Back to project</button>
      </div>`;
    document.getElementById("swipe-close")?.addEventListener("click", closeModal);
  };

  const renderCard = async () => {
    if (index >= clips.length) {
      finishReview();
      return;
    }
    const clip = clips[index];
    modalBody.innerHTML = `
      <div class="swipe-modal">
        <div class="row" style="align-items:center">
          <div style="flex:1"><div class="eyebrow">Swipe review</div><span class="small muted">${index + 1} of ${clips.length}</span></div>
          <button class="btn ghost small" id="swipe-exit">Close</button>
        </div>
        <div class="swipe-card" id="swipe-card" tabindex="0">
          <div class="swipe-preview" id="swipe-preview">
            ${clip.rendered_asset_id && !clip.suspended_at ? `<div class="none">${state.lowData ? `<button class="btn small" id="swipe-load">Load preview</button>` : "Loading preview…"}</div>` : `<div class="none">No preview available</div>`}
          </div>
          <div style="margin-top:12px">
            <div class="meta"><span>${fmtDuration(clip.duration_ms)}</span><span>${esc(clip.aspect_ratio)}</span>${badge(clip.status)}</div>
            <h3 style="margin-top:8px">${esc(clip.title)}</h3>
            <p class="tiny muted" style="margin-top:6px">Swipe right to approve, swipe left to reject.</p>
          </div>
        </div>
        <div class="row" style="margin-top:16px">
          <button class="btn primary" id="swipe-approve">Approve <kbd>A</kbd></button>
          <button class="btn ghost" id="swipe-reject">Reject <kbd>R</kbd></button>
          <button class="btn ghost" id="swipe-edit">Edit <kbd>E</kbd></button>
        </div>
      </div>`;
    document.getElementById("swipe-exit")?.addEventListener("click", closeModal);
    document.getElementById("swipe-approve")?.addEventListener("click", approve);
    document.getElementById("swipe-reject")?.addEventListener("click", reject);
    document.getElementById("swipe-edit")?.addEventListener("click", edit);
    const preview = document.getElementById("swipe-preview");
    if (clip.rendered_asset_id && !clip.suspended_at) {
      if (state.lowData) {
        document.getElementById("swipe-load")?.addEventListener("click", () => loadVideoInto(preview, clip.rendered_asset_id));
      } else {
        await loadVideoInto(preview, clip.rendered_asset_id);
      }
    }
    const card = document.getElementById("swipe-card");
    let startX = null;
    card?.addEventListener("pointerdown", (event) => {
      if (event.target.closest("button,video,a")) return;
      startX = event.clientX;
    });
    card?.addEventListener("pointerup", (event) => {
      if (startX === null) return;
      const dx = event.clientX - startX;
      startX = null;
      if (Math.abs(dx) < 70) return;
      if (dx > 0) approve();
      else reject();
    });
    card?.addEventListener("pointercancel", () => { startX = null; });
  };

  const approve = async () => {
    if (busy || index >= clips.length) return;
    busy = true;
    const clip = clips[index];
    try {
      await api(`/clips/${clip.id}/approve`, { method: "POST", body: { confirm: true, note: null } });
      acted = true;
      toast(`Approved: ${clip.title}`, "ok");
      index += 1;
      await renderCard();
    } catch (error) {
      toast(error.message, "err");
    } finally {
      busy = false;
    }
  };

  const reject = async () => {
    if (busy || index >= clips.length) return;
    busy = true;
    const clip = clips[index];
    try {
      await api(`/clips/${clip.id}/reject`, { method: "POST", body: { reason: null } });
      acted = true;
      toast(`Rejected: ${clip.title}`);
      index += 1;
      await renderCard();
    } catch (error) {
      toast(error.message, "err");
    } finally {
      busy = false;
    }
  };

  const edit = () => {
    if (index >= clips.length) return;
    const clip = clips[index];
    acted = false;
    cleanup();
    closeModal();
    location.hash = `#/clips/${clip.id}`;
  };

  keyHandler = (event) => {
    if (modal.hidden) { cleanup(); return; }
    const tag = (event.target?.tagName || "").toLowerCase();
    if (["input", "textarea", "select"].includes(tag) || event.ctrlKey || event.metaKey || event.altKey) return;
    const key = (event.key || "").toLowerCase();
    if (key === "a") { event.preventDefault(); approve(); }
    else if (key === "r") { event.preventDefault(); reject(); }
    else if (key === "e") { event.preventDefault(); edit(); }
  };
  document.addEventListener("keydown", keyHandler);
  modal.addEventListener("klippd:modal-closed", () => {
    cleanup();
    if (acted) loadProject(projectId);
  }, { once: true });

  try {
    const rows = await api(`/workspaces/${state.workspaceId}/projects/${projectId}/clips`);
    clips = rows.filter((clip) => ["ready_for_review", "editing", "candidate", "rejected", "approved"].includes(clip.status) && !clip.suspended_at);
    if (!clips.length) {
      modalBody.innerHTML = `<div class="swipe-modal"><h2>Nothing to review</h2><p class="small muted" style="margin:8px 0 16px">There are no clips waiting for review in this project.</p><button class="btn primary" id="swipe-close">Close</button></div>`;
      document.getElementById("swipe-close")?.addEventListener("click", closeModal);
      return;
    }
    await renderCard();
  } catch (error) {
    modalBody.innerHTML = `<div class="swipe-modal"><h2>Could not load review</h2><p class="small muted" style="margin:8px 0 16px">${esc(error.message)}</p><button class="btn primary" id="swipe-close">Close</button></div>`;
    document.getElementById("swipe-close")?.addEventListener("click", closeModal);
  }
}

/* ------------------------------------------------------------ clip editor */
async function clipView(clipId) {
  stopPoll();
  let clip, versions;
  try {
    [clip, versions] = await Promise.all([
      api(`/clips/${clipId}`),
      api(`/clips/${clipId}/versions`),
    ]);
  } catch (error) {
    app.innerHTML = shell(`<div class="empty"><strong>Clip not found</strong>${esc(error.message)}</div>`, "#/projects");
    document.getElementById("signout")?.addEventListener("click", () => signOut());
    return;
  }
  const [connections, platforms] = await Promise.all([
    api(`/workspaces/${state.workspaceId}/social-connections`),
    api(`/workspaces/${state.workspaceId}/social-platforms`),
  ]);
  state.connections = connections;
  state.platforms = platforms;
  const requirements = await api(`/clips/${clipId}/requirements`).catch(() => null);

  const approved = clip.status === "approved";
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow"><a href="#/projects/${clip.project_id}" style="text-decoration:none">← Clips</a></div>
        <h1>${esc(clip.title)}</h1>
        <p class="sub">${fmtDuration(clip.duration_ms)} · ${esc(clip.aspect_ratio)} · ${clip.start_ms / 1000}s → ${clip.end_ms / 1000}s</p>
      </div>
      <div class="page-actions">
        ${clip.rendered_asset_id && !clip.suspended_at ? `<button class="btn ghost small" id="clip-export">Export clip</button><button class="btn ghost small" id="clip-copy">Copy caption</button>` : ""}
        ${badge(clip.status)}
      </div>
    </div>

    ${clip.suspended_at ? `
      <div class="card card-pad" style="margin-bottom:18px;border-color:var(--err)">
        <strong>This clip is suspended during a rights or safety review.</strong>
        <p class="small muted" style="margin-top:6px">Reason: ${esc(clip.suspension_reason || "Not given")}. Downloads and publishing are blocked until staff reverse the suspension.</p>
      </div>` : ""}

    <div class="grid two">
      <div class="stack">
        <div class="player" id="player">
          ${clip.rendered_asset_id ? `<div class="none">Loading preview…</div>` : `<div class="none">No rendered file yet. Save an edit below to render one.</div>`}
        </div>
        <div class="card card-pad">
          <h3>Review</h3>
          <p class="small muted" style="margin:6px 0 12px">Approval is recorded with your name and the clip version. Any edit that changes the video clears the approval.</p>
          <div class="row">
            <button class="btn primary" id="approve" ${["published"].includes(clip.status) ? "disabled" : ""}>Approve clip</button>
            <button class="btn ghost" id="reject" ${clip.status === "published" ? "disabled" : ""}>Reject</button>
            ${clip.approved_at ? `<button class="btn ghost" id="revoke">Revoke approval</button>` : ""}
          </div>
          ${clip.approved_at ? `<p class="tiny muted" style="margin-top:10px">Approved ${fmtDate(clip.approved_at)}${clip.approved_version_id === clip.current_version_id ? " · current version" : " · outdated version"}</p>` : ""}
        </div>
        <div class="card card-pad">
          <h3>Versions</h3>
          <div style="margin-top:10px" class="stack">
            ${versions.length === 0 ? `<p class="small muted">No versions yet.</p>` : versions.map((version) => `
              <div class="row small" style="border-bottom:1px dashed var(--line);padding-bottom:8px">
                <span style="flex:2">v${version.version_number}</span>
                <span class="muted" style="flex:2">${fmtDate(version.created_at)}</span>
                <span style="flex:1;text-align:right">${version.rendered_asset_id ? "rendered" : "pending"}</span>
              </div>`).join("")}
          </div>
        </div>
      </div>

      <div class="stack">
        <div class="card card-pad">
          <h3>Edit</h3>
          <form id="edit-form" style="margin-top:12px">
            <div class="field"><label for="e-title">Title</label><input class="input" id="e-title" value="${esc(clip.title)}" maxlength="200" /></div>
            <div class="row">
              <div class="field"><label for="e-start">Start (seconds)</label><input class="input" id="e-start" type="number" step="0.1" min="0" value="${clip.start_ms / 1000}" /></div>
              <div class="field"><label for="e-end">End (seconds)</label><input class="input" id="e-end" type="number" step="0.1" min="1" value="${clip.end_ms / 1000}" /></div>
            </div>
            <div class="row">
              <div class="field"><label for="e-aspect">Aspect ratio</label>
                <select class="select" id="e-aspect">${["9:16", "1:1", "16:9", "4:5"].map((ratio) => `<option ${clip.aspect_ratio === ratio ? "selected" : ""}>${ratio}</option>`).join("")}</select>
              </div>
              <div class="field"><label for="e-crop">Crop X <span class="hint">pixels from the left</span></label><input class="input" id="e-crop" type="number" min="0" placeholder="auto" /></div>
            </div>
            <div class="field"><label for="e-caption">Caption style</label><input class="input" id="e-caption" placeholder="default" /></div>
            <p class="tiny muted" style="margin-bottom:12px">A trim, aspect or crop change clears the approval and renders a new version.</p>
            <button class="btn" type="submit">Save and render</button>
          </form>
        </div>

        ${requirements?.campaign ? `
        <div class="card card-pad">
          <div class="row" style="align-items:center">
            <h3 style="flex:2">Campaign rules</h3>
            <span class="badge ${requirements.failed ? "bad" : "ok"}">${requirements.failed ? `${requirements.failed} failing` : "checks pass"}</span>
          </div>
          <p class="tiny muted" style="margin:6px 0 12px">${esc(requirements.campaign.name)} · ${requirements.campaign.min_len_s}–${requirements.campaign.max_len_s}s</p>
          <div class="stack" style="gap:8px">
            ${requirements.checks.map((check) => `
              <div class="row small" style="align-items:flex-start;gap:10px">
                <span style="flex:none;width:16px;color:${check.passed === true ? "var(--ok)" : check.passed === false ? "var(--err)" : "var(--muted)"}">${check.passed === true ? "✓" : check.passed === false ? "✕" : "–"}</span>
                <div style="flex:1"><strong>${esc(check.rule)}</strong><div class="tiny muted">${esc(check.detail)}</div></div>
              </div>`).join("")}
          </div>
          ${requirements.warnings.length ? `<p class="tiny" style="margin-top:10px;color:var(--warn)">${esc(requirements.warnings.join(" "))}</p>` : ""}
        </div>` : ""}

        <div class="card card-pad">
          <h3>Publish</h3>
          ${!approved ? `<p class="small muted" style="margin-top:8px">Approve this clip before you compose a post.</p>` : composeForm(clip, connections, platforms)}
        </div>
      </div>
    </div>`;

  mount(content, "#/projects");

  const player = document.getElementById("player");
  if (clip.rendered_asset_id && !clip.suspended_at) {
    if (state.lowData) {
      player.innerHTML = `<div class="none">Low-data mode is on. <button class="btn small" id="load-clip-preview">Load preview</button></div>`;
      document.getElementById("load-clip-preview")?.addEventListener("click", () => {
        loadVideoInto(player, clip.rendered_asset_id);
      });
    } else {
      await loadVideoInto(player, clip.rendered_asset_id);
    }
  } else if (clip.suspended_at) {
    player.innerHTML = `<div class="none">Preview blocked while this clip is suspended.</div>`;
  }

  document.getElementById("clip-export")?.addEventListener("click", () => {
    const safeName = String(clip.title || "klippd-clip").replace(/[^a-z0-9 _-]/gi, "").trim().replace(/\s+/g, "-") || "klippd-clip";
    exportClipAsset(clip.rendered_asset_id, `${safeName}.mp4`);
  });
  document.getElementById("clip-copy")?.addEventListener("click", () => copyText(clip.title || ""));

  document.getElementById("approve")?.addEventListener("click", async () => {
    try {
      await api(`/clips/${clip.id}/approve`, { method: "POST", body: { confirm: true, note: null } });
      toast("Clip approved.", "ok");
      clipView(clip.id);
    } catch (error) { toast(error.message, "err"); }
  });
  document.getElementById("reject")?.addEventListener("click", async () => {
    const reason = prompt("Why is this clip rejected? (optional)");
    if (reason === null) return;
    try {
      await api(`/clips/${clip.id}/reject`, { method: "POST", body: { reason: reason || null } });
      toast("Clip rejected.");
      clipView(clip.id);
    } catch (error) { toast(error.message, "err"); }
  });
  document.getElementById("revoke")?.addEventListener("click", async () => {
    try {
      await api(`/clips/${clip.id}/revoke-approval`, { method: "POST" });
      toast("Approval revoked.");
      clipView(clip.id);
    } catch (error) { toast(error.message, "err"); }
  });

  document.getElementById("edit-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const start = Math.round(Number(document.getElementById("e-start").value) * 1000);
    const end = Math.round(Number(document.getElementById("e-end").value) * 1000);
    if (end <= start) { toast("The end must be after the start.", "err"); return; }
    const body = {
      title: document.getElementById("e-title").value.trim() || clip.title,
      start_ms: start,
      end_ms: end,
      aspect_ratio: document.getElementById("e-aspect").value,
      caption_style: document.getElementById("e-caption").value || "default",
    };
    const crop = document.getElementById("e-crop").value;
    if (crop !== "") body.crop_x = Number(crop);
    try {
      await api(`/clips/${clip.id}`, { method: "PATCH", body });
      toast("Saved. A new render is queued if the video changed.", "ok");
      clipView(clip.id);
    } catch (error) { toast(error.message, "err"); }
  });

  wireComposer(clip);
}

function composeForm(clip, connections, platforms) {
  if (connections.length === 0) {
    const configured = platforms.filter((platform) => platform.configured);
    return `<p class="small muted" style="margin-top:8px">Connect an account first. ${configured.length ? "" : "No platform is configured on this server yet; add developer app keys to publish for real."}</p>
      <a class="btn small" href="#/connections" style="margin-top:10px">Connected accounts</a>`;
  }
  return `
    <form id="compose" style="margin-top:10px">
      <div class="field"><label for="c-account">Account</label>
        <select class="select" id="c-account">
          ${connections.map((connection) => `<option value="${connection.id}">${esc(connection.platform_key)} · ${esc(connection.account_handle || connection.account_display_name || connection.id)} (${esc(connection.connection_status)})</option>`).join("")}
        </select>
      </div>
      <div class="field"><label for="c-text">Post text</label><textarea class="textarea" id="c-text" maxlength="2200" placeholder="The one idea from this clip, in your voice."></textarea></div>
      <div class="field"><label for="c-tags">Hashtags <span class="hint">comma separated, no # needed</span></label><input class="input" id="c-tags" placeholder="podcast, product, growth" /></div>
      <div class="row">
        <div class="field"><label for="c-mode">Publish mode</label><select class="select" id="c-mode"><option value="">Platform default</option></select></div>
        <div class="field"><label for="c-when">Schedule <span class="hint">leave empty to publish now</span></label><input class="input" id="c-when" type="datetime-local" /></div>
      </div>
      <div id="preview-box" class="small" style="margin-bottom:12px"></div>
      <div class="row">
        <button type="button" class="btn ghost" id="preview-btn">Preview</button>
        <button class="btn primary" type="submit">Confirm and publish</button>
      </div>
      <label class="check" style="margin-top:12px"><input type="checkbox" id="c-confirm" /><span>I checked the account, the text and the clip version. This records who confirmed it and when.</span></label>
    </form>`;
}

function wireComposer(clip) {
  const form = document.getElementById("compose");
  if (!form) return;
  const account = document.getElementById("c-account");
  const text = document.getElementById("c-text");
  const tags = document.getElementById("c-tags");
  const mode = document.getElementById("c-mode");
  const when = document.getElementById("c-when");
  const box = document.getElementById("preview-box");

  const payload = () => ({
    connection_id: account.value,
    post_text: text.value,
    hashtags: tags.value.split(",").map((tag) => tag.trim()).filter(Boolean),
    publish_mode: mode.value || null,
  });

  document.getElementById("preview-btn").addEventListener("click", async () => {
    try {
      const preview = await api(`/clips/${clip.id}/publish-previews`, { method: "POST", body: payload() });
      mode.innerHTML = preview.publish_modes.map((item) => `<option value="${item}" ${preview.publish_mode === item ? "selected" : ""}>${item.replaceAll("_", " ")}</option>`).join("");
      box.innerHTML = `
        <div class="card card-pad" style="padding:14px">
          <div class="row small"><strong style="flex:2">${esc(preview.platform)}</strong><span class="muted" style="text-align:right">${preview.characters_used}${preview.character_limit ? ` / ${preview.character_limit}` : ""} characters</span></div>
          <p class="small" style="margin-top:10px;white-space:pre-wrap">${esc(preview.post_text || "(no text yet)")}</p>
          ${preview.warnings.length ? `<ul class="tiny muted" style="margin:10px 0 0 16px;padding:0">${preview.warnings.map((warning) => `<li>${esc(warning)}</li>`).join("")}</ul>` : ""}
        </div>`;
    } catch (error) { toast(error.message, "err"); }
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!document.getElementById("c-confirm").checked) { toast("Tick the confirmation box first.", "err"); return; }
    try {
      const body = payload();
      if (when.value) body.scheduled_at = new Date(when.value).toISOString();
      body.confirm = true;
      const post = await api(`/clips/${clip.id}/publish-confirmations`, { method: "POST", body });
      toast(post.status === "scheduled" ? "Scheduled. The worker will publish it on time." : "Confirmed. The publisher is queued.", "ok");
      location.hash = "#/publishing";
    } catch (error) { toast(error.message, "err"); }
  });
}

/* ------------------------------------------------------------ connections */
async function connectionsView() {
  stopPoll();
  const [platforms, connections] = await Promise.all([
    api(`/workspaces/${state.workspaceId}/social-platforms`),
    api(`/workspaces/${state.workspaceId}/social-connections`),
  ]);
  state.platforms = platforms;
  state.connections = connections;

  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Publishing</div>
        <h1>Connected accounts</h1>
        <p class="sub">Only an official sign-in creates a connection. If a platform is not configured on this server, Klippd says so instead of pretending.</p>
      </div>
    </div>

    <h2 style="margin-bottom:12px">Platforms</h2>
    <div class="grid two" style="margin-bottom:28px">
      ${platforms.map((platform) => `
        <div class="card card-pad">
          <div class="row" style="align-items:center">
            <h3 style="flex:2">${esc(platform.display_name)}</h3>
            ${platform.configured ? `<span class="badge ok">ready</span>` : `<span class="badge warn">not configured</span>`}
          </div>
          <p class="small muted" style="margin:10px 0">${esc(platform.setup_message || "Publishing and metrics are available through the official API.")}</p>
          <div class="row small muted">
            <span>Mode: ${esc(platform.capabilities.publish_mode)}</span>
            <span>Text limit: ${platform.capabilities.character_limit ?? "—"}</span>
          </div>
          <div style="margin-top:14px">
            <button class="btn ${platform.configured ? "primary" : "ghost"}" data-connect="${platform.key}" ${platform.configured ? "" : "disabled"}>Connect ${esc(platform.display_name)}</button>
          </div>
        </div>`).join("")}
    </div>

    <h2 style="margin-bottom:12px">Accounts</h2>
    <div class="card">
      ${connections.length === 0 ? `<div class="empty"><strong>No accounts connected</strong>Connect a platform above. Every post needs a real, working connection.</div>` : `
        <table>
          <thead><tr><th>Account</th><th>Platform</th><th>Status</th><th>Scopes</th><th>Last sync</th><th></th></tr></thead>
          <tbody>
            ${connections.map((connection) => `
              <tr>
                <td><strong>${esc(connection.account_handle || connection.account_display_name || "Unknown")}</strong><div class="tiny muted">${esc(connection.account_type || "")}</div></td>
                <td>${esc(connection.platform_key)}</td>
                <td>${badge(connection.connection_status)}${connection.last_error_message ? `<div class="tiny inline-err">${esc(connection.last_error_message)}</div>` : ""}</td>
                <td class="tiny">${esc(connection.granted_scopes.join(", ") || "—")}</td>
                <td class="tiny">${connection.last_successful_sync_at ? fmtDate(connection.last_successful_sync_at) : "Never"}</td>
                <td>
                  <div class="actions" style="display:flex;gap:6px;flex-wrap:wrap">
                    <button class="btn ghost small" data-refresh="${connection.id}">Reconnect</button>
                    <button class="btn ghost small" data-sync="${connection.id}">Sync metrics</button>
                    <button class="btn danger small" data-disconnect="${connection.id}">Disconnect</button>
                  </div>
                </td>
              </tr>`).join("")}
          </tbody>
        </table>`}
    </div>`;

  mount(content, "#/connections");

  document.querySelectorAll("[data-connect]").forEach((button) => button.addEventListener("click", async () => {
    try {
      const result = await api(`/workspaces/${state.workspaceId}/social-connections/${button.dataset.connect}/authorize`, { method: "POST" });
      window.location.href = result.authorization_url;
    } catch (error) { toast(error.message, "err"); }
  }));

  document.querySelectorAll("[data-refresh]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/social-connections/${button.dataset.refresh}/refresh`, { method: "POST" });
      toast("Authorization refreshed.", "ok");
      connectionsView();
    } catch (error) { toast(error.message, "err"); }
  }));

  document.querySelectorAll("[data-sync]").forEach((button) => button.addEventListener("click", async () => {
    try {
      const result = await api(`/social-connections/${button.dataset.sync}/sync`, { method: "POST" });
      toast(`${result.enqueued} sync job(s) queued.`, "ok");
    } catch (error) { toast(error.message, "err"); }
  }));

  document.querySelectorAll("[data-disconnect]").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("Disconnect this account? Stored access is removed.")) return;
    try {
      await api(`/social-connections/${button.dataset.disconnect}`, { method: "DELETE" });
      toast("Account disconnected.");
      connectionsView();
    } catch (error) { toast(error.message, "err"); }
  }));
}

/* --------------------------------------------------------------- publishing */
async function publishingView() {
  stopPoll();
  const posts = await api(`/social-posts?workspace_id=${state.workspaceId}&limit=100`);
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Publishing</div>
        <h1>Publish queue</h1>
        <p class="sub">A post moves from queued to published only when the platform says so. If the result is unclear, reconcile before any retry.</p>
      </div>
      <div class="page-actions"><button class="btn ghost" id="refresh-posts">Refresh</button></div>
    </div>
    <div class="card">
      ${posts.length === 0 ? `<div class="empty"><strong>Nothing published yet</strong>Approve a clip, then confirm a post for one connected account.</div>` : `
        <table>
          <thead><tr><th>Platform</th><th>Text</th><th>Status</th><th>When</th><th></th></tr></thead>
          <tbody>
            ${posts.map((post) => `
              <tr>
                <td>${esc(post.platform)}<div class="tiny muted">${esc(post.publish_mode)}</div></td>
                <td style="max-width:320px"><div class="small">${esc(post.post_text.slice(0, 140))}${post.post_text.length > 140 ? "…" : ""}</div>
                  ${post.platform_post_url ? `<a class="tiny" href="${esc(post.platform_post_url)}" target="_blank" rel="noreferrer">Open post</a>` : ""}
                  ${post.last_error_message ? `<div class="tiny inline-err">${esc(post.last_error_message)}</div>` : ""}
                </td>
                <td>${badge(post.status)}</td>
                <td class="tiny">${post.scheduled_at ? `Scheduled ${fmtDate(post.scheduled_at)}` : post.published_at ? fmtDate(post.published_at) : fmtDate(post.created_at)}</td>
                <td>
                  <div style="display:flex;gap:6px;flex-wrap:wrap">
                    ${["queued", "scheduled"].includes(post.status) ? `<button class="btn ghost small" data-cancel="${post.id}">Cancel</button>` : ""}
                    ${post.status === "failed" ? `<button class="btn ghost small" data-retry="${post.id}">Retry</button>` : ""}
                    ${post.status === "outcome_unknown" ? `<button class="btn ghost small" data-resolve="${post.id}">Check outcome</button>` : ""}
                    ${["processing", "submitting", "awaiting_platform_action", "failed"].includes(post.status) ? `<button class="btn ghost small" data-reconcile="${post.id}">Reconcile</button>` : ""}
                  </div>
                </td>
              </tr>`).join("")}
          </tbody>
        </table>`}
    </div>`;

  mount(content, "#/publishing");
  document.getElementById("refresh-posts").addEventListener("click", publishingView);

  document.querySelectorAll("[data-cancel]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/social-posts/${button.dataset.cancel}/cancel`, { method: "POST" });
      toast("Post cancelled.");
      publishingView();
    } catch (error) { toast(error.message, "err"); }
  }));
  document.querySelectorAll("[data-retry]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/social-posts/${button.dataset.retry}/retry`, { method: "POST" });
      toast("Retry queued.");
      publishingView();
    } catch (error) { toast(error.message, "err"); }
  }));
  document.querySelectorAll("[data-reconcile]").forEach((button) => button.addEventListener("click", async () => {
    try {
      const post = await api(`/social-posts/${button.dataset.reconcile}/reconcile`, { method: "POST" });
      toast(`Platform says: ${post.status}.`, "ok");
      publishingView();
    } catch (error) { toast(error.message, "err"); }
  }));
  document.querySelectorAll("[data-resolve]").forEach((button) => button.addEventListener("click", async () => {
    const published = confirm("Open the account and check. Is the post published?\n\nOK = yes, it is there. Cancel = no, it is not there.");
    let postUrl = null;
    if (published) {
      postUrl = prompt("Paste the post link (optional).") || null;
    }
    try {
      await api(`/social-posts/${button.dataset.resolve}/resolve`, {
        method: "POST",
        body: { published, post_url: postUrl, confirm: true },
      });
      toast(published ? "Marked as published." : "Marked as not published. A retry is now safe.", "ok");
      publishingView();
    } catch (error) { toast(error.message, "err"); }
  }));
}

/* ---------------------------------------------------------------- analytics */
async function analyticsView() {
  stopPoll();
  const days = Number(localStorage.getItem("klippd.days") || 28);
  const start = new Date(Date.now() - days * 86400000).toISOString();
  let overview, accounts, posts;
  try {
    [overview, accounts, posts] = await Promise.all([
      api(`/workspaces/${state.workspaceId}/analytics/overview?start=${encodeURIComponent(start)}`),
      api(`/workspaces/${state.workspaceId}/analytics/accounts?start=${encodeURIComponent(start)}`),
      api(`/social-posts?workspace_id=${state.workspaceId}&status=published&limit=100`),
    ]);
  } catch (error) {
    toast(error.message, "err");
    overview = { total_posts: 0, published_posts: 0, total_views: null, total_likes: null, total_comments: null, total_shares: null, accounts: 0, connections_needing_attention: 0, metrics_available: [], unavailable_notes: [error.message] };
    accounts = [];
    posts = [];
  }

  const tile = (label, value, foot = "") => `
    <div class="tile">
      <div class="label">${label}</div>
      ${value == null ? `<div class="value na">Not available</div>` : `<div class="value">${fmtNumber(value)}</div>`}
      ${foot ? `<div class="foot">${esc(foot)}</div>` : ""}
    </div>`;

  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Analytics</div>
        <h1>What the platforms returned</h1>
        <p class="sub">A blank metric means the platform does not expose it. Klippd never shows zero for a missing number.</p>
      </div>
      <div class="page-actions">
        <select class="select" id="days" style="width:auto">
          ${[7, 28, 90].map((value) => `<option value="${value}" ${value === days ? "selected" : ""}>Last ${value} days</option>`).join("")}
        </select>
        <button class="btn ghost" id="export-analytics">Export CSV</button>
      </div>
    </div>

    <div class="tiles" style="margin-bottom:20px">
      ${tile("Posts", overview.total_posts, `${overview.published_posts} published`)}
      ${tile("Views", overview.total_views)}
      ${tile("Likes", overview.total_likes)}
      ${tile("Comments", overview.total_comments)}
      ${tile("Shares", overview.total_shares)}
      ${tile("Accounts", overview.accounts, `${overview.connections_needing_attention} need attention`)}
    </div>

    <div class="grid two">
      <div class="card card-pad">
        <h2>Accounts</h2>
        ${accounts.length === 0 ? `<p class="small muted" style="margin-top:10px">No accounts are connected, so there is nothing to sync.</p>` : accounts.map((account) => `
          <div style="padding:14px 0;border-bottom:1px dashed var(--line)">
            <div class="row" style="align-items:center">
              <strong style="flex:2">${esc(account.account_handle || account.platform)}</strong>
              <span class="small">${account.current_followers == null ? "Followers: not available" : `${fmtNumber(account.current_followers)} followers`}</span>
            </div>
            <div class="tiny muted" style="margin-top:4px">
              ${account.follower_change == null ? "Change: not available" : `Change: ${account.follower_change >= 0 ? "+" : ""}${fmtNumber(account.follower_change)}`}
              · ${account.last_successful_sync_at ? `Synced ${fmtDate(account.last_successful_sync_at)}` : "Never synced"}
              ${account.stale ? `<span class="badge warn" style="margin-left:6px">stale</span>` : ""}
            </div>
            <div class="bars">
              ${(account.series || []).slice(-24).map((point) => {
                const values = account.series.map((item) => item.follower_count || 0);
                const max = Math.max(...values, 1);
                const height = Math.round(((point.follower_count || 0) / max) * 120);
                return `<div class="bar" style="height:${Math.max(2, height)}px" title="${esc(fmtDate(point.captured_at))}: ${fmtNumber(point.follower_count ?? 0)}"></div>`;
              }).join("") || `<span class="small muted">No snapshots yet.</span>`}
            </div>
          </div>`).join("")}
      </div>

      <div class="card card-pad">
        <h2>Published posts</h2>
        ${posts.length === 0 ? `<p class="small muted" style="margin-top:10px">No published posts in this range.</p>` : `
          <div class="stack" style="margin-top:10px" id="post-metrics">
            ${posts.map((post) => `
              <div class="row small" style="border-bottom:1px dashed var(--line);padding-bottom:10px;align-items:center">
                <div style="flex:3">
                  <strong>${esc(post.platform)}</strong>
                  <div class="tiny muted">${esc(post.post_text.slice(0, 60))}</div>
                </div>
                <div style="flex:2;text-align:right">
                  <span class="mono tiny">Loading…</span>
                </div>
                <button class="btn ghost small" data-metrics="${post.id}">Refresh</button>
              </div>`).join("")}
          </div>`}
        <div class="divider"></div>
        <h3>Notes</h3>
        <ul class="small muted" style="margin:8px 0 0 18px;padding:0">
          ${overview.unavailable_notes.map((note) => `<li>${esc(note)}</li>`).join("")}
        </ul>
      </div>
    </div>`;

  mount(content, "#/analytics");

  document.getElementById("days").addEventListener("change", (event) => {
    localStorage.setItem("klippd.days", event.target.value);
    analyticsView();
  });
  document.getElementById("export-analytics").addEventListener("click", () => {
    download(`/workspaces/${state.workspaceId}/analytics/export`, "klippd-analytics.csv");
  });

  const loadMetrics = async (postId) => {
    const card = document.querySelector(`[data-metrics="${postId}"]`)?.parentElement;
    if (!card) return;
    const slot = card.querySelector("div:nth-child(2)");
    try {
      const data = await api(`/social-posts/${postId}/metrics`);
      const metrics = data.metrics || {};
      const names = [["views", "views"], ["likes", "likes"], ["comments", "comments"], ["shares", "shares"]];
      slot.innerHTML = names.map(([key, label]) =>
        metrics[key] == null ? `<div class="tiny muted">${label}: not available</div>` : `<div class="tiny">${fmtNumber(metrics[key])} ${label}</div>`
      ).join("");
    } catch (error) {
      slot.innerHTML = `<div class="tiny inline-err">${esc(error.message)}</div>`;
    }
  };

  document.querySelectorAll("[data-metrics]").forEach((button) => {
    button.addEventListener("click", () => loadMetrics(button.dataset.metrics));
    loadMetrics(button.dataset.metrics);
  });
}

/* ----------------------------------------------------------------- settings */
async function settingsView() {
  stopPoll();
  const workspace = state.workspaces.find((entry) => entry.workspace.id === state.workspaceId)?.workspace;

  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Account</div>
        <h1>Settings</h1>
        <p class="sub">Your data and your exports. Server state lives in the staff Admin area, not here.</p>
      </div>
    </div>

    <div class="grid two">
      <div class="card card-pad">
        <h2>Account</h2>
        <p class="small" style="margin-top:10px"><strong>${esc(state.me?.display_name || "")}</strong><br />${esc(state.me?.email || "")}</p>
        <p class="tiny muted" style="margin-top:6px">Workspace: ${esc(workspace?.name || "")} · role ${esc(state.role)}</p>
        <div class="divider"></div>
        <h3>Export</h3>
        <p class="small muted" style="margin:6px 0 12px">JSON with projects, clips, posts, metrics, approvals and the audit log. Provider secrets are never included.</p>
        <div class="row">
          <button class="btn ghost" id="export-workspace">Export workspace</button>
          <button class="btn ghost" id="export-account">Export account</button>
        </div>
        <div class="divider"></div>
        <h3>Delete account</h3>
        <p class="small muted" style="margin:6px 0 12px">This purges the workspaces you own, removes your files and signs you out. It cannot be undone.</p>
        <div class="row">
          <input class="input" id="delete-password" type="password" placeholder="Your password" autocomplete="current-password" />
          <button class="btn danger" id="delete-account">Delete my account</button>
        </div>
      </div>

      <div class="card card-pad">
        <h2>Review</h2>
        <p class="small muted" style="margin:6px 0 12px">Tell other clippers how Klippd worked for you. Optional. You need at least one exported clip. A person reads every review before it appears.</p>
        <div id="settings-review"></div>
      </div>

      <div class="card card-pad">
        <h2>Workspace</h2>
        <p class="small" style="margin-top:10px"><strong>${esc(workspace?.name || "")}</strong></p>
        <p class="tiny muted" style="margin-top:6px">Your role: ${esc(state.role)}</p>
        <div class="divider"></div>
        <h3>Export</h3>
        <p class="small muted" style="margin:6px 0 12px">Every project, clip, post, metric, approval and audit row in this workspace. Provider secrets are never included.</p>
        <button class="btn ghost" id="export-workspace">Export workspace</button>
        <div class="divider"></div>
        <h3>Delete workspace data</h3>
        <p class="small muted" style="margin:6px 0 12px">Owner only. Removes every project, post, metric and file in this workspace.</p>
        <button class="btn danger" id="purge-workspace">Delete workspace data</button>
        <div class="divider"></div>
        <h3>Server operations</h3>
        <p class="small muted" style="margin-top:8px">Queue depth, workers, failed jobs and user lookup live in the staff Admin area only. User settings never show server state.</p>
        ${state.me?.is_staff ? `<a class="btn ghost small" href="#/admin" style="margin-top:12px">Open Admin</a>` : ""}
      </div>
    </div>`;

  mount(content, "#/settings");

  document.getElementById("export-workspace").addEventListener("click", () => {
    download(`/workspaces/${state.workspaceId}/export`, "klippd-workspace.json");
  });
  document.getElementById("export-account").addEventListener("click", () => {
    download("/account/export", "klippd-account.json");
  });
  document.getElementById("delete-account").addEventListener("click", async () => {
    const password = document.getElementById("delete-password").value;
    if (!password) { toast("Type your password first.", "err"); return; }
    if (!confirm("Delete your account and every workspace you own? This cannot be undone.")) return;
    try {
      await api("/account", { method: "DELETE", body: { password, confirm: true } });
      toast("Account deleted.");
      signOut();
    } catch (error) { toast(error.message, "err"); }
  });
  void loadSettingsReview();
  document.getElementById("purge-workspace").addEventListener("click", async () => {
    if (!confirm("Delete all data in this workspace? This cannot be undone.")) return;
    try {
      await api(`/workspaces/${state.workspaceId}/purge`, { method: "POST", body: { confirm: true } });
      toast("Workspace data deleted.");
      localStorage.removeItem("klippd.workspace");
      state.workspaceId = "";
      await bootstrap();
      location.hash = "#/projects";
      render();
    } catch (error) { toast(error.message, "err"); }
  });
}

async function loadSettingsReview() {
  const box = document.getElementById("settings-review");
  if (!box) return;
  let data;
  try {
    data = await api("/reviews/mine");
  } catch (error) {
    box.innerHTML = `<p class="small inline-err">${esc(error.message)}</p>`;
    return;
  }
  const r = data.review;
  if (!data.eligible && !r) {
    box.innerHTML = `<p class="small muted">You can write a review after you export your first clip.</p>`;
    return;
  }
  box.innerHTML = `
    ${r ? `<p class="small" style="margin-bottom:12px">${badge(r.status)} <span class="muted">Last sent ${fmtDate(r.updated_at)}</span></p>` : ""}
    ${reviewFormMarkup(r)}`;
  wireReviewForm(box, loadSettingsReview);
}

/* -------------------------------------------------------------------- admin */
async function adminReviewsView() {
  stopPoll();
  if (!state.me?.is_staff) { location.hash = "#/projects"; return; }
  const rows = await api("/admin/reviews?limit=100");
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow"><a href="#/admin" style="text-decoration:none">← Operations</a></div>
        <h1>Reviews</h1>
        <p class="sub">Every review waits here for a person. Approve a review to show it on the landing page. The landing page hides the whole section while no review is approved.</p>
      </div>
      <div class="page-actions"><button class="btn ghost" id="admin-reviews-refresh">Refresh</button></div>
    </div>
    ${rows.length === 0 ? `<div class="card"><div class="empty"><strong>No reviews yet</strong>Reviews appear here after a signed-in user exports a clip and sends one.</div></div>` : `
      <div class="stack">
        ${rows.map((review) => `
          <article class="card card-pad">
            <div class="row" style="align-items:flex-start">
              <div style="flex:3">
                <div>${badge(review.status)} <strong>${esc(review.name)}</strong>${review.descriptor ? ` <span class="muted">· ${esc(review.descriptor)}</span>` : ""}${Number(review.rating) ? ` · ${esc("★".repeat(Number(review.rating)) + "☆".repeat(5 - Number(review.rating)))}` : ""}</div>
                <div class="tiny muted" style="margin-top:4px">${esc(review.user_email || "Deleted user")} · sent ${fmtDate(review.created_at)}${review.consent_show_name ? "" : " · name hidden on the site"}</div>
                <p style="margin-top:10px;white-space:pre-wrap">${esc(review.text)}</p>
                ${review.decided_at ? `<p class="tiny muted" style="margin-top:8px">Decided ${fmtDate(review.decided_at)}${review.decided_by_name ? ` by ${esc(review.decided_by_name)}` : ""}</p>` : ""}
              </div>
              <div class="row" style="flex:0 0 auto;gap:8px">
                ${review.status !== "approved" ? `<button class="btn small" data-review-approve="${esc(review.id)}">Approve</button>` : ""}
                ${review.status !== "rejected" ? `<button class="btn ghost small" data-review-reject="${esc(review.id)}">Reject</button>` : ""}
              </div>
            </div>
          </article>`).join("")}
      </div>`}`;
  mount(content, "#/admin");
  document.getElementById("admin-reviews-refresh").addEventListener("click", adminReviewsView);
  document.querySelectorAll("[data-review-approve]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/admin/reviews/${encodeURIComponent(button.dataset.reviewApprove)}`, { method: "PATCH", body: { status: "approved" } });
      toast("Review approved. It is on the landing page.", "ok");
      adminReviewsView();
    } catch (error) { toast(error.message, "err"); }
  }));
  document.querySelectorAll("[data-review-reject]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/admin/reviews/${encodeURIComponent(button.dataset.reviewReject)}`, { method: "PATCH", body: { status: "rejected" } });
      toast("Review rejected.", "ok");
      adminReviewsView();
    } catch (error) { toast(error.message, "err"); }
  }));
}

async function adminView() {
  stopPoll();
  if (!state.me?.is_staff) { location.hash = "#/projects"; return; }
  const [status, jobs, users] = await Promise.all([
    api("/admin/status"),
    api("/admin/jobs?limit=60"),
    api("/admin/users?limit=25"),
  ]);
  const tile = (label, value, foot = "") => `
    <div class="tile">
      <div class="label">${label}</div>
      <div class="value">${value}</div>
      ${foot ? `<div class="foot">${esc(foot)}</div>` : ""}
    </div>`;
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Staff only</div>
        <h1>Operations</h1>
        <p class="sub">Queue depth, workers, failed and stuck jobs, contact inbox, media access log and user lookup. Normal users never see this page.</p>
      </div>
      <div class="page-actions"><a class="btn ghost" href="#/admin/reviews">Reviews</a><a class="btn ghost" href="#/admin/contact-requests">Contact inbox</a><span class="badge ${status.status === "ok" ? "ok" : "warn"}">${esc(status.status)}</span><button class="btn ghost" id="admin-refresh">Refresh</button></div>
    </div>

    ${status.storage?.warning ? `
      <div class="card card-pad" style="margin-bottom:20px;border-color:var(--warn)">
        <strong>${status.storage.warning === "full" ? "Storage is full. New uploads are blocked." : `Storage is at ${status.storage.percent}% of the ${status.storage.limit_mb} MB free limit.`}</strong>
        <p class="small muted" style="margin-top:6px">Delete old projects or clips to free space. This is the app storage allowance for the free beta.</p>
      </div>` : ""}

    <div class="tiles" style="margin-bottom:24px">
      ${tile("Users", status.users)}
      ${tile("Workspaces", status.workspaces)}
      ${tile("Jobs waiting", status.queue.pending, `${status.queue.running} running`)}
      ${tile("Jobs failed", status.queue.failed)}
      ${tile("Workers alive", `${status.workers.active} / ${status.workers.workers.length}`, status.workers.workers.length ? "" : "start the worker")}
      ${tile("Unknown publish", status.publishing.outcome_unknown, "needs a person to check")}
      ${tile("Storage", status.storage?.limit_bytes ? `${(status.storage.used_bytes / 1048576).toFixed(0)} / ${status.storage.limit_mb} MB` : `${((status.storage?.used_bytes || 0) / 1048576).toFixed(0)} MB`, status.storage?.warning === "full" ? "full - uploads blocked" : status.storage?.warning === "near_limit" ? `${status.storage.percent}% of free limit` : `${status.storage?.percent ?? 0}% used`)}
    </div>

    <div class="grid two">
      <div class="card card-pad">
        <h2>Failed and stuck jobs</h2>
        ${status.failed_jobs.length === 0 && status.stuck_jobs.length === 0 ? `<p class="empty" style="padding:24px 0">No failed or stuck jobs.</p>` : `
          <table style="margin-top:12px"><thead><tr><th>Job</th><th>Workspace</th><th>Error</th><th></th></tr></thead><tbody>
            ${[...status.stuck_jobs, ...status.failed_jobs].map((job) => `
              <tr>
                <td>${esc(job.job_type.replaceAll("_", " "))}<div class="tiny muted">${esc(job.status)} · attempt ${job.attempt_count}</div></td>
                <td class="tiny">${esc(job.workspace_name || job.workspace_id.slice(0, 8))}</td>
                <td class="tiny">${esc(job.error_message || "No message")}</td>
                <td><button class="btn ghost small" data-admin-retry="${job.id}">Retry</button></td>
              </tr>`).join("")}
          </tbody></table>`}
      </div>

      <div class="card card-pad">
        <h2>User lookup</h2>
        <div class="row" style="margin-top:12px">
          <input class="input" id="admin-user-q" placeholder="Email or name" />
          <button class="btn small ghost" id="admin-user-search">Search</button>
        </div>
        <div id="admin-users" style="margin-top:12px">
          ${users.map((user) => `
            <div class="row small" style="align-items:center;border-bottom:1px dashed var(--line);padding:9px 0">
              <div style="flex:3"><strong>${esc(user.display_name)}</strong><div class="tiny muted">${esc(user.email)} · ${user.workspaces} workspace(s)</div></div>
              <button class="btn ghost small" data-staff="${user.id}" data-staff-current="${user.is_staff}">${user.is_staff ? "Remove staff" : "Make staff"}</button>
            </div>`).join("")}
        </div>
        <p class="tiny muted" style="margin-top:10px">Staff access is for the server operator. It is not a workspace role.</p>
      </div>
    </div>

    <div class="grid two" style="margin-top:24px">
      <div class="card card-pad">
        <h2>Staff media access</h2>
        <p class="small muted" style="margin:6px 0 12px">Staff must type a reason before opening a user's media. The reason is stored in the audit log and shown below.</p>
        <form id="admin-media-form" class="stack">
          <div class="field"><label for="admin-media-asset">Asset id</label><input class="input" id="admin-media-asset" required placeholder="Asset id" /></div>
          <div class="field"><label for="admin-media-reason">Reason</label><input class="input" id="admin-media-reason" required minlength="2" maxlength="1000" placeholder="Why you need to open this media" /></div>
          <button class="btn small" type="submit">Open media with reason</button>
        </form>
        <div id="admin-media-result" class="small" style="margin-top:10px"></div>
        <div style="margin-top:14px">
          ${(status.staff_media_access || []).length === 0 ? `<p class="small muted">No staff media access recorded.</p>` : status.staff_media_access.map((item) => `
            <div class="row small" style="border-bottom:1px dashed var(--line);padding:8px 0">
              <div style="flex:3"><strong>${esc(item.actor_name || item.actor_user_id || "staff")}</strong><div class="tiny muted">${esc(item.asset_id || "")} · ${fmtDate(item.created_at)}</div></div>
              <div class="tiny" style="flex:2">${esc(item.reason || "")}</div>
            </div>`).join("")}
        </div>
      </div>

      <div class="card card-pad">
        <h2>Contact inbox summary</h2>
        <p class="small muted" style="margin:8px 0 14px">Public takedown, privacy and general requests. Names, reply contacts and descriptions stay private to staff.</p>
        <a class="btn small" href="#/admin/contact-requests">Open contact inbox</a>
      </div>
    </div>

    <div class="card" style="margin-top:24px">
      <h2 style="padding:20px 20px 0">Recent jobs</h2>
      <table style="margin-top:12px"><thead><tr><th>Type</th><th>Status</th><th>Workspace</th><th>Created</th><th></th></tr></thead><tbody>
        ${jobs.slice(0, 40).map((job) => `
          <tr>
            <td>${esc(job.job_type.replaceAll("_", " "))}</td>
            <td>${badge(job.status)}</td>
            <td class="tiny">${esc(job.workspace_name || job.workspace_id.slice(0, 8))}</td>
            <td class="tiny">${fmtDate(job.created_at)}</td>
            <td>${["failed", "running"].includes(job.status) ? `<button class="btn ghost small" data-admin-retry="${job.id}">Retry</button>` : ""}</td>
          </tr>`).join("")}
      </tbody></table>
    </div>`;

  mount(content, "#/admin");
  document.getElementById("admin-refresh").addEventListener("click", adminView);
  document.getElementById("admin-media-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const assetId = document.getElementById("admin-media-asset").value.trim();
    const reason = document.getElementById("admin-media-reason").value.trim();
    try {
      const result = await api(`/admin/assets/${encodeURIComponent(assetId)}/access`, { method: "POST", body: { reason } });
      const box = document.getElementById("admin-media-result");
      box.replaceChildren();
      const link = document.createElement("a");
      link.href = result.url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "Open signed media link";
      box.appendChild(link);
      toast("Access recorded in the audit log.", "ok");
    } catch (error) { toast(error.message, "err"); }
  });
  document.querySelectorAll("[data-admin-retry]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/admin/jobs/${button.dataset.adminRetry}/retry`, { method: "POST" });
      toast("Job queued again.", "ok");
      adminView();
    } catch (error) { toast(error.message, "err"); }
  }));
  document.querySelectorAll("[data-staff]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/admin/users/${button.dataset.staff}/staff`, {
        method: "PATCH",
        body: { is_staff: button.dataset.staffCurrent !== "true" },
      });
      toast("Staff access updated.", "ok");
      adminView();
    } catch (error) { toast(error.message, "err"); }
  }));
  const search = async () => {
    const q = document.getElementById("admin-user-q").value.trim();
    try {
      const rows = await api(`/admin/users?limit=25${q ? `&q=${encodeURIComponent(q)}` : ""}`);
      document.getElementById("admin-users").innerHTML = rows.length ? rows.map((user) => `
        <div class="row small" style="align-items:center;border-bottom:1px dashed var(--line);padding:9px 0">
          <div style="flex:3"><strong>${esc(user.display_name)}</strong><div class="tiny muted">${esc(user.email)}</div></div>
          <span class="badge ${user.is_staff ? "ok" : ""}">${user.is_staff ? "staff" : "user"}</span>
        </div>`).join("") : `<p class="small muted">No user matches.</p>`;
    } catch (error) { toast(error.message, "err"); }
  };
  document.getElementById("admin-user-search").addEventListener("click", search);
  document.getElementById("admin-user-q").addEventListener("keydown", (event) => { if (event.key === "Enter") search(); });
}

/* ------------------------------------------------------- admin contact inbox */
async function adminContactRequestsView(requestId) {
  stopPoll();
  if (!state.me?.is_staff) { location.hash = "#/projects"; return; }

  if (requestId) {
    let item;
    try {
      item = await api(`/admin/contact-requests/${encodeURIComponent(requestId)}`);
    } catch (error) {
      app.innerHTML = shell(`<div class="empty"><strong>Request not found</strong>${esc(error.message)}</div>`, "#/admin");
      document.getElementById("signout")?.addEventListener("click", () => signOut());
      return;
    }
    const statuses = ["new", "in_review", "actioned", "rejected", "closed"];
    const content = `
      <div class="page-head">
        <div>
          <div class="eyebrow"><a href="#/admin/contact-requests" style="text-decoration:none">← Contact inbox</a></div>
          <h1>${esc(item.reference)}</h1>
          <p class="sub">${esc(item.type)} · received ${fmtDate(item.created_at)} · updated ${fmtDate(item.updated_at)}</p>
        </div>
        <div class="page-actions">${badge(item.status)}<a class="btn ghost" href="#/admin">Operations</a></div>
      </div>

      <div class="grid two">
        <div class="card card-pad">
          <h2>Request details</h2>
          <div class="stack small" style="margin-top:12px">
            <div><strong>Name</strong><div>${esc(item.name)}</div></div>
            <div><strong>Reply contact (private)</strong><div>${esc(item.reply_contact)}</div></div>
            <div><strong>Description</strong><div style="white-space:pre-wrap">${esc(item.description)}</div></div>
            ${item.content_link_or_clip_id ? `<div><strong>Content link or clip id</strong><div>${esc(item.content_link_or_clip_id)}</div></div>` : ""}
            ${item.relationship ? `<div><strong>Relationship to content</strong><div style="white-space:pre-wrap">${esc(item.relationship)}</div></div>` : ""}
            ${item.type === "takedown" ? `<div><strong>Good-faith statement</strong><div>${item.good_faith ? "Confirmed" : "Not confirmed"}</div></div><div><strong>Typed signature</strong><div>${esc(item.signature || "")}</div></div>` : ""}
            <div><strong>Handled by</strong><div>${esc(item.handled_by_name || "Unassigned")}</div></div>
          </div>
        </div>

        <div class="card card-pad">
          <h2>Handle request</h2>
          <form id="cr-update" class="stack" style="margin-top:12px">
            <div class="field"><label for="cr-status">Status</label>
              <select class="select" id="cr-status">${statuses.map((status) => `<option value="${status}" ${item.status === status ? "selected" : ""}>${status.replaceAll("_", " ")}</option>`).join("")}</select>
            </div>
            <div class="field"><label for="cr-staff-notes">Staff notes (private)</label><textarea class="textarea" id="cr-staff-notes" maxlength="5000">${esc(item.staff_notes || "")}</textarea></div>
            <div class="field"><label for="cr-resolution">Resolution note (public status lookup)</label><textarea class="textarea" id="cr-resolution" maxlength="5000">${esc(item.resolution_note || "")}</textarea></div>
            <button class="btn primary" type="submit">Save changes</button>
          </form>

          <div class="divider"></div>
          <h3>Suspend content</h3>
          <p class="tiny muted" style="margin:6px 0 10px">A suspended clip or project cannot be downloaded or published. The reason is recorded in the audit log.</p>
          <form id="cr-suspend" class="stack">
            <div class="row">
              <div class="field"><label for="cr-target-type">Type</label><select class="select" id="cr-target-type"><option value="clip">Clip</option><option value="project">Project</option></select></div>
              <div class="field"><label for="cr-target-id">Target id</label><input class="input" id="cr-target-id" value="${esc(item.content_link_or_clip_id || "")}" required /></div>
            </div>
            <div class="field"><label for="cr-suspend-reason">Reason</label><input class="input" id="cr-suspend-reason" required minlength="2" maxlength="1000" /></div>
            <button class="btn danger" type="submit">Suspend now</button>
          </form>
          <div class="divider"></div>
          <h3>Reverse suspension</h3>
          <form id="cr-reverse" class="stack" style="margin-top:8px">
            <div class="row">
              <div class="field"><label for="cr-reverse-type">Type</label><select class="select" id="cr-reverse-type"><option value="clip">Clip</option><option value="project">Project</option></select></div>
              <div class="field"><label for="cr-reverse-id">Target id</label><input class="input" id="cr-reverse-id" value="${esc(item.content_link_or_clip_id || "")}" required /></div>
            </div>
            <div class="field"><label for="cr-reverse-reason">Reason (optional)</label><input class="input" id="cr-reverse-reason" maxlength="1000" /></div>
            <button class="btn ghost" type="submit">Reverse suspension</button>
          </form>
        </div>
      </div>

      <div class="card" style="margin-top:24px">
        <h2 style="padding:20px 20px 0">Audit history</h2>
        <table style="margin-top:12px"><thead><tr><th>Action</th><th>By</th><th>Details</th><th>When</th></tr></thead><tbody>
          ${item.events.map((event) => `
            <tr>
              <td>${esc(event.action.replaceAll("_", " ").replaceAll(".", " · "))}</td>
              <td class="tiny">${esc(event.actor_name || "Public")}</td>
              <td class="tiny" style="white-space:pre-wrap">${esc(JSON.stringify(event.details || {}))}</td>
              <td class="tiny">${fmtDate(event.created_at)}</td>
            </tr>`).join("")}
        </tbody></table>
      </div>`;

    mount(content, "#/admin");
    document.getElementById("cr-update").addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        await api(`/admin/contact-requests/${encodeURIComponent(item.id)}`, {
          method: "PATCH",
          body: {
            status: document.getElementById("cr-status").value,
            staff_notes: document.getElementById("cr-staff-notes").value,
            resolution_note: document.getElementById("cr-resolution").value,
          },
        });
        toast("Request updated.", "ok");
        adminContactRequestsView(item.id);
      } catch (error) { toast(error.message, "err"); }
    });
    document.getElementById("cr-suspend").addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        await api(`/admin/contact-requests/${encodeURIComponent(item.id)}/suspend`, {
          method: "POST",
          body: {
            target_type: document.getElementById("cr-target-type").value,
            target_id: document.getElementById("cr-target-id").value.trim(),
            reason: document.getElementById("cr-suspend-reason").value.trim(),
          },
        });
        toast("Content suspended and reason recorded.", "ok");
        adminContactRequestsView(item.id);
      } catch (error) { toast(error.message, "err"); }
    });
    document.getElementById("cr-reverse").addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        await api(`/admin/contact-requests/${encodeURIComponent(item.id)}/reverse-suspension`, {
          method: "POST",
          body: {
            target_type: document.getElementById("cr-reverse-type").value,
            target_id: document.getElementById("cr-reverse-id").value.trim(),
            reason: document.getElementById("cr-reverse-reason").value.trim() || null,
          },
        });
        toast("Suspension reversed.", "ok");
        adminContactRequestsView(item.id);
      } catch (error) { toast(error.message, "err"); }
    });
    return;
  }

  const filters = window.__contactFilters || { type: "", status: "", q: "" };
  const params = new URLSearchParams();
  if (filters.type) params.set("type", filters.type);
  if (filters.status) params.set("status", filters.status);
  if (filters.q) params.set("q", filters.q);
  const rows = await api(`/admin/contact-requests${params.toString() ? `?${params}` : ""}`);
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow"><a href="#/admin" style="text-decoration:none">← Operations</a></div>
        <h1>Contact inbox</h1>
        <p class="sub">Takedown, privacy and general requests. Names, reply contacts and descriptions are visible to staff only and shown as plain text.</p>
      </div>
      <div class="page-actions"><button class="btn ghost" id="cr-refresh">Refresh</button></div>
    </div>

    <form id="cr-filters" class="card card-pad row" style="margin-bottom:18px;align-items:flex-end">
      <div class="field" style="flex:1"><label for="cr-filter-type">Type</label><select class="select" id="cr-filter-type">
        ${["", "takedown", "privacy", "general"].map((value) => `<option value="${value}" ${filters.type === value ? "selected" : ""}>${value ? value : "All types"}</option>`).join("")}
      </select></div>
      <div class="field" style="flex:1"><label for="cr-filter-status">Status</label><select class="select" id="cr-filter-status">
        ${["", "new", "in_review", "actioned", "rejected", "closed"].map((value) => `<option value="${value}" ${filters.status === value ? "selected" : ""}>${value ? value.replaceAll("_", " ") : "All statuses"}</option>`).join("")}
      </select></div>
      <div class="field" style="flex:2"><label for="cr-filter-q">Search</label><input class="input" id="cr-filter-q" value="${esc(filters.q)}" placeholder="Reference, name or contact" /></div>
      <button class="btn small" type="submit">Apply filters</button>
    </form>

    <div class="card">
      ${rows.length === 0 ? `<div class="empty"><strong>No requests</strong>No contact requests match these filters.</div>` : `
        <table><thead><tr><th>Reference</th><th>Type</th><th>Status</th><th>Name</th><th>Reply contact</th><th>Received</th></tr></thead><tbody>
          ${rows.map((row) => `
            <tr>
              <td><a href="#/admin/contact-requests/${esc(row.id)}">${esc(row.reference)}</a></td>
              <td>${esc(row.type)}</td>
              <td>${badge(row.status)}</td>
              <td>${esc(row.name)}</td>
              <td class="tiny">${esc(row.reply_contact)}</td>
              <td class="tiny">${fmtDate(row.created_at)}</td>
            </tr>`).join("")}
        </tbody></table>`}
    </div>`;

  mount(content, "#/admin");
  document.getElementById("cr-refresh").addEventListener("click", () => adminContactRequestsView());
  document.getElementById("cr-filters").addEventListener("submit", (event) => {
    event.preventDefault();
    window.__contactFilters = {
      type: document.getElementById("cr-filter-type").value,
      status: document.getElementById("cr-filter-status").value,
      q: document.getElementById("cr-filter-q").value.trim(),
    };
    adminContactRequestsView();
  });
}

/* ---------------------------------------------------------------- campaigns */
async function campaignsView() {
  stopPoll();
  const campaigns = await api(`/workspaces/${state.workspaceId}/campaigns`);
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Campaigns</div>
        <h1>Campaign presets</h1>
        <p class="sub">Each preset holds the rules for one campaign: length, rate, hashtags, overlay and payout limits. A project can use one preset.</p>
      </div>
      <div class="page-actions"><button class="btn ghost" id="paste-brief">Paste a brief</button><button class="btn primary" id="new-campaign">New campaign</button></div>
    </div>
    <div class="grid two">
      ${campaigns.length === 0 ? `<div class="card empty">No campaign presets yet.</div>` : campaigns.map((campaign) => `
        <div class="card card-pad">
          <div class="row" style="align-items:center">
            <h3 style="flex:2">${esc(campaign.name)}</h3>
            <span class="badge live">${esc(campaign.effective_status || "live")}</span>
            <span class="badge">${campaign.rate_per_1k == null ? "rate not set" : `$${campaign.rate_per_1k} / 1k`}</span>
          </div>
          <p class="small muted" style="margin:8px 0">${esc(campaign.notes || "No notes")}</p>
          <div class="meta small muted" style="display:flex;gap:12px;flex-wrap:wrap">
            <span>${campaign.min_len_s}–${campaign.max_len_s}s</span>
            <span>${esc(campaign.platforms.join(", ") || "any platform")}</span>
            <span>${campaign.required_hashtags.length ? campaign.required_hashtags.map((tag) => `#${esc(tag)}`).join(" ") : "no required tags"}</span>
          </div>
          <div class="row" style="margin-top:14px">
            <button class="btn ghost small" data-edit-campaign="${campaign.id}">Edit</button>
            <button class="btn danger small" data-delete-campaign="${campaign.id}">Delete</button>
          </div>
        </div>`).join("")}
    </div>`;
  mount(content, "#/campaigns");

  const openForm = (campaign = null) => {
    const value = (key, fallback = "") => (campaign && campaign[key] != null ? campaign[key] : fallback);
    openModal(`
      <h2>${campaign ? "Edit campaign" : "New campaign"}</h2>
      <form id="campaign-form">
        <div class="field"><label>Name</label><input class="input" id="cp-name" required value="${esc(value("name"))}" /></div>
        <div class="row">
          <div class="field"><label>Platforms</label><input class="input" id="cp-platforms" placeholder="tiktok, youtube" value="${esc((campaign?.platforms || []).join(", "))}" /></div>
          <div class="field"><label>Overlay position</label><select class="select" id="cp-overlay">${["bottom-right", "bottom-left", "top-right", "top-left", "center"].map((item) => `<option ${value("overlay_position", "bottom-right") === item ? "selected" : ""}>${item}</option>`).join("")}</select></div>
        </div>
        <div class="row">
          <div class="field"><label>Rate per 1k views</label><input class="input" id="cp-rate" type="number" step="0.01" min="0" value="${value("rate_per_1k")}" /></div>
          <div class="field"><label>Minimum payout</label><input class="input" id="cp-min-payout" type="number" step="0.01" min="0" value="${value("min_payout")}" /></div>
          <div class="field"><label>Cap per clip</label><input class="input" id="cp-cap" type="number" step="0.01" min="0" value="${value("cap_per_clip")}" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Min seconds</label><input class="input" id="cp-min" type="number" min="3" value="${value("min_len_s", 15)}" /></div>
          <div class="field"><label>Max seconds</label><input class="input" id="cp-max" type="number" min="4" value="${value("max_len_s", 60)}" /></div>
        </div>
        <div class="field"><label>Required hashtags</label><input class="input" id="cp-tags" placeholder="ad, promo" value="${esc((campaign?.required_hashtags || []).join(", "))}" /></div>
        <div class="field"><label>Required caption text</label><input class="input" id="cp-caption" value="${esc(value("required_caption_text"))}" /></div>
        <div class="row">
          <div class="field"><label>Allowed formats</label><input class="input" id="cp-formats" placeholder="9:16, 16:9" value="${esc((campaign?.allowed_formats || []).join(", "))}" /></div>
          <div class="field"><label>Disclosure hashtags</label><input class="input" id="cp-disclosure" placeholder="ad" value="${esc((campaign?.disclosure_hashtags || []).join(", "))}" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Marketplace</label><input class="input" id="cp-marketplace" value="${esc(value("marketplace"))}" /></div>
          <div class="field"><label>Ends on</label><input class="input" id="cp-ends" type="date" value="${esc((value("ends_at") || "").slice(0, 10))}" /></div>
          <div class="field"><label>Status</label><select class="select" id="cp-status">${["active", "locked", "completed", "archived"].map((item) => `<option ${value("status", "active") === item ? "selected" : ""}>${item}</option>`).join("")}</select></div>
        </div>
        <div class="field"><label>Theme notes <span class="hint">ranking hints</span></label><textarea class="textarea" id="cp-theme">${esc(value("theme_notes"))}</textarea></div>
        <label class="check" style="margin-bottom:10px"><input type="checkbox" id="cp-overlay-allowed" ${campaign?.overlay_allowed ? "checked" : ""} /><span>This campaign allows an overlay.</span></label>
        <label class="check" style="margin-bottom:10px"><input type="checkbox" id="cp-unique" ${campaign?.unique_per_account ? "checked" : ""} /><span>One clip per account only.</span></label>
        <label class="check" style="margin-bottom:14px"><input type="checkbox" id="cp-fanpage" ${campaign?.fan_page_required ? "checked" : ""} /><span>This campaign needs a fan page account.</span></label>
        <div class="field"><label>Notes</label><textarea class="textarea" id="cp-notes">${esc(value("notes"))}</textarea></div>
        <div class="row" style="justify-content:flex-end">
          <button type="button" class="btn ghost" id="cp-cancel">Cancel</button>
          <button class="btn primary" type="submit">${campaign ? "Save" : "Create"}</button>
        </div>
      </form>`);
    document.getElementById("cp-cancel").addEventListener("click", closeModal);
    document.getElementById("campaign-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const numberOrNull = (id) => (document.getElementById(id).value === "" ? null : Number(document.getElementById(id).value));
      const body = {
        name: document.getElementById("cp-name").value.trim(),
        platforms: document.getElementById("cp-platforms").value.split(",").map((item) => item.trim().toLowerCase()).filter(Boolean),
        rate_per_1k: numberOrNull("cp-rate"),
        min_payout: numberOrNull("cp-min-payout"),
        cap_per_clip: numberOrNull("cp-cap"),
        min_len_s: Number(document.getElementById("cp-min").value),
        max_len_s: Number(document.getElementById("cp-max").value),
        required_hashtags: document.getElementById("cp-tags").value.split(",").map((item) => item.trim()).filter(Boolean),
        required_caption_text: document.getElementById("cp-caption").value.trim() || null,
        overlay_position: document.getElementById("cp-overlay").value,
        fan_page_required: document.getElementById("cp-fanpage").checked,
        notes: document.getElementById("cp-notes").value.trim() || null,
        allowed_formats: document.getElementById("cp-formats").value.split(",").map((item) => item.trim()).filter(Boolean),
        disclosure_hashtags: document.getElementById("cp-disclosure").value.split(",").map((item) => item.trim()).filter(Boolean),
        marketplace: document.getElementById("cp-marketplace").value.trim() || null,
        ends_at: document.getElementById("cp-ends").value ? new Date(document.getElementById("cp-ends").value + "T23:59:59Z").toISOString() : null,
        status: document.getElementById("cp-status").value,
        theme_notes: document.getElementById("cp-theme").value.trim() || null,
        overlay_allowed: document.getElementById("cp-overlay-allowed").checked,
        unique_per_account: document.getElementById("cp-unique").checked,
      };
      try {
        if (campaign) await api(`/workspaces/${state.workspaceId}/campaigns/${campaign.id}`, { method: "PATCH", body });
        else await api(`/workspaces/${state.workspaceId}/campaigns`, { method: "POST", body });
        closeModal();
        toast("Campaign saved.", "ok");
        campaignsView();
      } catch (error) { toast(error.message, "err"); }
    });
  };

  const openBriefModal = () => {
    openModal(`
      <h2>Paste a brief</h2>
      <p class="small muted" style="margin-bottom:12px">Paste the campaign text. Klippd reads the rules it can find. You check each rule before it is saved.</p>
      <div class="field"><label for="brief-text">Brief text</label><textarea class="textarea" id="brief-text" style="min-height:160px" placeholder="Paste the campaign brief here"></textarea></div>
      <div id="brief-result"></div>
      <div class="row" style="justify-content:flex-end">
        <button type="button" class="btn ghost" id="brief-cancel">Cancel</button>
        <button type="button" class="btn primary" id="brief-read">Read the brief</button>
      </div>`);
    document.getElementById("brief-cancel").addEventListener("click", closeModal);
    document.getElementById("brief-read").addEventListener("click", async () => {
      const text = document.getElementById("brief-text").value.trim();
      if (text.length < 10) { toast("Paste the brief text first.", "err"); return; }
      try {
        const draft = await api(`/workspaces/${state.workspaceId}/campaigns/brief-preview`, { method: "POST", body: { text } });
        const ruleVal = (name, fallback = "") => {
          const item = draft.rules.find((entry) => entry.rule === name);
          return item && item.value != null ? item.value : fallback;
        };
        const joinList = (value) => (Array.isArray(value) ? value.join(", ") : "");
        const length = ruleVal("length_seconds", {});
        document.getElementById("brief-result").innerHTML = `
          <div class="field" style="margin-top:12px"><label for="brief-name">Campaign name</label><input class="input" id="brief-name" placeholder="Campaign name" /></div>
          <p class="tiny muted" style="margin-bottom:10px">${esc(draft.note)}</p>
          <div class="row">
            <div class="field"><label for="bf-platforms">Platforms</label><input class="input" id="bf-platforms" value="${esc(joinList(ruleVal("platforms", [])))}" /></div>
            <div class="field"><label for="bf-rate">Rate per 1k views</label><input class="input" id="bf-rate" type="number" step="0.01" min="0" value="${esc(ruleVal("rate_per_1k", ""))}" /></div>
          </div>
          <div class="row">
            <div class="field"><label for="bf-min-payout">Minimum payout</label><input class="input" id="bf-min-payout" type="number" step="0.01" min="0" value="${esc(ruleVal("min_payout", ""))}" /></div>
            <div class="field"><label for="bf-cap">Cap per clip</label><input class="input" id="bf-cap" type="number" step="0.01" min="0" value="${esc(ruleVal("cap_per_clip", ""))}" /></div>
          </div>
          <div class="row">
            <div class="field"><label for="bf-min">Min seconds</label><input class="input" id="bf-min" type="number" min="3" value="${esc(length.min_len_s ?? 15)}" /></div>
            <div class="field"><label for="bf-max">Max seconds</label><input class="input" id="bf-max" type="number" min="4" value="${esc(length.max_len_s ?? 60)}" /></div>
          </div>
          <div class="field"><label for="bf-tags">Required hashtags</label><input class="input" id="bf-tags" value="${esc(joinList(ruleVal("required_hashtags", [])))}" /></div>
          <div class="field"><label for="bf-disclosure">Disclosure hashtags</label><input class="input" id="bf-disclosure" value="${esc(joinList(ruleVal("disclosure_hashtags", [])))}" /></div>
          <div class="field"><label for="bf-caption">Required caption text</label><input class="input" id="bf-caption" value="${esc(ruleVal("required_caption_text", ""))}" /></div>
          <div class="row">
            <div class="field"><label for="bf-formats">Allowed formats</label><input class="input" id="bf-formats" value="${esc(joinList(ruleVal("allowed_formats", [])))}" /></div>
            <div class="field"><label for="bf-language">Language</label><input class="input" id="bf-language" value="${esc(ruleVal("language", ""))}" /></div>
            <div class="field"><label for="bf-ends">Ends on</label><input class="input" id="bf-ends" type="date" value="${esc(ruleVal("ends_at", ""))}" /></div>
          </div>
          <label class="check" style="margin-bottom:8px"><input type="checkbox" id="bf-unique" ${ruleVal("unique_per_account", false) ? "checked" : ""} /><span>One clip per account only</span></label>
          <label class="check" style="margin-bottom:8px"><input type="checkbox" id="bf-no-training" ${ruleVal("ai_no_training_required", false) ? "checked" : ""} /><span>No AI training</span></label>
          <label class="check" style="margin-bottom:8px"><input type="checkbox" id="bf-overlay" ${ruleVal("overlay_allowed", false) ? "checked" : ""} /><span>Overlay allowed</span></label>
          <label class="check" style="margin-bottom:8px"><input type="checkbox" id="bf-music" ${ruleVal("music_allowed", true) ? "checked" : ""} /><span>Music allowed</span></label>
          ${draft.unclear.length ? `<div class="card card-pad" style="margin:10px 0"><p class="small muted">Check these lines by hand:</p>${draft.unclear.map((line) => `<p class="tiny muted">· ${esc(line)}</p>`).join("")}</div>` : ""}
          <p class="tiny muted" style="margin-bottom:10px">Every rule came from the pasted text. Correct any field before you save.</p>
          <div class="row" style="justify-content:flex-end">
            <button type="button" class="btn ghost" id="brief-cancel-2">Cancel</button>
            <button type="button" class="btn primary" id="brief-create">Save campaign</button>
          </div>`;
        document.getElementById("brief-cancel-2").addEventListener("click", closeModal);
        document.getElementById("brief-create").addEventListener("click", async () => {
          const name = document.getElementById("brief-name").value.trim();
          if (!name) { toast("Give the campaign a name.", "err"); return; }
          const num = (id) => (document.getElementById(id).value === "" ? null : Number(document.getElementById(id).value));
          const list = (id) => document.getElementById(id).value.split(",").map((item) => item.trim()).filter(Boolean);
          const body = {
            name,
            platforms: list("bf-platforms").map((item) => item.toLowerCase()),
            rate_per_1k: num("bf-rate"),
            min_payout: num("bf-min-payout"),
            cap_per_clip: num("bf-cap"),
            min_len_s: Number(document.getElementById("bf-min").value),
            max_len_s: Number(document.getElementById("bf-max").value),
            required_hashtags: list("bf-tags"),
            disclosure_hashtags: list("bf-disclosure"),
            required_caption_text: document.getElementById("bf-caption").value.trim() || null,
            allowed_formats: list("bf-formats"),
            language: document.getElementById("bf-language").value.trim() || null,
            ends_at: document.getElementById("bf-ends").value ? new Date(document.getElementById("bf-ends").value + "T23:59:59Z").toISOString() : null,
            unique_per_account: document.getElementById("bf-unique").checked,
            ai_no_training_required: document.getElementById("bf-no-training").checked,
            overlay_allowed: document.getElementById("bf-overlay").checked,
            music_allowed: document.getElementById("bf-music").checked,
          };
          try {
            await api(`/workspaces/${state.workspaceId}/campaigns`, { method: "POST", body });
            closeModal();
            toast("Campaign saved. Check the fields.", "ok");
            campaignsView();
          } catch (error) { toast(error.message, "err"); }
        });
      } catch (error) { toast(error.message, "err"); }
    });
  };

  document.getElementById("paste-brief")?.addEventListener("click", openBriefModal);
  document.getElementById("new-campaign").addEventListener("click", () => openForm());
  document.querySelectorAll("[data-edit-campaign]").forEach((button) => button.addEventListener("click", () => {
    openForm(campaigns.find((item) => item.id === button.dataset.editCampaign));
  }));
  document.querySelectorAll("[data-delete-campaign]").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("Delete this campaign preset? Projects keep their clips; the link becomes empty.")) return;
    try {
      await api(`/workspaces/${state.workspaceId}/campaigns/${button.dataset.deleteCampaign}`, { method: "DELETE" });
      toast("Campaign deleted.");
      campaignsView();
    } catch (error) { toast(error.message, "err"); }
  }));
}

/* ----------------------------------------------------------------- earnings */
async function earningsView() {
  stopPoll();
  const [summary, submissions, projects, campaigns] = await Promise.all([
    api(`/workspaces/${state.workspaceId}/earnings`),
    api(`/workspaces/${state.workspaceId}/submissions`),
    api(`/workspaces/${state.workspaceId}/projects?limit=20`),
    api(`/workspaces/${state.workspaceId}/campaigns`).catch(() => []),
  ]);
  const clipOptions = [];
  for (const project of projects.items) {
    const clips = await api(`/workspaces/${state.workspaceId}/projects/${project.id}/clips`).catch(() => []);
    for (const clip of clips) clipOptions.push({ id: clip.id, label: `${project.title} · ${clip.title}` });
  }
  const tile = (label, value, foot = "") => `
    <div class="tile"><div class="label">${label}</div>${value == null ? `<div class="value na">Not available</div>` : `<div class="value">${value}</div>`}${foot ? `<div class="foot">${esc(foot)}</div>` : ""}</div>`;
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Clipper earnings</div>
        <h1>Earnings</h1>
        <p class="sub">A clip pays nothing below the campaign minimum, and never more than the per-clip cap. A missing rate shows “not available”, not zero.</p>
      </div>
    </div>
    <div class="tiles" style="margin-bottom:24px">
      ${tile("Estimated", summary.total_estimated == null ? null : `$${summary.total_estimated.toFixed(2)}`)}
      ${tile("Last 7 days", summary.week_total == null ? null : `$${summary.week_total.toFixed(2)}`, "from logged posts")}
      ${tile("Pending", summary.pending == null ? null : `$${summary.pending.toFixed(2)}`)}
      ${tile("Best clip", summary.best_clip ? `${fmtNumber(summary.best_clip.views)} views` : null, summary.best_clip ? summary.best_clip.clip : "")}
      ${tile("Submissions", summary.submissions)}
    </div>
    ${summary.note ? `<p class="job-banner">${esc(summary.note)}</p>` : ""}
    ${(summary.duplicates || []).map((row) => `<p class="job-banner"><strong>${esc(row.clip)}</strong> · ${esc(row.message)}</p>`).join("")}
    <div class="grid two">
      <div class="card card-pad">
        <h2>Add a submission</h2>
        <form id="submission-form" style="margin-top:12px">
          <div class="field"><label>Clip</label><select class="select" id="sub-clip" required>${clipOptions.length ? clipOptions.map((clip) => `<option value="${clip.id}">${esc(clip.label)}</option>`).join("") : `<option value="">No rendered clips yet</option>`}</select></div>
          <div class="row">
            <div class="field"><label>Campaign</label><select class="select" id="sub-campaign"><option value="">Use the project campaign</option>${campaigns.map((campaign) => `<option value="${campaign.id}">${esc(campaign.name)}</option>`).join("")}</select></div>
            <div class="field"><label>Platform</label><input class="input" id="sub-platform" value="tiktok" /></div>
          </div>
          <div class="field"><label>Post link</label><input class="input" id="sub-url" required placeholder="https://…" /></div>
          <div class="row">
            <div class="field"><label>Views</label><input class="input" id="sub-views" type="number" min="0" /></div>
            <div class="field"><label>Status</label><select class="select" id="sub-status"><option>pending</option><option>approved</option></select></div>
          </div>
          <button class="btn primary" type="submit" ${clipOptions.length ? "" : "disabled"}>Add submission</button>
        </form>
      </div>
      <div class="card card-pad">
        <h2>By campaign</h2>
        ${summary.by_campaign.length === 0 ? `<p class="small muted" style="margin-top:10px">No submissions yet.</p>` : summary.by_campaign.map((row) => `
          <div class="row small" style="align-items:center;border-bottom:1px dashed var(--line);padding:9px 0">
            <strong style="flex:2">${esc(row.campaign)}</strong>
            <span class="muted">${row.submissions} post(s)</span>
            <span style="text-align:right">${row.unknown ? "not available" : `$${row.estimated.toFixed(2)}`}</span>
          </div>`).join("")}
        <div class="divider"></div>
        <h3>Rejections</h3>
        ${summary.rejection_reasons.length === 0 ? `<p class="small muted" style="margin-top:8px">No rejections recorded.</p>` : summary.rejection_reasons.map((row) => `<p class="small" style="margin-top:6px">${esc(row.reason)} · ${row.count}</p>`).join("")}
        ${summary.near_minimum.length ? `<div class="divider"></div><h3>Close to the minimum</h3>${summary.near_minimum.map((row) => `<p class="tiny muted" style="margin-top:6px">${esc(row.clip)}: ${row.views} views, needs ${row.views_needed} for $${row.min_payout}</p>`).join("")}` : ""}
      </div>
    </div>
    <div class="card" style="margin-top:24px">
      <h2 style="padding:20px 20px 0">Submissions</h2>
      ${submissions.length === 0 ? `<p class="empty">Nothing submitted yet.</p>` : `
        <table style="margin-top:12px"><thead><tr><th>Clip</th><th>Campaign</th><th>Platform</th><th>Views</th><th>Estimate</th><th>Status</th><th></th></tr></thead><tbody>
          ${submissions.map((row) => `
            <tr>
              <td>${esc(row.clip_title || "Clip")}<div class="tiny"><a href="${esc(row.post_url)}" target="_blank" rel="noreferrer">Open post</a></div></td>
              <td class="tiny">${esc(row.campaign_name || "—")}</td>
              <td class="tiny">${esc(row.platform)}</td>
              <td>${row.views == null ? `<span class="muted">not available</span>` : fmtNumber(row.views)}</td>
              <td>${row.estimated_earnings == null ? `<span class="muted">not available</span>` : `$${row.estimated_earnings.toFixed(2)}`}</td>
              <td>${badge(row.status)}</td>
              <td><select class="select" style="width:auto" data-sub-status="${row.id}">${["pending", "approved", "rejected"].map((status) => `<option ${row.status === status ? "selected" : ""}>${status}</option>`).join("")}</select></td>
            </tr>`).join("")}
        </tbody></table>`}
    </div>`;

  mount(content, "#/earnings");
  document.getElementById("submission-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = {
      clip_id: document.getElementById("sub-clip").value,
      campaign_id: document.getElementById("sub-campaign").value || null,
      platform: document.getElementById("sub-platform").value.trim(),
      post_url: document.getElementById("sub-url").value.trim(),
      status: document.getElementById("sub-status").value,
      views: document.getElementById("sub-views").value === "" ? null : Number(document.getElementById("sub-views").value),
    };
    try {
      await api(`/workspaces/${state.workspaceId}/submissions`, { method: "POST", body });
      toast("Submission added.", "ok");
      earningsView();
    } catch (error) { toast(error.message, "err"); }
  });
  document.querySelectorAll("[data-sub-status]").forEach((select) => select.addEventListener("change", async () => {
    const body = { status: select.value };
    if (select.value === "rejected") {
      const reason = prompt("Why was this clip rejected?");
      if (reason === null) { earningsView(); return; }
      body.rejection_reason = reason;
    }
    try {
      await api(`/submissions/${select.dataset.subStatus}`, { method: "PATCH", body });
      toast("Submission updated.", "ok");
      earningsView();
    } catch (error) { toast(error.message, "err"); }
  }));
}

/* ------------------------------------------------------------------ quality */
async function qualityView() {
  stopPoll();
  const [items, summary] = await Promise.all([
    api(`/workspaces/${state.workspaceId}/evaluation`),
    api(`/workspaces/${state.workspaceId}/evaluation/summary`),
  ]);
  const tile = (label, value, foot = "") => `
    <div class="tile"><div class="label">${label}</div>${value == null ? `<div class="value na">Not available</div>` : `<div class="value">${value}</div>`}${foot ? `<div class="foot">${esc(foot)}</div>` : ""}</div>`;
  const content = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Clip quality</div>
        <h1>Evaluation set</h1>
        <p class="sub">A fixed set of 15–20 licensed videos. Rate each clip by hand. The usable clip percentage is the only quality number Klippd reports.</p>
      </div>
    </div>
    <div class="tiles" style="margin-bottom:24px">
      ${tile("Usable clips", summary.usable_percent == null ? null : `${summary.usable_percent}%`)}
      ${tile("Clips rated", summary.usable + summary.not_usable)}
      ${tile("Items in set", summary.items, `${summary.rated_items} rated`)}
    </div>
    <div class="grid two">
      <div class="card card-pad">
        <h2>Add a licensed video</h2>
        <form id="eval-form" style="margin-top:12px">
          <div class="field"><label>Title</label><input class="input" id="ev-title" required placeholder="Licensed interview 01" /></div>
          <div class="field"><label>Source link</label><input class="input" id="ev-url" placeholder="https://…" /></div>
          <div class="field"><label>Notes</label><input class="input" id="ev-notes" placeholder="Rights holder, date, source" /></div>
          <label class="check" style="margin-bottom:12px"><input type="checkbox" id="ev-licensed" /><span>I confirm this video is licensed for evaluation use.</span></label>
          <button class="btn primary" type="submit">Add to set</button>
        </form>
      </div>
      <div class="card card-pad">
        <h2>Set</h2>
        ${items.length === 0 ? `<p class="small muted" style="margin-top:10px">No videos in the set yet.</p>` : items.map((item) => `
          <div style="border-bottom:1px dashed var(--line);padding:12px 0">
            <div class="row" style="align-items:center">
              <strong style="flex:2">${esc(item.title)}</strong>
              <span class="tiny muted">${item.usable_percent == null ? "no ratings" : `${item.usable_percent}% usable`}</span>
            </div>
            <div class="row small" style="margin-top:8px;gap:6px">
              <button class="btn ghost small" data-rate="${item.id}" data-usable="true">Usable</button>
              <button class="btn ghost small" data-rate="${item.id}" data-usable="false">Not usable</button>
              <button class="btn danger small" data-delete-eval="${item.id}" style="margin-left:auto">Remove</button>
            </div>
          </div>`).join("")}
      </div>
    </div>`;
  mount(content, "#/quality");
  document.getElementById("eval-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await api(`/workspaces/${state.workspaceId}/evaluation`, {
        method: "POST",
        body: {
          title: document.getElementById("ev-title").value.trim(),
          source_url: document.getElementById("ev-url").value.trim() || null,
          notes: document.getElementById("ev-notes").value.trim() || null,
          licensed_confirmed: document.getElementById("ev-licensed").checked,
        },
      });
      toast("Video added to the set.", "ok");
      qualityView();
    } catch (error) { toast(error.message, "err"); }
  });
  document.querySelectorAll("[data-rate]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await api(`/workspaces/${state.workspaceId}/evaluation/${button.dataset.rate}/ratings`, {
        method: "POST",
        body: { usable: button.dataset.usable === "true" },
      });
      toast("Rating saved.", "ok");
      qualityView();
    } catch (error) { toast(error.message, "err"); }
  }));
  document.querySelectorAll("[data-delete-eval]").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("Remove this video and its ratings?")) return;
    try {
      await api(`/workspaces/${state.workspaceId}/evaluation/${button.dataset.deleteEval}`, { method: "DELETE" });
      qualityView();
    } catch (error) { toast(error.message, "err"); }
  }));
}

/* ----------------------------------------------------------------- router */
const PAGE_META = {
  projects: ["Projects", "Each project starts from one source video. Klippd finds the candidate clips and sends them to review."],
  campaigns: ["Campaigns", "Campaign presets hold the rules for one campaign: clip length, rate, hashtags, overlay and payout limit."],
  publishing: ["Publishing", "Scheduled and published clips, with the platform status of each one."],
  earnings: ["Earnings", "Estimated earnings for each published clip, based on the rate you set for the campaign."],
  connections: ["Accounts", "Connected publishing accounts, their scopes and their status."],
  analytics: ["Analytics", "The numbers the platforms returned for your published clips."],
  quality: ["Quality", "Rate which source videos produce usable clips, so you pick better sources."],
  settings: ["Settings", "Workspace members, roles and access."],
  admin: ["Admin", "Platform operations: jobs, users and workspaces."],
  clips: ["Clip", "Review, edit and publish one clip."],
};

async function render() {
  stopPoll();
  document.body.classList.remove("lg-body");
  if (!state.token) {
    const entry = location.hash.replace(/^#/, "").split("/").filter(Boolean)[0] || "";
    if (entry === "signin" || entry === "signup") authView(entry);
    else {
      if (location.hash && location.hash !== "#/") location.hash = "#/";
      landingView();
    }
    return;
  }
  if (!state.me) {
    try { await bootstrap(); } catch (error) { toast(error.message, "err"); signOut(); return; }
  }
  if (state.workspaces.length === 0) {
    app.innerHTML = `<div class="empty" style="padding:80px"><strong>No workspace</strong>Sign out and create an account again.</div>`;
    return;
  }
  const hash = location.hash.replace(/^#/, "") || "/projects";
  const [section, id, sub] = hash.split("/").filter(Boolean);
  if (!section || section === "signin" || section === "signup") { location.hash = "#/projects"; return; }
  const pageMeta = PAGE_META[section];
  setMeta(pageMeta
    ? { title: pageMeta[0], description: pageMeta[1], noindex: true }
    : { noindex: true });
  try {
    if (section === "projects" && id) await projectView(id);
    else if (section === "projects") await projectsView();
    else if (section === "clips" && id) await clipView(id);
    else if (section === "campaigns") await campaignsView();
    else if (section === "connections") await connectionsView();
    else if (section === "publishing") await publishingView();
    else if (section === "earnings") await earningsView();
    else if (section === "analytics") await analyticsView();
    else if (section === "quality") await qualityView();
    else if (section === "settings") await settingsView();
    else if (section === "admin" && id === "contact-requests") await adminContactRequestsView(sub);
    else if (section === "admin" && id === "reviews") await adminReviewsView();
    else if (section === "admin") await adminView();
    else { location.hash = "#/projects"; }
  } catch (error) {
    toast(error.message, "err");
    mount(`<div class="empty"><strong>Something went wrong</strong>${esc(error.message)}</div>`, "");
  }
}

window.addEventListener("hashchange", () => render());
window.addEventListener("DOMContentLoaded", async () => {
  if (state.token) {
    try { await bootstrap(); } catch { state.token = ""; localStorage.removeItem("klippd.token"); }
  }
  render();
});
