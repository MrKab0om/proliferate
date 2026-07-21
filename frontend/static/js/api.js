const API = {
  async _handle(resp) {
    if (!resp.ok) {
      let detail = resp.statusText;
      let body = null;
      try {
        body = await resp.json();
        detail = body.detail || JSON.stringify(body);
      } catch (_) {}
      const err = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
      err.status = resp.status;
      err.body = body;
      throw err;
    }
    const ct = resp.headers.get("content-type") || "";
    if (ct.includes("application/json")) return resp.json();
    return resp.text();
  },

  get(path) {
    return fetch(path).then(this._handle);
  },
  post(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }).then(this._handle);
  },
  put(path, body) {
    return fetch(path, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }).then(this._handle);
  },
  del(path) {
    return fetch(path, { method: "DELETE" }).then(this._handle);
  },
  async postForm(path, formData) {
    const resp = await fetch(path, { method: "POST", body: formData });
    return this._handle(resp);
  },
};
