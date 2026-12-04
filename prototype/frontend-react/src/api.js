const BASE = "";

/**
 * 统一请求封装：api(path, method, body)
 * 失败时抛出 Error，message 取后端 detail 或 HTTP 状态。
 */
export async function api(path, method = "GET", body) {
  const options = {
    method,
    headers: { "Content-Type": "application/json" },
  };
  if (body !== undefined) options.body = JSON.stringify(body);

  const resp = await fetch(BASE + path, options);
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }

  if (!resp.ok) {
    const detail = data && data.detail ? data.detail : `HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return data;
}
