
// Vercel serverless function for DocuSense
// Gemini API with automatic retry support

const MODEL = process.env.MODEL || "gemini-3.5-flash-lite";
const MODEL = process.env.MODEL || "gemini-3.8-flash";

const MAX_PROMPT_CHARS = 200000;
const MAX_IMAGES = 12;
const LIMIT = Number(process.env.RATE_LIMIT_PER_HOUR || 30);

const hits = new Map();

// Best-effort rate limiter
function limited(ip) {
  const now = Date.now();

  const arr = (hits.get(ip) || []).filter(
    (t) => now - t < 3600000
  );

  if (arr.length >= LIMIT) {
    hits.set(ip, arr);
    return true;
  }

  arr.push(now);
  hits.set(ip, arr);

  return false;
}

// Send JSON response
function send(res, status, body) {
  res.statusCode = status;
  res.setHeader(
    "Content-Type",
    "application/json; charset=utf-8"
  );

  res.end(JSON.stringify(body));
}

// Wait helper
function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// Gemini API retry handler
async function fetchGeminiWithRetry(url, options) {
  const maxRetries = 3;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      const response = await fetch(url, options);

      // Successful response
      if (response.ok) {
        return response;
      }

      // Retry only temporary errors
      const retryable = [
        429, 500, 502, 503, 504
      ].includes(response.status);

      if (!retryable || attempt === maxRetries) {
        return response;
      }

      const retryAfter = response.headers.get("Retry-After");
      const retrySeconds = Number(retryAfter);

      const delay = retryAfter && Number.isFinite(retrySeconds)
        ? Math.min(retrySeconds * 1000, 10000)
        : 1000 * Math.pow(2, attempt);

      console.log(
        `Gemini error ${response.status}. Retry ${attempt + 1}/${maxRetries} in ${delay}ms`
      );

      await sleep(delay);

    } catch (error) {
      if (attempt === maxRetries) {
        throw error;
      }

      const delay = 1000 * Math.pow(2, attempt);

      console.log(
        `Gemini network error. Retry ${attempt + 1}/${maxRetries}`
      );

      await sleep(delay);
    }
  }

  throw new Error("Gemini request failed after retries.");
}

// Main API handler
module.exports = async (req, res) => {

  // CORS configuration
  res.setHeader("Access-Control-Allow-Credentials", true);
  res.setHeader("Access-Control-Allow-Origin", "*");

  res.setHeader(
    "Access-Control-Allow-Methods",
    "GET,OPTIONS,PATCH,DELETE,POST,PUT"
  );

  res.setHeader(
    "Access-Control-Allow-Headers",
    "X-CSRF-Token, X-Requested-With, Accept, Accept-Version, Content-Length, Content-MD5, Content-Type, Date, X-Api-Version"
  );

  if (req.method === "OPTIONS") {
    res.statusCode = 200;
    res.end();
    return;
  }

  if (req.method !== "POST") {
    return send(res, 405, {
      error: "Method not allowed. Use POST."
    });
  }

  // Rate limiting
  const ip =
    (req.headers["x-forwarded-for"] || "")
      .split(",")[0]
      .trim() ||
    (req.socket && req.socket.remoteAddress) ||
    "anonymous";

  if (limited(ip)) {
    return send(res, 429, {
      error: "Rate limit exceeded. Please try again later."
    });
  }

  try {

    const body = req.body || {};

    const prompt = body.prompt;
    const images = body.images;

    // Validate prompt
    if (!prompt) {
      return send(res, 400, {
        error: "Missing 'prompt' in request body."
      });
    }

    if (typeof prompt !== "string") {
      return send(res, 400, {
        error: "'prompt' must be a string."
      });
    }

    if (prompt.length > MAX_PROMPT_CHARS) {
      return send(res, 400, {
        error: `Prompt exceeds maximum character limit of ${MAX_PROMPT_CHARS}.`
      });
    }

    // Validate images
    if (
      images &&
      (!Array.isArray(images) || images.length > MAX_IMAGES)
    ) {
      return send(res, 400, {
        error: `Too many images. Max allowed is ${MAX_IMAGES}.`
      });
    }

    // Get API key securely from Vercel
    const key = process.env.GEMINI_API_KEY;

    if (!key) {
      console.error(
        "Environment variable GEMINI_API_KEY is missing."
      );

      return send(res, 500, {
        error: "API configuration error. Missing GEMINI_API_KEY on the server."
      });
    }

    // Gemini API URL
    const url =
      "https://generativelanguage.googleapis.com/v1beta/models/" +
      encodeURIComponent(MODEL) +
      ":generateContent?key=" +
      encodeURIComponent(key);

    // Prepare prompt and images
    const parts = [{ text: prompt }];

    for (const img of images || []) {

      if (typeof img !== "string" || !img) {
        continue;
      }

      const comma = img.indexOf("base64,");

      const data =
        comma > -1
          ? img.slice(comma + 7)
          : img;

      const mimeType =
        comma > -1
          ? img.slice(5, comma) || "image/jpeg"
          : "image/jpeg";

      parts.push({
        inlineData: {
          mimeType,
          data
        }
      });
    }

    // Call Gemini with automatic retries
    const response = await fetchGeminiWithRetry(url, {
      method: "POST",

      headers: {
        "Content-Type": "application/json"
      },

      body: JSON.stringify({
        contents: [{ parts }],

        generationConfig: {
          temperature: 0.2,
          maxOutputTokens: 8192
        }
      })
    });

    // Read Gemini response
    let data = {};

    try {
      data = await response.json();
    } catch (error) {
      data = {};
    }

    // Handle API errors
    if (!response.ok) {

      console.error("Gemini API error:", {
        status: response.status,
        message: data.error?.message
      });

      return send(res, response.status, {
        error:
          (data.error && data.error.message) ||
          "Error from Gemini API. Please try again later."
      });
    }

    // Extract generated text
    const candidate =
      (data.candidates || [])[0] || {};

    const outParts =
      (candidate.content && candidate.content.parts) || [];

    const text =
      outParts
        .map((p) => p.text || "")
        .join("")
        .trim() ||
      "No response text generated.";

    return send(res, 200, { text });

  } catch (err) {

    console.error("Internal server error:", err);

    return send(res, 500, {
      error: "Internal Server Error",
      details: err && err.message
    });
  }
};
