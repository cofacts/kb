---
type: DesignDoc
title: "新分類提案掃描：反移工、反移民、軍事、疫苗、跨國鎮壓、FIMI"
tags: [cofacts, design-docs, technical-design, ai, classifier]
timestamp: "2026-12-22T23:00:00+08:00"
---

# 新分類提案掃描：反移工、反移民、軍事、疫苗、跨國鎮壓、FIMI

> [!NOTE]
> 對應 [kb#60](https://github.com/cofacts/kb/issues/60)，來源是 [20261215](../meetings/2026/20261215.md) 與 [20261222](../meetings/2026/20261222.md) 會議：
> 請 Claude Code 掃一輪新分類提案，看會不會太少，或和其他分類重疊。
> 本文由 Claude Code 掃描、判讀與撰寫，標記尚未經人工覆核。**還沒有用 Jev 實測**，也沒有改動任何 production 資料。

## 結論

| 提案 | 91 天內則數 | 建議 |
|---|---:|---|
| 反移工 | 27 | **新增** |
| 反移民 | 12 | **新增**，但數量偏少，需持續觀察 |
| 疫苗陰謀論 | 28 | **新增** |
| 軍事 | 至少 44 | **新增「軍事、國防」** |
| 國際關係 | 113 | 不新增；把現有「跨國互動」**改名並收窄** |
| COVID-19 | 35 | 已有分類，沿用 |
| 跨國鎮壓（跨境鎮壓） | 2（另有 5 則邊界案例） | **太少**，先作內部標記 |
| 外國資訊操弄（FIMI） | 25（談論此議題的訊息） | **內文無法判定**，先作內部標記 |

「反移工」「反移民」「疫苗陰謀論」是依 bil 的需求設定的立場型分類，和現有以主題為主的分類不同：

- 自動標記等於公開判定訊息的立場，標錯的代價較高。bil 已決定這三類**先用試算表由編輯確認，再公開**（2026-12-22）。
- 中立說明移工新制或疫苗資格的訊息不會進入這三類，仍依現有分類處理。

## 方法

- **資料**：公開 API 的 `ListArticles`，2026-09-22 至 2026-12-21（UTC）建立的全部 6,754 則訊息。
- **候選**：用寬鬆的關鍵字撈出 818 則，由 Claude 逐則讀摘錄（開頭約 75~85 字，加上關鍵字前後文）判定。語意不清的 27 則再讀較長的原文。
- **漏抓檢查**：從沒有命中關鍵字的 5,867 則有文字訊息中隨機抽 300 則。另用擴充關鍵字撈出 61 則檢視。
- 「反移民」另用涵蓋亞裔、東南亞配偶、中東、難民、種族歧視等詞的關鍵字補掃，檢視 92 則。
- 一則訊息可以有多個標記。

關鍵字只能用來找候選，不能直接當分類：

| 關鍵字組 | 命中 | 確實在談該主題（不論立場） |
|---|---:|---:|
| 移工、外勞等 | 40 | 33 |
| 軍事 | 138 | 38 |
| 疫苗 | 155 | 42 |
| 跨國鎮壓相關 | 127 | 1 |
| 認知作戰、滲透等 | 83 | 18 |

常見的誤中：

- 「移民」有多則是「戒指沒做移民財產登記，帶不回去」這類感情詐騙話術。
- 「認知作戰」有 9 則只是某作者固定的文末標語「支援長期寫作，對抗認知作戰」。
- 「疫苗」有許多是網址裡剛好出現 `AZ`，或「高端」二字。

這也是需要語言模型的原因。

## 各提案說明

### 反移工

- 談移工的訊息約 34 則，其中 27 則反對、排斥或貶低移工。常見說法是移工懷孕占用婦產科與補助、搶走工作、福利優於本勞。
- 27 則中有 16 則已被人工標記，**16 則都標「台灣政治、政黨」、12 則同時標「中國政治宣傳」，只有 1 則標「跨國互動」**。
  會議上說移工會落在「跨國互動」，但這段期間的實際標法不是這樣。

### 反移民

定義是反對、排斥或歧視移民、難民、新住民及其後代，也包含主要在談這類歧視事件的訊息。12 則的組成：

| 類型 | 則數 | 例子 |
|---|---:|---|
| 台灣：反對中國籍配偶及其父母使用健保 | 3 | [例](https://cofacts.tw/article/1a89pcdm5marr) |
| 歐美：反對難民、北非或印度移民 | 4 | [例](https://cofacts.tw/article/ypa4938ny7gy) |
| 談論亞裔在美國等地受歧視 | 5 | [例](https://cofacts.tw/article/2pcj3ua1gido0) |

- 這段期間**沒有找到**明確反對東南亞配偶，或美國、加拿大反對中東移民的訊息。定義仍涵蓋這兩種，之後出現時可以標到。
- 第三類是「談論歧視」，不是「表達歧視」，而且部分訊息同時貶低非裔。若只想收表達反對立場的訊息，則剩 7 則。

### 軍事、國防

- 與「國際關係」重疊 12 則（44 則的 27%），主要是台美軍購與中國軍事動態，允許同時標兩類即可。
- 隨機抽樣的 300 則中有 1 則漏抓，所以實際數量會比 44 多。
- 另有約 13 則「某官員集結武裝部隊、請國際刑事法院偵辦」的重複投訴，沒有計入。上線時可能會被模型標成軍事。

### 疫苗陰謀論

- 談疫苗的訊息共 44 則，其中 28 則主張疫苗是陰謀、毒針、完全無效或會大量致死。
- 28 則中有 14 則同時屬於 COVID-19，另外一半多為流感疫苗，現有的 COVID-19 分類涵蓋不到。
- 會和「疾病、醫藥」重疊，允許同時標兩類即可。

### 跨國鎮壓

Freedom House 的定義是「[governments reaching across borders to silence dissent among diasporas and exiles](https://freedomhouse.org/report/transnational-repression)」。

- 明確符合的 2 則：
  [中國特工監視賴清德長子案](https://cofacts.tw/article/zmivfyk8lmix)、
  [以相聲諷刺習近平的演員遭製造車禍](https://cofacts.tw/article/tlpbd7n3txql)。這裡只表示訊息在談這個主題，未查證內容。
- 邊界案例 5 則，例如國台辦點名台灣政治人物、退休調查官赴中遭約詢。
- 2021 年前的「基本人權問題」也是因為例子太少而刪除，現在正由 [kb#57](https://github.com/cofacts/kb/issues/57) 清理。建議累積到每季 20 則以上再考慮公開分類。

### FIMI

- 歐盟對外事務部（EEAS）把 FIMI 定義為「a mostly non-illegal **pattern of behaviour**」，
  具操弄性，並且「conducted in an intentional and coordinated manner」
  （[2024 年 1 月報告](https://www.eeas.europa.eu/sites/default/files/documents/2024/EEAS-2nd-Report%20on%20FIMI%20Threats-January-2024_0.pdf)，詞彙表）。
  它看的是行為與協同，單看一則訊息的文字無法判定，與 mrorz 在會議上說的「內文看不出來」一致。
- 文字能判定的只有「這則訊息**在談論**境外影響或資訊操弄」，共 25 則。其中不少是指控索羅斯或美國資助台灣政治人物，
  不能把這 25 則當成「中國資訊操弄」的數量引用。
- 真正的 FIMI 判定需要帳號、時間、跨平台散布等證據，適合放在 [CCPRIP](../../wiki/projects/ccprip.md) 的分析，不適合由文章分類器自動下結論。

## 分類器設計

沿用[既有評估](jev-topic-classifier-evaluation.md)與 10/13 決議：用 Jev、門檻 0.75、實作在 rumors-api
（[rumors-api#416](https://github.com/cofacts/rumors-api/issues/416)）。本次準備 8 題：

| 組 | 標籤 | 超過門檻後 |
|---|---|---|
| 主題分類 | 軍事國防、國際關係、COVID-19 | 寫入 `articleCategories` |
| 立場分類 | 反移工、反移民、疫苗陰謀論 | 匯出試算表，編輯填「同意」後才寫入 |
| 內部標記 | 跨國鎮壓、談論境外影響 | 只存分數，供覆核與研究 |

待確認與內部標記的分數可以和 #416 規劃的 `CATEGORY` 型 AIResponse 放在一起；實作前要先確認該資料是否會從公開 API 讀到。

程式在 [`category-proposal-scan/`](category-proposal-scan/)：

| 檔案 | 用途 |
|---|---|
| `fetch.py` | 從公開 API 抓一段期間的訊息，不需要金鑰 |
| `labels_v2.py` | 8 個標籤的定義與題目，要調整分類就改這個檔 |
| `labeled.jsonl` | 1,120 則的初步標記，只存訊息 ID，不含內文 |
| `classify.py` | 呼叫 Jev 並和初步標記比較 |
| `review.py` | 匯出待確認的試算表，並彙整編輯的結果 |

```bash
cd src/technical-design/category-proposal-scan

# 1. 抓訊息
python3 -I fetch.py 2026-09-22T00:00:00Z 2026-12-22T00:00:00Z recent.jsonl

# 2. 先試 20 則（需要 Cofacts 的 Cloudflare 帳號）
export CLOUDFLARE_ACCOUNT_ID=... CLOUDFLARE_AUTH_TOKEN=...
python3 classify.py run recent.jsonl scores.jsonl 20

# 3. 全部跑完並看比較表；重跑會跳過已完成的
python3 classify.py run recent.jsonl scores.jsonl
python3 classify.py report scores.jsonl 0.75
```

### 每週編輯確認流程

1. 用 `fetch.py` 抓最近一週的訊息到 `recent.jsonl`，並用新的 `scores.jsonl`。
2. `python3 classify.py run-all recent.jsonl scores.jsonl`
3. `python3 review.py export recent.jsonl scores.jsonl review-20261229.csv`
4. 編輯用 Excel 或 Google 試算表開啟，在「編輯確認」欄填「同意」或「不同意」，存回 CSV。
5. `python3 review.py approve review-20261229.csv approved.jsonl`，會列出各類準確率，並只輸出「同意」的項目。
6. 把 `approved.jsonl` 寫入 Cofacts。**這一步還沒有程式**，要等三個分類在 production 建立、取得分類 ID 後再做。

準確率穩定達 90% 以上的類別，可以再討論是否改為自動公開。這裡的準確率只看模型標出來的訊息，看不出漏標多少。

以既有實測的每篇 US$0.000176 估算，1,120 則約 US$0.2。`classify.py` 目前只用模擬伺服器測過流程，沒有真正的準確率數字。

## 限制

- 標記由單一模型判讀，且多數只讀摘錄。對外報告引用前，需要人工覆核。
- 這些數字是使用者**回報給 Cofacts 的訊息數**，不代表謠言在台灣的流行程度。期間內有 11/28 九合一選舉，政治類訊息會偏多。
- 隨機 300 則只能粗估漏抓：抽到 0 則的類別，漏抓率的 95% 上限約 1%，換算最多仍可能漏掉約 59 則。
- 6,754 則中有 2,355 則（35%）的文字只有網址。沒有網頁標題或內文時，任何文字分類器都無法判斷這些訊息。
- 用同一個模型家族的標記來評估其他模型會有偏差，`labeled.jsonl` 不能當作正式的 ground truth。

## 需要決定的事

1. 是否新增反移工、反移民、疫苗陰謀論、軍事國防四個分類（需會議確認），並把「跨國互動」改名為「國際關係」？
2. 跨國鎮壓、FIMI 是否同意先只作內部標記？

決定後的下一步：人工覆核 `labeled.jsonl` → 用 Jev 實測並調整題目 → 併入 rumors-api#416。
