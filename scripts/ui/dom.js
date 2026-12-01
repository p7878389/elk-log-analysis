export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "className") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k === "onClick") node.addEventListener("click", v);
      else if (k === "onChange") node.addEventListener("change", v);
      else if (k === "onSubmit") node.addEventListener("submit", v);
      else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
      else if (k === "checked" || k === "disabled" || k === "selected") node[k] = Boolean(v);
      else if (k === "value") node.value = String(v);
      else node.setAttribute(k, String(v));
    }
  }
  for (const ch of children) {
    if (ch === null || ch === undefined || ch === false) continue;
    if (Array.isArray(ch)) {
      for (const item of ch) {
        if (item !== null && item !== undefined && item !== false) {
          node.append(typeof item === "string" || typeof item === "number" ? document.createTextNode(String(item)) : item);
        }
      }
    } else if (typeof ch === "string" || typeof ch === "number") {
      node.append(document.createTextNode(String(ch)));
    } else {
      node.append(ch);
    }
  }
  return node;
}

export function pill(text, tone) {
  return el("span", { className: "pill pill-" + (tone || "muted"), text });
}

export function fmtBytes(n) {
  let v = Number(n || 0);
  for (const unit of ["B", "KB", "MB", "GB", "TB"]) {
    if (v < 1024 || unit === "TB") return (unit === "B" || unit === "KB" ? Math.round(v) : v.toFixed(2)) + " " + unit;
    v /= 1024;
  }
  return "0 B";
}

export function fmtUptime(sec) {
  const s = Math.max(0, Number(sec || 0));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return d + "d " + h + "h";
  if (h > 0) return h + "h " + m + "m";
  return m + "m " + (s % 60) + "s";
}

export function toast(msg) {
  const box = document.getElementById("toast");
  box.textContent = String(msg);
  box.classList.remove("hidden");
  clearTimeout(window.__elkToastTimer);
  window.__elkToastTimer = setTimeout(() => box.classList.add("hidden"), 2800);
}
