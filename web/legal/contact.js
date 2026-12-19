/* Public contact, privacy and takedown form. Submitted text is rendered with textContent only. */
(function () {
  "use strict";

  const API_BASE = String(window.KLIPPD_CONFIG?.apiBaseUrl || "").replace(/\/+$/, "");
  const API = `${API_BASE}/api/v1`;
  const form = document.getElementById("contact-form");
  const typeSelect = document.getElementById("c-type");
  const errorBox = document.getElementById("contact-error");
  const submitButton = document.getElementById("c-submit");
  const resultBox = document.getElementById("contact-result");
  const referenceNode = document.getElementById("c-reference");
  const stepsNode = document.getElementById("c-next-steps");
  const privacyLink = document.getElementById("c-privacy-link");
  const lookupForm = document.getElementById("lookup-form");
  const lookupError = document.getElementById("lookup-error");
  const lookupResult = document.getElementById("lookup-result");
  const signedIn = Boolean(localStorage.getItem("klippd.token"));
  const signedInNote = document.getElementById("signed-in-note");
  const privacySignedIn = document.getElementById("privacy-signed-in");
  let turnstileToken = "";
  let turnstileEnabled = false;

  function show(node, visible) {
    if (node) node.hidden = !visible;
  }

  function setError(node, message) {
    if (!node) return;
    node.textContent = message || "";
    show(node, Boolean(message));
  }

  function syncTypeFields() {
    const takedown = typeSelect.value === "takedown";
    document.querySelectorAll(".takedown-only").forEach((node) => {
      node.hidden = !takedown;
    });
    document.getElementById("c-content").required = takedown;
    document.getElementById("c-relationship").required = takedown;
    document.getElementById("c-good-faith").required = takedown;
    document.getElementById("c-signature").required = takedown;
    show(privacySignedIn, typeSelect.value === "privacy" && signedIn);
  }

  async function loadConfig() {
    try {
      const response = await fetch(`${API}/contact/config`);
      if (!response.ok) return;
      const config = await response.json();
      turnstileEnabled = Boolean(config.turnstile_enabled);
      if (!turnstileEnabled) return;
      const container = document.getElementById("turnstile");
      container.hidden = false;
      const script = document.createElement("script");
      script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js";
      script.async = true;
      script.defer = true;
      script.onload = () => {
        if (!window.turnstile) return;
        window.turnstile.render(container, {
          sitekey: config.turnstile_site_key,
          callback: (token) => { turnstileToken = token; },
          "expired-callback": () => { turnstileToken = ""; },
        });
      };
      document.head.appendChild(script);
    } catch (_) {
      // The form still works when the config call fails.
    }
  }

  signedInNote.hidden = !signedIn;
  typeSelect.addEventListener("change", syncTypeFields);
  syncTypeFields();
  loadConfig();

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    setError(errorBox, "");
    const type = typeSelect.value;
    const payload = {
      type,
      name: document.getElementById("c-name").value,
      reply_contact: document.getElementById("c-contact").value,
      description: document.getElementById("c-description").value,
      website: document.getElementById("c-website").value,
    };
    if (type === "takedown") {
      payload.content_link_or_clip_id = document.getElementById("c-content").value;
      payload.relationship = document.getElementById("c-relationship").value;
      payload.good_faith = document.getElementById("c-good-faith").checked;
      payload.signature = document.getElementById("c-signature").value;
    }
    if (turnstileEnabled) payload.turnstile_token = turnstileToken;
    const headers = { "Content-Type": "application/json" };
    const token = localStorage.getItem("klippd.token");
    if (token) headers.Authorization = `Bearer ${token}`;
    submitButton.disabled = true;
    try {
      const response = await fetch(`${API}/contact/requests`, {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data?.error?.message || "The request could not be sent.");
      }
      referenceNode.textContent = data.reference;
      stepsNode.replaceChildren();
      (data.next_steps || []).forEach((step) => {
        const item = document.createElement("li");
        item.textContent = step;
        stepsNode.appendChild(item);
      });
      privacyLink.hidden = !data.privacy_tools_url;
      show(resultBox, true);
      document.getElementById("l-reference").value = data.reference;
      document.getElementById("l-contact").value = payload.reply_contact;
      form.reset();
      syncTypeFields();
      if (typeof window.turnstile !== "undefined" && window.turnstile.reset) {
        window.turnstile.reset();
      }
      resultBox.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      setError(errorBox, error.message);
    } finally {
      submitButton.disabled = false;
    }
  });

  lookupForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setError(lookupError, "");
    show(lookupResult, false);
    const button = document.getElementById("l-submit");
    button.disabled = true;
    try {
      const response = await fetch(`${API}/contact/requests/lookup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          reference: document.getElementById("l-reference").value,
          reply_contact: document.getElementById("l-contact").value,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data?.error?.message || "No request matches this reference and contact.");
      }
      document.getElementById("l-status").textContent = String(data.status || "").replaceAll("_", " ");
      document.getElementById("l-note").textContent = data.resolution_note || "No resolution note yet.";
      show(lookupResult, true);
    } catch (error) {
      setError(lookupError, error.message);
    } finally {
      button.disabled = false;
    }
  });
})();
