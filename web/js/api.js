export class ApiClientError extends Error {
  constructor(status, code, message, body = null) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

export function createApi(fetchFn, base = "") {
  async function request(path, { method = "GET", query = {}, body = null, contentType = null } = {}) {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) {
      if (v !== null && v !== undefined && v !== "") params.set(k, String(v));
    }
    const qs = params.toString();
    const url = base + path + (qs ? "?" + qs : "");
    let resp;
    try {
      resp = await fetchFn(url, {
        method,
        headers: contentType ? { "Content-Type": contentType } : {},
        body,
      });
    } catch {
      throw new ApiClientError(0, "network", "Cannot reach the Atlas API. Is the server running?");
    }
    let payload = null;
    try {
      payload = await resp.json();
    } catch {
      payload = null;
    }
    if (!resp.ok) {
      const err = payload?.error ?? {};
      throw new ApiClientError(
        resp.status,
        err.code ?? "http_" + resp.status,
        err.message ?? "Request failed (" + resp.status + ")",
        payload,
      );
    }
    return payload;
  }

  const seg = encodeURIComponent;
  return {
    datasets: () => request("/v1/datasets"),
    methods: () => request("/v1/methods"),
    quality: (id) => request(`/v1/datasets/${seg(id)}/quality`),
    summary: (id, method) => request(`/v1/datasets/${seg(id)}/summary`, { query: { method } }),
    leakage: (id, method) => request(`/v1/datasets/${seg(id)}/leakage`, { query: { method } }),
    explanation: (id, top) => request(`/v1/datasets/${seg(id)}/explanation`, { query: { top } }),
    timeseries: (id, method, granularity) =>
      request(`/v1/datasets/${seg(id)}/timeseries`, { query: { method, granularity } }),
    opportunities: (id, query) => request(`/v1/datasets/${seg(id)}/opportunities`, { query }),
    detail: (id, store, sku, method) =>
      request(`/v1/datasets/${seg(id)}/opportunities/${seg(store)}/${seg(sku)}`, {
        query: { method },
      }),
    upload: (name, tier, blob, synthetic = false) =>
      request("/v1/datasets", {
        method: "POST",
        query: { name, tier, synthetic: synthetic ? "true" : null },
        body: blob,
        contentType: "text/csv",
      }),
    remove: (id) => request(`/v1/datasets/${seg(id)}`, { method: "DELETE" }),
  };
}
