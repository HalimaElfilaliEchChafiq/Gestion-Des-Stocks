// Load test: 50 people browse a catalogue of 10,000 products for one minute.
// Run it with scripts/bench.sh, which prepares the database.
import http from "k6/http";
import { check, group, sleep } from "k6";
import { SharedArray } from "k6/data";

const BASE = __ENV.BASE_URL || "http://web:8280";
const WORDS = new SharedArray("words", () => ["bearing", "glove", "oil", "tape", "drill", "M8", "filter", "nitrile"]);

export const options = {
  scenarios: {
    people: { executor: "constant-vus", vus: 50, duration: __ENV.DURATION || "60s" },
  },
  summaryTrendStats: ["med", "p(95)", "p(99)", "max"],
  thresholds: {
    "http_req_failed": ["rate<0.001"],
    "http_req_duration{page:list}": ["p(95)<150"],
    "http_req_duration{page:search}": ["p(95)<150"],
    "http_req_duration{page:product}": ["p(95)<150"],
    "http_req_duration{page:dashboard}": ["p(95)<150"],
  },
};

// Signing in is slow on purpose, so it happens once and is not part of the measurement.
export function setup() {
  const page = http.get(`${BASE}/login/`);
  const token = page.html().find("input[name=csrfmiddlewaretoken]").attr("value");
  http.post(
    `${BASE}/login/`,
    { username: "paul", password: "norda-demo-2026", csrfmiddlewaretoken: token },
    { headers: { Referer: `${BASE}/login/` }, redirects: 0 },
  );
  return { session: http.cookieJar().cookiesForURL(BASE).sessionid[0] };
}

const random = (n) => Math.floor(Math.random() * n);

export default function (data) {
  const get = (path, name) => {
    const answer = http.get(`${BASE}${path}`, {
      cookies: { sessionid: data.session },
      headers: { "Accept-Encoding": "gzip" },
      tags: { page: name },
    });
    check(answer, { ok: (r) => r.status === 200 && !r.url.includes("/login/") });
    sleep(0.5 + Math.random());
  };
  group("browse", () => {
    get(`/products/?page=${1 + random(300)}`, "list");
    get(`/products/?q=${WORDS[random(WORDS.length)]}&sort=-stock`, "search");
    get(`/products/${1 + random(149)}/`, "product");
    get("/", "dashboard");
  });
}
