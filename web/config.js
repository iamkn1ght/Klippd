/*
 * Klippd web app config.
 *
 * Leave apiBaseUrl as an empty string when FastAPI serves this folder locally.
 * On Vercel, set it to the Render API origin, for example:
 *   window.KLIPPD_CONFIG = { apiBaseUrl: "https://klippd-api.onrender.com" };
 * Do not add a trailing slash. Uploads go straight to this API URL.
 */
window.KLIPPD_CONFIG = {
  apiBaseUrl: "",
};
