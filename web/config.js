/*
 * Klippd web app config.
 *
 * The live Vercel site calls the Render API directly with this URL.
 * For local FastAPI work (uvicorn serving web/), change apiBaseUrl to "".
 * Do not add a trailing slash. Uploads go straight to this API URL.
 */
window.KLIPPD_CONFIG = {
  apiBaseUrl: "https://klippd.onrender.com",
};
