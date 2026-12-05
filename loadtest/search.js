import http from "k6/http";
import { check, sleep } from "k6";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8000";

export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || "30s",
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<800", "p(99)<2000"],
  },
};

export function setup() {
  const email = `load-${Date.now()}@example.com`;
  const res = http.post(
    `${BASE}/api/v1/auth/register`,
    JSON.stringify({ email, password: "correct-horse-9", display_name: "Load Test" }),
    { headers: { "content-type": "application/json" } },
  );
  check(res, { "registered": (r) => r.status === 201 });
  return { token: res.json("access_token") };
}

export default function searchScenario(data) {
  const headers = { authorization: `Bearer ${data.token}` };
  const res = http.get(`${BASE}/api/v1/search?q=launch&mode=keyword`, { headers });
  check(res, {
    "search ok": (r) => r.status === 200,
    "search fast": (r) => r.timings.duration < 1000,
  });
  sleep(0.2);
}
