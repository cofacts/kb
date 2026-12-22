"""用 Jev 判斷每則訊息符合哪些提案標籤，再和 labeled.jsonl 的初步標記比較。

usage:
  CLOUDFLARE_ACCOUNT_ID=... CLOUDFLARE_AUTH_TOKEN=... \
    python3 classify.py run <recent.jsonl> <scores.jsonl> [最多幾則]
    python3 classify.py run-all <recent.jsonl> <scores.jsonl> [最多幾則]
  python3 classify.py report <scores.jsonl> [門檻，預設 0.75]

run 只判斷有初步標記的訊息，用來比較；run-all 判斷檔案裡的全部訊息，用於每週掃描。
兩者都只讀取公開訊息並寫本機檔案，不會改 Cofacts 資料。中斷後重跑會跳過已完成的訊息。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, "..", "jev-topic-classifier-evaluation"))
from labels import build_state  # noqa: E402  沿用既有的前言與 4,000 字截斷
from labels_v2 import LABELS, PARTIES, build_questions  # noqa: E402

API = os.environ.get("CLOUDFLARE_API_BASE", "https://api.cloudflare.com/client/v4")


def read_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def ask_jev(text):
    """送出一則訊息，回傳 {標籤: 分數}。遇到限流或伺服器錯誤最多試 4 次。"""
    url = f"{API}/accounts/{os.environ['CLOUDFLARE_ACCOUNT_ID']}/ai/run"
    body = {
        "model": "typesafe/jev",
        "input": {"state": build_state(text), "questions": build_questions()},
    }
    headers = {
        "Authorization": f"Bearer {os.environ['CLOUDFLARE_AUTH_TOKEN']}",
        "Content-Type": "application/json",
        "User-Agent": "cofacts-category-scan",
    }
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, json.dumps(body).encode(), headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.load(resp)["result"]
            if "answers" not in result:  # Jev 經 AI Gateway 時會多包一層
                result = result["result"]
            return {key: result["answers"][key]["noul"] for key in LABELS}
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403) or attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(2**attempt)


def run(articles_path, out_path, limit=None, only_labeled=True):
    articles = {a["id"]: a for a in read_jsonl(articles_path)}
    done = {r["id"] for r in read_jsonl(out_path)} if os.path.exists(out_path) else set()
    ids = [r["id"] for r in read_jsonl(os.path.join(HERE, "labeled.jsonl"))] if only_labeled else list(articles)
    todo = [
        id_ for id_ in ids if id_ not in done and (articles.get(id_, {}).get("text") or "").strip()
    ][:limit]
    print(f"要判斷 {len(todo)} 則，已完成 {len(done)} 則")
    with open(out_path, "a") as out, ThreadPoolExecutor(8) as pool:
        for id_, scores in zip(todo, pool.map(lambda i: ask_jev(articles[i]["text"]), todo)):
            out.write(json.dumps({"id": id_, "scores": scores}) + "\n")
            out.flush()


def report(scores_path, threshold=0.75):
    truth = {r["id"]: set(r["labels"]) for r in read_jsonl(os.path.join(HERE, "labeled.jsonl"))}
    rows = [r for r in read_jsonl(scores_path) if r["id"] in truth]
    print(f"共 {len(rows)} 則，門檻 {threshold}")
    print("| 標籤 | 初步標記 | 模型標記 | 一致 | precision | recall |\n|---|---:|---:|---:|---:|---:|")
    for key, (title, *_) in LABELS.items():
        if key in PARTIES:  # labeled.jsonl 還沒有政黨的標記，無法計算
            print(f"| {title} | 尚未標記 | — | — | — | — |")
            continue
        actual = {r["id"] for r in rows if key in truth[r["id"]]}
        predicted = {r["id"] for r in rows if r["scores"][key] >= threshold}
        hit = len(actual & predicted)
        precision = f"{hit / len(predicted):.2f}" if predicted else "—"
        recall = f"{hit / len(actual):.2f}" if actual else "—"
        print(f"| {title} | {len(actual)} | {len(predicted)} | {hit} | {precision} | {recall} |")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) >= 3 and args[0] in ("run", "run-all"):
        run(args[1], args[2], int(args[3]) if len(args) > 3 else None, args[0] == "run")
    elif len(args) >= 2 and args[0] == "report":
        report(args[1], float(args[2]) if len(args) > 2 else 0.75)
    else:
        sys.exit(__doc__)
