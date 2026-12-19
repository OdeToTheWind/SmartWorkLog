import axios from "axios";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
export const API = `${BACKEND_URL}/api`;

export const api = axios.create({ baseURL: API });

api.interceptors.request.use((config) => {
  const token = localStorage.getItem("worklog_token");
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

api.interceptors.response.use(
  (r) => r,
  (err) => {
    // FastAPI validation errors (422) arrive as a list — turn them into one readable sentence
    const d = err?.response?.data;
    if (d && Array.isArray(d.detail)) {
      d.detail = d.detail.map((x) => `${(x.loc || []).slice(-1)[0] || "field"}: ${x.msg}`).join("; ");
    }
    if (err?.response?.status === 401) {
      localStorage.removeItem("worklog_token");
      localStorage.removeItem("worklog_user");
      if (!window.location.pathname.includes("/login") && !window.location.pathname.includes("/register")) {
        window.location.href = "/login";
      }
    }
    return Promise.reject(err);
  }
);
