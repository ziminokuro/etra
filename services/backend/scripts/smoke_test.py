import os

import httpx

BASE = "http://127.0.0.1:8000"
KEY = {"X-API-Key": os.environ.get("LIBRARY_API_KEY", "dev-key-change-me")}
out = []


def show(name, resp):
    if resp.is_error:
        raise RuntimeError(f"{name} 失败，HTTP {resp.status_code}，{resp.text[:300]}")
    out.append(f"[OK] {name}")


def main():
    with httpx.Client(base_url=BASE, headers=KEY, timeout=120) as c:
        r = c.get("/api/health")
        show("health", r)

        r = c.post("/api/translate", json={"text": "Artificial intelligence is transforming the way we learn languages every day."})
        show("translate long sentence", r)
        d = r.json()
        out.append(f"    mode={d['mode']} translation={d['output']!r}")

        r = c.post("/api/translate", json={"text": "light"})
        d = r.json()
        show("translate word->dict", r)
        out.append(f"    mode={d['mode']} phonetic={d['entries'][0]['phonetic']} translation={d['output'][:80]!r}")

        r = c.post("/api/translate", json={"text": "natural language processing", "mode": "model"})
        d = r.json()
        show("translate phrase (forced model)", r)
        out.append(f"    mode={d['mode']} translation={d['output']!r}")

        r = c.get("/api/dict", params={"word": "translucent"})
        d = r.json()
        show("dict/translucent", r)
        out.append(f"    phonetic={d.get('phonetic')} translation={d.get('translation','')[:80]!r}")

        r = c.get("/api/dict/suggest", params={"prefix": "tele", "limit": 5})
        show("dict/suggest 'tele'", r)
        out.append(f"    words={r.json()['words']}")

        r = c.get("/api/models/status")
        show("models/status", r)

        r = c.post("/api/translate", json={"text": "hello world"})
        show("translate cached repeat", r)
        d = r.json()
        out.append(f"    mode={d['mode']} output={d['output'][:60]!r}")

        # 鉴权负例
        r = c.get("/api/dict", params={"word": "light"})
        show("auth through custom header", r)
        r2 = httpx.get(f"{BASE}/api/dict?word=light")
        if r2.status_code != 401:
            raise AssertionError(f"无密钥请求预期 HTTP 401，实际收到 {r2.status_code}")
        out.append("[OK] auth rejected without key (401)")

    print("\n".join(out), flush=True)


if __name__ == "__main__":
    main()
