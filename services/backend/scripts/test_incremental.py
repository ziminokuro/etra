import os
import time

import httpx

h = {"X-API-Key": os.environ.get("LIBRARY_API_KEY", "dev-key-change-me")}
seq = [
    "machine learning",
    "machine learning is",
    "machine learning is a branch",
    "machine learning is a branch of",
    "machine learning is a branch of artificial intelligence",
    "machine learning is a branch of artificial intelligence it",
    "machine learning is a branch of artificial intelligence it allows",
    "machine learning is a branch of artificial intelligence it allows computers",
    "machine learning is a branch of artificial intelligence it allows computers to learn",
    "machine learning is a branch of artificial intelligence it allows computers to learn from data",
    "machine learning is a branch of artificial intelligence it allows computers to learn from data without",
]


def main():
    t0 = time.time()
    with httpx.Client(base_url="http://127.0.0.1:8000", headers=h, timeout=120) as c:
        for s in seq:
            r = c.post("/api/translate/incremental", json={"text": s, "session_id": "demo"})
            r.raise_for_status()
            d = r.json()
            print(f"{len(s):6d} | {d['translation']}")
        print("total:", round(time.time() - t0, 2), "s for", len(seq), "requests")
        r = c.post("/api/translate/incremental", json={"reset": True, "session_id": "demo"})
        r.raise_for_status()
        print("reset:", r.json())


if __name__ == "__main__":
    main()
