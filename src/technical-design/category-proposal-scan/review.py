"""把模型標出的立場分類匯出成試算表，再彙整編輯確認的結果。

usage:
  python3 review.py export <recent.jsonl> <scores.jsonl> <review.csv> [門檻，預設 0.75]
  python3 review.py approve <review.csv> <approved.jsonl>

編輯在「編輯確認」欄填「同意」或「不同意」。approve 只把「同意」的寫進 approved.jsonl。
本程式只讀寫本機檔案，不會改 Cofacts 資料。
"""
import csv
import json
import os
import sys

from labels_v2 import TOPICS

REVIEW_KEYS = ["anti_migrant_worker", "anti_immigrant", "antivax"]
COLUMNS = ["訊息 ID", "連結", "分類代號", "分類", "分數", "內文", "編輯確認", "備註"]


def read_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def safe_cell(text):
    """內文若以 = + - @ 開頭，試算表會當成公式執行，所以前面加上單引號。"""
    text = " ".join((text or "").split())[:1000]
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def export(articles_path, scores_path, csv_path, threshold=0.75):
    if os.path.exists(csv_path):
        sys.exit(f"{csv_path} 已存在，為避免蓋掉編輯填好的內容，請換一個檔名")
    articles = {a["id"]: a for a in read_jsonl(articles_path)}
    rows = [
        (key, r["scores"][key], r["id"])
        for r in read_jsonl(scores_path)
        for key in REVIEW_KEYS
        if r["scores"][key] >= threshold and r["id"] in articles
    ]
    rows.sort(key=lambda row: (REVIEW_KEYS.index(row[0]), -row[1]))
    # utf-8-sig 讓 Excel 正確顯示中文
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        for key, score, id_ in rows:
            link = f"https://cofacts.tw/article/{id_}"
            writer.writerow(
                [safe_cell(id_), link, key, TOPICS[key][0], score, safe_cell(articles[id_]["text"]), "", ""]
            )
    print(f"已匯出 {len(rows)} 列待確認：{csv_path}")


def approve(csv_path, out_path):
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    count = {key: {"同意": 0, "不同意": 0, "未填": 0} for key in REVIEW_KEYS}
    approved = []
    for number, row in enumerate(rows, start=2):
        answer = (row["編輯確認"] or "").strip() or "未填"
        if answer not in ("同意", "不同意", "未填"):
            sys.exit(f"第 {number} 列的「編輯確認」是「{answer}」，只能填「同意」或「不同意」")
        count[row["分類代號"]][answer] += 1
        if answer == "同意":
            # 用連結取 ID，因為 ID 欄可能被加上單引號
            approved.append({"articleId": row["連結"].rsplit("/", 1)[1], "category": row["分類代號"]})
    with open(out_path, "w") as f:
        for item in approved:
            f.write(json.dumps(item) + "\n")
    print("| 分類 | 同意 | 不同意 | 未填 | 準確率 |\n|---|---:|---:|---:|---:|")
    for key, c in count.items():
        reviewed = c["同意"] + c["不同意"]
        rate = f"{c['同意'] / reviewed:.0%}" if reviewed else "—"
        print(f"| {TOPICS[key][0]} | {c['同意']} | {c['不同意']} | {c['未填']} | {rate} |")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) >= 4 and args[0] == "export":
        export(args[1], args[2], args[3], float(args[4]) if len(args) > 4 else 0.75)
    elif len(args) == 3 and args[0] == "approve":
        approve(args[1], args[2])
    else:
        sys.exit(__doc__)
