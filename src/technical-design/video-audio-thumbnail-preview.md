---
type: DesignDoc
title: "影音（VIDEO / AUDIO）thumbnail 與 preview 產生流程"
resource: "https://github.com/cofacts/kb/blob/main/src/technical-design/video-audio-thumbnail-preview.md"
tags: [cofacts, design-docs, technical-design, rumors-api, multimedia]
timestamp: "2026-12-22T19:00:00+08:00"
---

# 影音（VIDEO / AUDIO）thumbnail 與 preview 產生流程

## 摘要

- **建議：** 用 Google Transcoder API（方案 A）產生變體，PoC 已通過（§4.6）。由 rumors-api 在建立 VIDEO 文章時直接建立 job，漏掉的由人工重跑 script 補上，不做排程掃描（§4.5、§9.1）。Cloud Run 上的 ffmpeg（方案 C）留作退路。不建議 Cloudflare Stream（方案 B）。
- **產出：** VIDEO 有高 240 的 JPEG thumbnail，preview 是整支影片的 JPEG spritesheet（4 × 3 共 12 格，沒有聲音，§5.1、§5.5）。AUDIO 不產生變體，THUMBNAIL 與 PREVIEW 都回傳 `null`，由前端顯示聲音圖示，要聽原檔就登入（§5.2）。
- **存取：** 與 IMAGE 相同。未登入者可以取得 thumbnail 與 preview，不能取得 original。resolver 只在變體檔案存在時回傳 URL（§6、§10）。
- **成本：** 既有檔案補產約 US$636，之後每月約 US$10（§8）。sprite 不另外計費（2026-12-18 帳單確認，§11 #4）。
- **上線：** rumors-api 一回傳 URL，LINE bot 的呈現就會改變，所以 resolver 加上預設關閉的開關，變體產生並驗證後才開啟（§9.5）。
- **已決定：** LINE bot 不取得 ORIGINAL，LIFF 文章頁改為顯示 spritesheet，AUDIO 維持現狀（§5.5、§11 #20）。設計師已確認 spritesheet 為 4 × 3，並決定文章詳情頁的呈現（§5.5）。每格高度依方向分組：橫式 180，直式與正方形 290。建立文章時，圖片、影片與音訊都會用 mediainfo.js 讀檔頭探測一次，把寬、高與時長存進 `articles.attachmentMetadata`；VIDEO 文章再以同一次探測的方向建立 job（2026-12-18、2026-12-21，§5.6、§11 #21、[rumors-api#442](https://github.com/cofacts/rumors-api/issues/442)）。列表卡與時長標示的呈現還待確認（§11 #8）。GCP 權限已具備（§11 #1）。
- **已決定：** VIDEO 的 preview 是整支影片的 spritesheet，建立 job 前不需要探測片長與音軌（§5.5、§11 #19）；長寬比要探測，用來決定 sprite 高度（§11 #21）。補產只處理有對應文章的檔案，約 2.2 萬個（§11 #18）。AUDIO 不放 preview，也不建立 Transcoder job（§5.2）。

## 1. 背景與目標

`Article.attachmentUrl` 目前只有 IMAGE 有 `THUMBNAIL` 與 `PREVIEW` 變體。VIDEO 與 AUDIO 只有 original，而 original 只給登入的網站使用者。因此未登入時，文章列表中的影片與聲音訊息沒有任何圖可以顯示。cofacts.ai 的列表頁票 [cofacts/ai#183](https://github.com/cofacts/ai/issues/183) 已把這件事排除在範圍外，並寫明 #326 完成前，未登入時列表中的影片只能顯示「尚未登入」。

本文要決定四件事：

1. 用哪個方案產生 thumbnail 與 preview（§4）。
2. thumbnail 與 preview 的尺寸、格式與型態（§5）。
3. 未登入者能拿到什麼，不能拿到什麼（§6）。
4. 成本與既有檔案的補產（backfill）策略（§8、§9）。

**限制：不得在 rumors-api 的 API server 內用 ffmpeg 轉檔。** 這個做法已評估並放棄，原因是 CPU 飆高（[rumors-api#334 的關閉說明](https://github.com/cofacts/rumors-api/pull/334)：「After testing, we conclude that this adds too much load to the server and should not be merged.」）。

**不在範圍：** 網站前端 UI、影片逐字稿與內容分析。本文不實作 LINE bot 與 rumors-site 的修改，但這些修改是上線前的前置條件（§9.5）。

**受影響的 client：** LINE bot 與 rumors-site。LINE bot 已經會查詢 VIDEO 與 AUDIO 的 `THUMBNAIL` 與 `PREVIEW`，rumors-api 一開始回傳 URL，聊天室與 LIFF 的呈現就會跟著改變（§2.6）。因此本文的規格必須同時符合 LINE 的限制。聊天室不用改程式。LIFF 文章頁目前用 `<video>` 播放 PREVIEW，PREVIEW 改為 JPEG 後必須修改，而且要在 production 開啟開關前上線（§5.5、§9.5）。

rumors-site（cofacts.tw）的列表與回應頁把 VIDEO 的 `THUMBNAIL` 放進 `<video>`，THUMBNAIL 改為 JPEG 後也必須修改（§2.8）。cofacts.ai 依 [Phase 3 網站遷移](cofacts.ai/Phase%203%20網站遷移與前端架構.md) §2.6 的 Strangler Fig 策略一頁一頁取代 rumors-site，rumors-site 要到 Track 6 全面切換才退場，所以 production 開啟開關時 rumors-site 仍在服務。

## 2. 現況（已查證）

### 2.1 `attachmentUrl` 的行為

程式碼：[`src/graphql/models/Article.js`](https://github.com/cofacts/rumors-api/blob/9f1cde8/src/graphql/models/Article.js)（master `9f1cde8`，2026-10-30）。

- `variant` 參數有 `ORIGINAL`、`PREVIEW`、`THUMBNAIL`。
- 只有 `articleType === 'IMAGE'` 會對應到 `webp600w`（preview）與 `jpg240h`（thumbnail）。VIDEO 與 AUDIO 會落到 `original`。
- `original` 只在 `user.appId === 'WEBSITE'` 時回傳，其他情況回傳 `null`。
- 回傳的是 GCS V4 signed URL，到期時間是 `(Math.ceil(Date.now() / 86400000) + 1) * 86400000`（`ATTACHMENT_URL_DURATION_DAY = 1`）：先進位到下一個 UTC 零時，再加 1 天。實際有效 24 到 48 小時，同一天內給出的 URL 相同，方便快取。UTC 零時即台灣時間早上 8 點。
- resolver 不檢查變體檔案是否存在，只負責簽名。

**線上實測（2026-11-10，匿名呼叫 `https://api.cofacts.tw/graphql`）：**

| 查詢 | 結果 |
| --- | --- |
| VIDEO 文章的 `attachmentUrl(variant: THUMBNAIL)` | `null` |
| IMAGE 文章的 `attachmentUrl(variant: THUMBNAIL)` | GCS signed URL，路徑形如 `storage.googleapis.com/cofacts-media-collection/production/image/<hash1>/<hash2>/jpg240h?...&Expires=...&Signature=...` |
| IMAGE 文章的 `attachmentUrl(variant: ORIGINAL)` | `null` |

這確認了兩件事。第一，未登入者目前就能拿到 IMAGE 的 thumbnail，所以 VIDEO 與 AUDIO 照同一套機制即可，不用新增權限模型。第二，bucket 名稱是 `cofacts-media-collection`，檔案放在 `production/` 前綴下。

### 2.2 檔案儲存與 media entry 的資料結構

media entry 在 Elasticsearch 與 DB 裡沒有任何紀錄。它是 GCS 上的一個「目錄」，由 [`@cofacts/media-manager`](https://github.com/cofacts/media-manager)（rumors-api 目前使用 `^0.4.0`）管理。

- 路徑：`${GCS_MEDIA_FOLDER}${type}/${hashes.join('/')}/${variant}`。
- 影片與音訊的 `hashes` 只有一層（`getFileIDHash`），所以路徑是 `production/video/<hash>/original`。
- `MediaEntry.id` 是 `video.<hash>`，也就是 `articles.attachmentHash` 的值。`attachmentHash` 是公開的 GraphQL 欄位。
- `MediaEntry.variants` 由列出該目錄下的檔案取得。**變體存不存在，只看 GCS 上有沒有那個檔案。**
- 上傳流程（`insert`）先寫到 `${prefix}temp/<timestamp>/<variant>`，算完 hash 後 `move` 到正式路徑。
- rumors-api 的上傳入口是 [`uploadMedia`（`src/graphql/util.js`）](https://github.com/cofacts/rumors-api/blob/9f1cde8/src/graphql/util.js)。它對 IMAGE 用 `sharp` 在串流中產生 `jpg240h` 與 `webp600w`，對其他類型只存 `original`。上傳完成後會把每個變體的 `cacheControl` 設成 `public, max-age=31536000, immutable`。
- 呼叫端有 `CreateMediaArticle`、`ListArticles` 的 `mediaUrl` 查詢（透過 `getOrUploadMedia`）、`replaceMedia` script。

新流程接在 **GCS 上 `original` 檔案建立完成之後**。由 rumors-api 在建立 VIDEO 文章時直接呼叫 `createJob`，所以建立文章的流程要加一個呼叫，上傳流程不變（§4.5、§10）。

另外，rumors-api master 目前沒有任何 ffmpeg 或 fluent-ffmpeg 依賴（`package.json` 與 `src/` 中皆無）。#326 內文提到「ffmpeg is already included」是 2024 年的狀態，已過時。

### 2.3 已關閉的 rumors-api#334

[PR #334](https://github.com/cofacts/rumors-api/pull/334)「Video thumbnail」於 2024-12-16 關閉，未 merge。分支 `video-thumbnail` 仍在 origin（head `fb5362c`，12 個 commit，8 個檔案，+128 −20）。也可用 `git fetch origin pull/334/head` 取得。

它的做法，是在 `uploadMedia` 的 `getVariantSettings` 為 `MediaType.video` 回傳兩個變體，每個變體用 `fluent-ffmpeg` 從 HTTP 串流轉檔後直接寫入 GCS：

| 變體名稱 | 內容 | ffmpeg 設定 |
| --- | --- | --- |
| `av1-240p5s`（thumbnail） | 高 240、前 5 秒、2 倍速、無聲 mp4 | `libsvtav1`、`-crf 40`、`setpts=0.5*PTS`、`-movflags dash` |
| `av1-0.75x30s`（preview） | 縮到 75%、前 30 秒、聲音直接複製的 mp4 | `libsvtav1`、`-crf 38`、`-movflags dash` |

另外 `Article.attachmentUrl` 改成以 `${articleType}_${variantArg}` 做 switch。CI 也改成下載含 libsvtav1 的 ffmpeg 建置版本。

從 commit 紀錄可以讀到幾個教訓：

- 5 秒的 thumbnail 在 ffmpeg 讀完整個輸入串流之前就結束，`uploadPromise` 一度無法 resolve（commit `2974baa` 的訊息）。分支最後一個 commit 把 media-manager 升級到 `0.3.1` 以納入相關 patch。
- 它假設輸入是 mp4（`.inputFormat('mp4')`）。
- 編碼器選 SVT-AV1。壓縮率高，編碼也慢，是 CPU 飆高的合理嫌疑，但關閉說明沒有附量測數據（**待確認**）。

本文不沿用「在 Node 程序內串流轉檔」的結構，也不沿用 AV1。preview 的型態也不同：#334 是前 30 秒的 mp4，本文是整支影片的 spritesheet（§5.5）。

### 2.4 Penpot 中影音的呈現

來源：Penpot 檔案「Cofacts-2026 (26-10-08)」，以唯讀方式讀取，沒有修改任何東西。我讀的是各 board 的結構與尺寸，沒有逐頁目視確認（整頁匯出超過工具大小上限）。

**列表頁：**

| 位置 | 元件／board | 尺寸 | 圓角 |
| --- | --- | --- | --- |
| 文章列表卡（桌機與手機） | `Content / FactCheckCard`、`Content / DisputedMessage`、`Content / DisputedMessage-Mobile` 內的 `Rectangle 29` | **120 × 120** | 5 |
| 側欄相關訊息 | `MessagePage-1440` 內 `Frame 477` 下的 `image` | 226 × 226 | 5 |

**訊息頁：**

| 位置 | 元件／board | 尺寸 | 圓角 |
| --- | --- | --- | --- |
| 桌機，訊息內容欄 | `MessagePage-1440` 內 `content` 下的 `image 1` | **658 × 815**（欄寬 658） | 10 |
| 手機，原始訊息 | `MessagePage-原始訊息` 內 `image 1` | **303 × 435** | 10 |
| 手機，原始訊息（元件版） | `Content / OriginalMessage-Mobile` 內 `image 1` | 295 × 435 | 10 |

Penpot 中所有圖片位置填的都是同一張示意照片（600 × 815），沒有針對影片或聲音另外設計。

**Penpot 沒有的東西：** 以名稱搜尋 `play`、`播放`、`waveform`、`duration`、`時長`、`gif`、`volume` 等關鍵字沒有命中。只找到 `Doubious Message-1440` 裡的 `Base / Badge` 有「影片」與「語音訊息」兩個文字標籤。換句話說，**播放鈕、時長標示、聲音的呈現方式、preview 是否自動播放與是否靜音，設計稿都沒有**。這些列為待確認（§11 #8），由設計師回答。

### 2.5 規模

| 項目 | 數值 | 來源 |
| --- | --- | --- |
| VIDEO 文章數 | 21,598 | `ListArticles(filter:{articleTypes:[VIDEO]}){totalCount}`，api.cofacts.tw，2026-11-10 |
| AUDIO 文章數 | 324 | 同上 |
| IMAGE 文章數 | 43,253 | 同上 |
| 全部文章數 | 276,893 | 同上 |
| 近 30 天新增 VIDEO／AUDIO | 186／4 | 同上，`createdAt >= 2026-10-11` |
| 近 90 天新增 VIDEO／AUDIO | 600／24 | 同上，`createdAt >= 2026-08-12` |
| 近 365 天新增 VIDEO／AUDIO | 3,968／188 | 同上，`createdAt >= 2025-11-10` |

新增速度約每月 200 到 330 支影片、4 到 16 個音訊。2024 年研究文件寫「9214 video / audio」（[multimedia-support](../research/multimedia-support.md)），現在已是 21,922。

文章只有 `NORMAL` 與 `BLOCKED` 兩種狀態，沒有「刪除」（[`ArticleStatusEnum`](https://github.com/cofacts/rumors-api/blob/master/src/graphql/models/ArticleStatusEnum.js)）。`ListArticles` 沒有指定 `filter.statuses` 時只列 `NORMAL`，所以上表的數字不含 BLOCKED。BLOCKED 的 VIDEO 與 AUDIO 目前是 0 篇（`filter:{articleTypes:[VIDEO,AUDIO], statuses:[BLOCKED]}`），所以上表沒有低估。VIDEO 的片長以隨機抽樣量測（2026-11-26）：從 21,663 篇 VIDEO 文章隨機抽 300 支，以 ffprobe 讀取檔頭，平均 117 秒，中位數 89 秒，第 25 與 75 百分位為 53 與 174 秒，30 秒以下的占 8%，原檔平均約 17 MB。AUDIO 的長度與 original 總容量仍**待確認**（§11 #6）。

**GCS 原檔數與文章數不一致（2026-11-21 以 `gcloud storage ls` 列出）：** `production/audio/` 有 1,169 個 `original`，AUDIO 文章數是 324。VIDEO 只列了部分雜湊前綴（5,558 個），依雜湊分布推估整個 bucket 約 4 萬個，文章數是 21,598。每月新增速度也有同樣的差距（AUDIO 約 60 到 80 對 4 到 16）。目錄名稱是檔案內容的 SHA-256（media-manager 的 `getFileIDHash`），所以不會有位元組完全相同的重複檔。多出來的檔案是查詢時存下的上傳：登入的使用者以 `ListArticles` 的 `mediaUrl` 查詢時，尚未存過的檔案會經 `getOrUploadMedia` 永久存檔，但查詢不一定會變成文章。補產只處理有對應文章的檔案，所以 §8 與 §9 以文章數估算（§11 #18）。

### 2.6 LINE bot 的現況

程式碼：[cofacts/rumors-line-bot](https://github.com/cofacts/rumors-line-bot) master（2026-11-13 讀取）。

| 位置 | 查詢的變體 | 有 URL 時的呈現 | 沒有 URL 時 |
| --- | --- | --- | --- |
| 聊天室候選訊息 carousel（`src/webhook/handlers/utils.ts`，`ListArticlesInInitState` 與 `ListArticlesInProcessMedia`，後者含 `[TEXT, IMAGE, AUDIO, VIDEO]`） | `THUMBNAIL` | Flex bubble 的 hero 圖（`type: 'image'`），不看 `articleType` | 不放 hero，內文顯示較多行 |
| LIFF 文章頁（`src/liff/pages/Article.svelte` 與 `components/ArticleCard.svelte`） | `PREVIEW` | VIDEO 用 `<video controls>`，AUDIO 用 `<audio controls>` | 顯示「Preview not supported yet」 |
| LIFF 瀏覽紀錄（`components/ViewedArticle.svelte`） | `THUMBNAIL` | VIDEO 與 AUDIO 一律顯示文字，不受影響 | 同左 |

這代表三件事：

1. rumors-api 一回傳 VIDEO 與 AUDIO 的 URL，LINE bot 不用改程式就會開始顯示。PREVIEW 改為 JPEG spritesheet 後，LIFF 文章頁的 `<video>` 無法播放，這部分要改程式（§5.5）。
2. `THUMBNAIL` 會被放進 Flex Message 的 image 元件，必須符合它的限制（§5.1）。
3. Flex Message 是交給 LINE App 繪製的 JSON，無法像網頁的 `<img onerror>` 那樣在載入失敗時換成預設圖。URL 指向不存在的檔案時，聊天室只會出現破圖（§10）。

LINE bot 不是 `WEBSITE` client，所以 LIFF 文章頁目前拿不到 original，只能用 `PREVIEW`。已決定不開放，LIFF 改為顯示 spritesheet（§5.5、§11 #20）。

### 2.7 #326 的討論脈絡

- [#326](https://github.com/cofacts/rumors-api/issues/326)（MrOrz，2023-12）的原文：thumbnail 給「website & LINE bot list page」，preview 給「website detail before login」。需求寫的是「handle video and hopefully audio」。
- MrOrz 在 2024-03-11 的留言：「ffmpeg is quite CPU intensive. New proposal is to use Transcoding API + Google cloud function that listens on GCS change.」也就是方案 A 搭配 GCS 事件觸發（§4.1）。
- 2024-03-04 會議記錄（[20240304](../meetings/2024/20240304.md)）討論過 Cloudflare Stream 與 Transcoder 兩條路線，也記下 nonumpa 的顧慮：色情影片在未登入時看不到，但預覽圖被 Google 抓到的機率更大。
- 2022-06-29 會議記錄（[20220629](../meetings/2022/20220629.md)）說明 original 只給登入者的原因之一是 GCS 對外傳輸費用。

### 2.8 rumors-site 的現況

程式碼：[cofacts/rumors-site](https://github.com/cofacts/rumors-site) master `c329f9f`（2026-11-30 讀取）。

依 §2.1 的 resolver，VIDEO 與 AUDIO 的 `THUMBNAIL` 與 `PREVIEW` 都會落到 `original`。所以登入的網站使用者（`appId === 'WEBSITE'`）不論查哪個變體都拿到原檔，其他人都拿到 `null`。

| 位置 | 查詢的變體 | 有 URL 時（目前只有登入者） | 沒有 URL 時 |
| --- | --- | --- | --- |
| `components/Thumbnail.tsx` | `THUMBNAIL` | VIDEO 用 `<video autoPlay playsInline loop muted>`，等於在列表自動播放整支原檔。AUDIO 用 `<audio controls>` | 「A video (Preview not supported yet)」、「An audio (Preview not supported yet)」 |
| `pages/article/[id].js` 的主文 | VIDEO 與 AUDIO 只用 `ORIGINAL` | `<video controls>`、`<audio controls>` | 「Log in to view video content」、「Log in to view audio content」 |
| `components/NewReplySection/Mobile.js` | VIDEO 與 AUDIO 只用 `ORIGINAL` | 同上 | 不顯示 |

`Thumbnail.tsx` 用在 9 個地方：`ListPageDisplays/ArticleCard.js`（`/articles` 等列表）、`ListPageDisplays/ReplySearchItem.js`、`RelatedReplies.js`、`CooccurrenceSection/CooccurrenceSection.tsx`、`ProfilePage/CommentTab.js`、`ProfilePage/RepliedArticleTab.js`、`pages/article/[id].js` 側欄的相似訊息、`pages/replies.js`、`pages/reply/[id].js`。

這代表兩件事：

1. VIDEO 的 `THUMBNAIL` 改為 JPEG 後，上述 9 處的 `<video>` 都無法播放。`Thumbnail.tsx` 的 VIDEO 要改用 `<img>`，在開啟開關前上線（§9.5）。這段 `<video>` 的寫法來自 2022-10 的 commit `7e1f4b2`（「implement and apply thumbnail and larger previews」），當時就預期 VIDEO 的 THUMBNAIL 是影片檔。
2. AUDIO 的 `THUMBNAIL` 一律回傳 `null`（§5.2），登入者在列表上原本可以直接播放的 `<audio>` 會變成「Preview not supported yet」。`Thumbnail.tsx` 的 AUDIO 改為顯示聲音圖示。要聽原檔就進詳情頁，詳情頁只用 `ORIGINAL`，不受影響。

cofacts.ai 的對應元件已依本文設計：列表卡（cofacts/ai#207）以 `<img>` 顯示 THUMBNAIL，在 #326 完成前刻意不傳 VIDEO 的 THUMBNAIL。詳情頁（cofacts/ai#203）對 VIDEO 與 AUDIO 只用 `ORIGINAL`，未登入時提示登入。兩者都已合併（2026-12-01、2026-12-09）。

## 3. 需求整理

| # | 需求 | 出處 |
| --- | --- | --- |
| R1 | API server 內不得跑 ffmpeg | #334 關閉原因 |
| R2 | 未登入者可取得 thumbnail 與 preview，不可取得 original | 專案需求 |
| R3 | 尺寸與型態要配合 Penpot 的列表頁與訊息頁 | 專案需求 |
| R4 | VIDEO 與 AUDIO 都要有 thumbnail 與 preview | 專案需求 |
| R5 | 既有 21,922 個檔案要補產 | 專案需求 |
| R6 | 新建立的文章要自動產生 | 專案需求 |
| R7 | 成本要落在審查核定的範圍 | 專案需求 |

R6 的對象是文章，不是上傳的檔案：thumbnail 與 preview 由 `Article.attachmentUrl` 提供，沒變成文章的檔案不會被顯示。本文原本把 R6 寫成「新上傳的檔案要自動產生」，依此查詢時存下、沒變成文章的影片也會建 job，job 數約為文章數的兩倍（§2.5）。2026-12-21 改為以文章為準（§4.5、§11 #16）。

R4 的強度與 #326 原文不同：#326 寫的是「hopefully audio」（§2.7）。已確認 AUDIO 的 THUMBNAIL 回傳 `null`、由前端顯示圖示即可，不必由檔案產生（§11 #15）。AUDIO 的 PREVIEW 也回傳 `null`：語音通常有逐字稿，未登入者可以先看逐字稿，要聽原檔就登入（MrOrz，2026-11-25，§5.2）。因此 AUDIO 不滿足 R4 字面上的要求。R3 之外，thumbnail 也要符合 LINE Flex Message 的限制（§2.6）。

## 4. 方案比較

方案 A 與 B 不跑 ffmpeg，由代管服務轉檔。方案 C 在 Cloud Run 上跑 ffmpeg，符合 R1 的字面要求（不在 API server 內），但沒有處理 #334 的根本顧慮：吃 CPU 的轉檔工作仍要由我們自己維運（§4.5）。

### 4.1 方案 A：Google Transcoder API

- **做法：** 建立 VIDEO 文章時建立一個 Transcoder job。輸入是 `gs://…/video/<hash>/original`，輸出寫回同一個 GCS 目錄。thumbnail 與 preview 都用 `spriteSheets` 產生 JPEG。job 至少要有一個影片串流，所以會附帶輸出一支低畫質 mp4，job 完成後刪除（§7.1）。
- **觸發方式：** rumors-api 在 `CreateMediaArticle` 建立新的 VIDEO 文章後直接呼叫 `createJob`（一次 API 呼叫，不吃 CPU，不需要 Cloud Run）。MrOrz 在 #326 原本提議以 GCS 事件經函式觸發（§2.7），後來改為直接呼叫（§4.5）。
- **已知缺口：**
  - 官方 sprite 文件只描述「均勻分佈張數」與「每 n 秒一張」兩種模式。PoC 確認 `totalCount = 1` 搭配 1 秒到 2 秒的取幀區間可以產出單張 JPEG（§4.6）。
  - sprite 依固定時間點取幀，不能像 ffmpeg 的 `thumbnail` 濾鏡那樣挑出代表幀。片頭是黑畫面時，縮圖會是黑的。
  - 輸出檔名由 mux stream 的 `fileName` 與 sprite 的 `filePrefix` 決定，sprite 會在前綴後加上流水號與副檔名。PoC 確認檔名無法完全對齊慣用名稱，所以直接以 Transcoder 的輸出檔名作為變體名稱（§4.6、§5.4）。
  - 官方文件說明可以輸出純音訊，PoC 確認接受純音訊輸入，可以輸出前 30 秒的 AAC（§4.6）。
  - 計價頁沒有說明 sprite 與縮圖是否另外計費。帳單已確認 sprite 不另計（2026-12-18，§11 #4）。
  - 輸入影片沒有音軌時，job 設了音訊串流會失敗（PoC 實測，§4.6）。job 不宣告音訊串流就不受影響（§7.1）。
  - sprite 的取幀時間以輸出的時間軸為準，所以 spritesheet 要涵蓋整支影片，附帶的 mp4 就必須是整支影片，費用依片長計算（§8.3）。
  - 沒有把聲音畫成波形圖的功能。AUDIO 的 thumbnail 改為回傳 `null`（§5.2）。

### 4.2 方案 B：Cloudflare Stream

- **做法：** 把 original 複製（上傳）到 Stream，用 Stream 的 on-the-fly thumbnail URL（靜態 jpg 或 gif）與 iframe player。研究文件已寫過這個方案（[multimedia-support](../research/multimedia-support.md#video-summarization-for-thumbnails)）。
- **已知缺口：**
  - 影片必須另外存一份在 Stream（與 GCS 的 original 重複，因為 Vertex 轉錄與 embedding 仍需 `gs://` URI）。
  - 影片設為 `requireSignedURLs` 後，官方文件寫明取用 manifest 或 thumbnail 都要用 token 取代影片 ID。同一種 token 能否限縮成「只能看 thumbnail」，文件沒說（**待確認**）。若不能，匿名使用者拿到的 token 就可能連 original 播放都通。
  - 文件沒有說明 Stream 是否接受純音訊檔（**待確認**）。
  - GIF thumbnail 預設 `duration=5s`、`fps=8`，文件沒有寫出上限。研究文件的筆記說它在請求時即時生成，要數秒，輸出可能到十幾 MB（這是筆記，不是實測數據，**待確認**）。

### 4.3 方案 C：Cloud Run + GCS 事件觸發 + ffmpeg

- **做法：** GCS 在 `production/(video|audio)/*/original` 出現時，經 Eventarc 觸發一個 Cloud Run 服務。服務內以 ffmpeg 產生 thumbnail 與 preview，寫回同一個目錄。處理細節見 §7.5。
- **優點：** ffmpeg 一個工具涵蓋所有需求，包含單張 poster frame、依 Penpot 尺寸裁切、聲音波形圖（`showwavespic`）。
- **缺點：** 要自己維護容器映像、ffmpeg 版本、記憶體與逾時設定、觸發器與重試。這延續了 #334 的顧慮：轉檔移出 API server，影響範圍隔離了，但吃 CPU 的工作仍由我們維運。

### 4.4 逐項比較

成本數字的假設與來源見 §8。

| 面向 | A：Transcoder API | B：Cloudflare Stream | C：Cloud Run + ffmpeg |
| --- | --- | --- | --- |
| **成本** | 一次性補產約 US$636（AUDIO 不產生變體）。之後每月約 US$10。依片長計費，平均每支約 US$0.03。sprite 不另計費（帳單已確認，§11 #4） | 每月儲存費，隨總分鐘數計：平均 1／3／5 分鐘分別為 US$110／325／540 每月，且隨新增影片持續上升 | 一次性補產約 US$34／69／206（每支處理 30／60／180 秒的情境）。之後每月約 US$0.5 到 3.1。處理時間待實測 |
| **延遲**（上傳到可用） | PoC 實測處理時間中位數 1.7 秒、最長 5 秒，與片長無明顯關係。另有排隊時間：同時送出 40 個 job 時，有 2 個約 2 分鐘後才開始（§4.6）。從建 job 到檔案出現的端到端時間沒有逐支實測，上線時在 staging 量（§9.5）。文件未給 SLA。互動模式併發上限 20、批次模式 10（每 region） | 上傳加 Stream 轉碼後才有 thumbnail，時間依影片長度，待確認 | Eventarc 派送、冷啟動、ffmpeg 處理，預估 1 到 2 分鐘內（假設，待實測） |
| **維運負擔** | 低。無伺服器、無映像。要管 job 設定、IAM、配額 | 低到中。多一個供應商帳號與計費，要管 API token、signed token、影片同步 | 中。要維護映像、ffmpeg 版本、觸發器、逾時與記憶體、dead-letter 與告警 |
| **與現有 GCP 整合** | 高。輸入輸出都是 GCS，與目前 bucket 結構相容。需啟用 API、授權 service account | 低。資料要離開 GCP。影片在兩邊各一份 | 高。同 bucket、同目錄，與 media-manager 的目錄慣例一致。需要 Cloud Run、Eventarc、Pub/Sub 權限（待確認） |
| **供應商鎖定** | 中。job 設定是 Google 專屬，但產出是 GCS 上的一般檔案，換方案時檔案可沿用 | 高。內容以 Stream 的 video UID 定址，player 與 thumbnail URL 都綁 Cloudflare | 低。ffmpeg 是開源工具，容器可搬到任何地方 |
| **失敗與重試** | job 有狀態（含失敗）可查。重試要自己重新建立 job。失敗行為文件未詳述（待確認）。API 配額：mutation 100 次每分鐘 | 轉碼失敗狀態可由 API 查。重試要重新上傳或重新抓取。細節待確認 | Eventarc 對非 2xx 回應自動重試（細節待確認）。處理程式要冪等，並對壞檔寫失敗標記以停止重試（§7.3） |
| **R1 的根本顧慮（自行維運轉檔）** | 不涉及 | 不涉及 | 仍在，只是移出 API server |
| **所需權限** | Transcoder API 與 IAM | Cloudflare 帳號與 API token | Cloud Run、Eventarc、Pub/Sub、Artifact Registry |
| **能否滿足 R4** | VIDEO 可以。AUDIO 的 preview 技術上可行（PoC 已確認），但已決定不產生；thumbnail 無波形，回傳 `null` 由前端顯示圖示（§5.2、§11 #15） | 待確認（是否支援純音訊） | 是（`showwavespic`） |
| **規格彈性（R3）** | 受 job 設定欄位限制。單張 poster 已由 PoC 確認可行。取固定時間點，無法避開黑畫面 | 受 Stream 的固定 URL 參數限制 | 完全可控 |

### 4.5 建議

**建議採用方案 A（Google Transcoder API），以 PoC 結果作為採用條件。PoC 未達標時改採方案 C。不建議方案 B。**

理由：

1. **它直接處理 #334 的根本顧慮。** #334 的問題不只是拖慢 API server，而是吃 CPU 的轉檔工作要由我們自己扛。方案 C 把 ffmpeg 搬到 Cloud Run，隔離了影響範圍，但機器規格、記憶體、逾時、OOM 與壞檔重試仍由我們維運。MrOrz 在 #326 面對同一個顧慮時，提的是改用代管的 Transcoder，而不是把 ffmpeg 搬到另一個服務（§2.7）。
2. **需要的權限最少，也不必另外核定。** 由 rumors-api 直接呼叫 `createJob` 時，只需啟用 Transcoder API 並設定 IAM。方案 C 需要 Cloud Run、Eventarc、Pub/Sub、Artifact Registry，而且「在 Cloud Run 上跑 ffmpeg」是否符合 R1 也需要確認（§11）。
3. **成本差距不大。** 補產方案 A 約 US$636，方案 C 約 US$34 到 206（方案 C 的數字是以前 30 秒 preview 估算的）。之後方案 A 每月約 US$10，方案 C 只有幾美元（§8.6）。
4. **方案 C 的規格優勢對使用者影響小。** C 能做、A 做不到的有兩項：
   - AUDIO 的波形縮圖。120 × 120 的語音波形彼此幾乎一樣，傳達的資訊有限。改為 THUMBNAIL 回傳 `null`，網站顯示聲音圖示，LINE bot 維持純文字（§5.2）。
   - 挑選代表幀。A 只能在固定時間點取幀，片頭是黑畫面時縮圖會是黑的。這影響品質，不影響功能。PoC 抽查沒有黑畫面（§4.6）。
5. **換方案的成本低。** 兩者的產出都是 GCS 上的普通檔案，日後換方案只要改產生端，rumors-api 不用動。

PoC 的驗收線如下。任何一項不過就改採方案 C（流程見 §7.5）：

- 以 `spriteSheets` 產生單張、高 240 的 JPEG。輸出檔名不是驗收條件，直接作為變體名稱即可（§5.4）。
- 以 production 的真實 AUDIO 檔為輸入，產生前 30 秒的 m4a。
- 用 20 支涵蓋短片、長片、直式、橫式、無 faststart、無聲的真實 production 影片跑完整流程。全部成功，或失敗的都是壞檔。
- 從帳單確認 sprite 是否另外計費，總成本仍在 §8 的量級。

同一批影片也要統計黑畫面縮圖的比例。比例偏高時，先調整取幀時間點。

PoC 結果見 §4.6：前三項通過，抽查沒有黑畫面。第四項後來也通過：帳單確認 sprite 不另計費（2026-12-18，§11 #4）。

**觸發方式（已決定，§11 #16）：** rumors-api 在 `CreateMediaArticle` 建立新的 VIDEO 文章後直接呼叫 `createJob`，以建立文章時的同一次探測決定 sprite 高度（§11 #21）。`replaceMedia` 換檔後也一樣。時機在建立文章時，而不是上傳完成時，因為 R6 的對象是文章（§3），查詢時存下、沒變成文章的檔案不需要變體（§2.5）。這樣 job 數與文章數相同（§8.1 H2），也只需要一個觸發點與一次探測。權限最少，也不必部署新服務。呼叫失敗或漏掉的項目，寫 error log 並告警，由人工重跑 §9 的 ensure-variants script 補上（MrOrz，2026-12-01：不做排程掃描）。不採用 GCS 事件經 Eventarc 觸發函式的做法，因為它要多部署一個函式，也需要 Eventarc 與 Cloud Run functions 的權限。

### 4.6 PoC 結果（2026-11-21）

**環境：** 在 `industrious-eye-145611`、`asia-east1` 以開發用 service account 建立 job。輸入是 production 的 `original`，輸出一律寫到 `poc-transcoder/` 前綴，沒有寫入 `production/`。

**樣本：** 37 支 VIDEO 與 5 支 AUDIO，全部成功。VIDEO 涵蓋直式、橫式、無聲、10 秒到 300 秒，其中 4 支大於 60 MB。樣本從部分雜湊前綴抽出，大於 130 MB 的檔案沒有測。另外用 ffprobe 掃過 254 支 production VIDEO，沒有找到旋轉過、輸入沒有 faststart 或非 H.264 的檔案，所以這三類沒有測試，也推測在資料中很少見。

| 驗收項目 | 結果 |
| --- | --- |
| `spriteSheets` 產生單張高 240 的 JPEG | 通過。縮圖約 5 到 15 KB，抽查 10 張沒有黑畫面，所有 37 支樣本的縮圖平均亮度皆大於 48（0 到 255） |
| 真實 AUDIO 產生前 30 秒 m4a | 通過。5 支輸出皆為 30 秒，約 247 KB。樣本中沒有短於 30 秒的音訊 |
| VIDEO 完整流程 | 通過。預覽為 H.264 加 AAC 單聲道 64 kbps，中位數約 2.5 MB，最大 2.6 MB，moov 在檔頭，長寬比與原片一致 |
| sprite 是否另外計費 | 當時尚未確認。2026-12-18 帳單確認不另計費（§11 #4） |

**效能：** 82 個 job 的處理時間中位數 1.7 秒，第 95 百分位 3.6 秒，最長 5 秒，與輸入長度（到 5 分鐘）無明顯關係。同時送出 40 個 job 全部成功，其中 38 個在 2 秒內開始，2 個約 2 分鐘後才開始。超過 40 個並發時的配額行為沒有測。

**使用 Transcoder 時要注意的事：**

1. **剪輯終點不能超過片長。** `editList` 的 `endTimeOffset` 大於輸入長度時 job 會失敗。必須先取得片長，並設為 min(30, 向下取整的片長)。
2. **無音軌的輸入不能宣告音訊串流。** 否則 job 失敗，錯誤是 atom 沒有音軌。必須先知道有沒有音軌。
3. **sprite 的尺寸欄位是 `spriteWidthPixels` 與 `spriteHeightPixels`，只填高度即可。** 影片串流的欄位則是 `heightPixels`，兩者名稱不同。PoC 當時記為寬高都必填，但實際遇到的錯誤是欄位名稱寫錯。2026-11-27 補測確認只填高度可行（見下方補測），所以建立 job 前不需要知道影片的長寬比。
4. **單聲道要指定 `channelLayout`。** `channelCount = 1` 要搭配 `["fc"]`。
5. **輸出檔名固定規則：** sprite 是 `<filePrefix>0000000000.jpeg`，影片是 `<mux key>.mp4`。純音訊的 mp4 容器副檔名也是 `.mp4`，不是 `.m4a`。
6. **API 啟用後的第一個 job 失敗過一次**，錯誤是 Cloud Storage 權限不足，重送後成功。推測是 service agent 剛啟用，尚未確認。

**對流程的影響：** 上述 1 與 2 只在剪輯或宣告音訊串流時發生。整支影片的 spritesheet 兩者都不需要（§5.5），所以建立 job 前不必為此探測。（2026-12-18 起為了決定 sprite 高度，仍要探測長寬比，§11 #21。）

**補測（2026-11-27）：** 以一支 10 秒、476 × 854 的直式 production 影片，送出 §7.1 的 job 設定（不設 `editList`、不宣告音訊串流、所有尺寸只填高度），輸出寫到 `poc-transcoder/sprite-hcheck/`。job 成功，結果如下：

| 輸出 | 設定 | 實際 |
| --- | --- | --- |
| thumbnail | `spriteHeightPixels` 240，`totalCount` 1 | 132 × 240，8 KB |
| preview | `spriteHeightPixels` 180，4 × 3，`totalCount` 12 | 400 × 540，每格 100 × 180，51 KB。12 格平均分布於整支影片 |
| 附帶的 mp4 | `heightPixels` 360，無音訊 | 200 × 360，與原片等長，462 KB |

寬度由 Transcoder 依原片比例計算，並向下取為偶數。

**尚未驗證：** sprite 計費、job 狀態保留多久、損毀檔案的行為、短於 30 秒的音訊、超過 40 個並發 job 的配額、極短影片（1 秒以下）的 spritesheet。（以上是 PoC 當時的清單。sprite 計費與 job 狀態保留期限後來已確認，見 §11 #4 與 §7.2。）

## 5. thumbnail 與 preview 規格

以下是依 §2.4 的 Penpot 尺寸提出的**建議值**，不是設計稿已定案的值。與設計稿有落差的地方標為待確認。

### 5.1 VIDEO

| 變體 | 型態 | 規格 | 對應的 Penpot 位置 |
| --- | --- | --- | --- |
| `jpg240h0000000000.jpeg`（THUMBNAIL） | 靜態 JPEG | 高 240 px，等比縮放，不放大，品質比照現有 IMAGE 的 `jpg240h`。由 Transcoder 的 `spriteSheets` 在固定時間點取一幀（起始值 1 秒），無法自動避開黑畫面（§4.1） | 列表卡 120 × 120（2 倍螢幕 240 × 240）。前端用 `object-fit: cover` 裁成方形，與 IMAGE 的處理一致 |
| `sprite0000000000.jpeg`（PREVIEW） | 靜態 JPEG spritesheet，沒有聲音 | 從整支影片平均取 12 幀，排成 4 × 3，quality 80。每格高度依方向而定：橫式 180 px，直式與正方形 290 px；探測讀不到寬高時用 180。寬度依原片比例計算。橫式 16:9 約 1280 × 540，直式 9:16 約 652 × 870。實測大小：橫式 180 中位數 100 KB、最大 173 KB，直式 290 中位數 107 KB、最大 167 KB（§5.6）。格數由設計師確認（2026-12-02，§5.5），高度在 2026-12-18 決定（§5.6）。檔名不含高度，因為高度隨影片而變 | 訊息頁欄寬 658、手機 303。詳情頁的呈現見 §5.5 |

變體名稱就是 Transcoder 的輸出檔名，命名方式見 §5.4。

**短於 5 秒的影片沒有變體。** [Transcoder API 文件的 `Input.uri`](https://docs.cloud.google.com/transcoder/docs/reference/rpc/google.cloud.video.transcoder.v1) 要求輸入至少 5 秒。thumbnail 與 preview 出自同一個 job，所以兩者都沒有，resolver 回傳 `null`，畫面維持現狀。這個行為尚未實測，這類影片的占比也沒有量。

**THUMBNAIL 必須是 JPEG 或 PNG。** LINE bot 把 `THUMBNAIL` 直接放進 Flex Message 的 image 元件（§2.6）。依 [LINE Messaging API 的 OpenAPI 定義](https://github.com/line/line-openapi/blob/main/messaging-api.yml)（`FlexImage.url`），限制是：HTTPS（TLS 1.2 以上）、JPEG 或 PNG、最大 1024 × 1024 px、最大 10 MB、URL 最長 2,000 字元。這個縮圖符合以上全部。現行 signed URL 約 700 字元。日後若要把 THUMBNAIL 改成 webp、GIF 或短片，LINE bot 會壞，必須另開變體。

Transcoder 的 job 至少要有一個影片串流，所以每個 job 都會附帶輸出一支 mp4。它設為 H.264、高 360、無音訊，檔名 `discard.mp4`，不是變體，job 成功後刪除（§7.1）。Transcoder 依這支 mp4 的長度計費，所以它必須是 SD（小於 1280 × 720）。

縮圖與 spritesheet 的參數：JPEG，quality 80，尺寸只填高度（`spriteHeightPixels`），寬度由 Transcoder 依原片比例計算（§4.6）。

### 5.2 AUDIO

| 變體 | 型態 | 規格 |
| --- | --- | --- |
| THUMBNAIL | 不產生，resolver 回傳 `null` | 網站顯示聲音圖示。已確認不需要由檔案產生波形圖（§11 #15） |
| PREVIEW | 不產生，resolver 回傳 `null` | 未登入者先看逐字稿，要聽原檔就登入（MrOrz，2026-11-25）。設計師的畫面見 §5.5 |

逐字稿存在 `Article.text`。這個欄位沒有登入條件，未登入者與 LINE bot 都拿得到。AI 逐字稿由 `writeAITranscript` 在建立媒體文章時寫入，`genAITranscript` 負責補寫，使用者也可以編輯（rumors-api master，2026-12-01 讀取）。實測（2026-12-01）AUDIO 共 324 篇，其中 98 篇（約 30%）的 `text` 是空的。這些文章在未登入時沒有逐字稿，只會看到聲音圖示與登入提示。

AUDIO 沒有任何變體，所以不建立 Transcoder job，補產 script 也不處理 AUDIO。PoC 確認過 Transcoder 可以輸出前 30 秒的 m4a（§4.6），日後若要恢復 AUDIO 的 preview，可以沿用當時的設定（AAC 64 kbps 單聲道，輸出檔名 `m4a-30s.mp4`）。

Penpot 沒有聲音的專屬設計。列表卡 120 × 120 的聲音圖示樣式（圖示加時長，或只用「語音訊息」badge）由設計師決定，不需要後端產生檔案。

LINE bot 維持現狀：聊天室的候選訊息因為 `THUMBNAIL` 是 `null`，不放 hero 圖，只顯示文字。LIFF 文章頁因為 `PREVIEW` 是 `null`，繼續顯示「Preview not supported yet」（§2.6）。

### 5.3 第一版不做的型態

設計稿目前沒有影音專屬的設計（§2.4），列表卡是否要動態效果尚未確定（§11 #8）。下面兩種型態第一版先不做，理由是需求與技術限制：

| 型態 | 第一版不做的理由 |
| --- | --- |
| 動態 GIF | LINE bot 的 `THUMBNAIL` 只能是 JPEG 或 PNG（§5.1），所以不能放在 THUMBNAIL 下，要另開變體。檔案大小也未知（研究文件的筆記提到 Cloudflare 的 GIF 可能十幾 MB，未實測，**待確認**） |
| 5 秒 2 倍速短片當 thumbnail（#334 做法） | 同樣不符合 LINE 的 `THUMBNAIL` 限制。短片比靜態圖多載入與解碼的負擔，也需要另開變體 |

第一版只做靜態 JPEG，是因為它是 LINE bot 唯一能用的 `THUMBNAIL` 型態。列表卡是否要動態效果，由設計師決定（§11 #8）。決定後再於 preview 之外新增變體，不影響本文其他部分。

### 5.4 變體名稱

直接以 Transcoder 的輸出檔名作為變體名稱：

```
production/video/<hash>/original
production/video/<hash>/jpg240h0000000000.jpeg
production/video/<hash>/sprite0000000000.jpeg
```

附帶的 `discard.mp4` 在 job 成功後刪除，不留在這個目錄（§7.1）。

AUDIO 沒有變體，`production/audio/<hash>/` 下只有 `original`。

PoC 確認 Transcoder 無法輸出不帶流水號或副檔名的檔名（§4.6），所以無法沿用 IMAGE 的 `jpg240h`、`webp600w` 這類名稱。media-manager 的 `parseFilename()` 以路徑最後一段作為變體名稱，含副檔名也能正常 `get()` 與 `getFile()`，所以不必改名或搬移檔案，resolver 也不需要對照表。

### 5.5 整支影片的 spritesheet（2026-11-25 定案）

原本的 PREVIEW 是前 30 秒的 H.264 mp4（PoC 已驗證，§4.6）。MrOrz 在 PR 討論中提議改為整支影片的 spritesheet，已定案：

- **VIDEO 的 PREVIEW 改為整支影片的 spritesheet。** 從整支影片平均取出多張畫面拼成一張 JPEG，沒有聲音，可以對整支影片一目瞭然。規格見 §5.1。
- **AUDIO 不放 PREVIEW。** 見 §5.2。
- **LIFF 不改為載入原檔，先顯示 spritesheet（MrOrz，2026-12-01，§11 #20）。** LINE bot 不取得 ORIGINAL，`attachmentUrl` 的 `appId` 條件維持不變。

影響：

- **不需要探測片長、音軌與長寬比。** （長寬比後來改為要探測，用來依方向決定 sprite 高度，見 §5.6、§11 #21。片長與音軌仍不影響 job 設定。）不剪輯就不會發生剪輯終點超過片長的失敗。job 不宣告音訊串流，沒有音軌的影片也不會失敗。sprite 只填高度即可（§4.6 補測）。原本 §11 #19 的探測問題因此不存在。
- **費用依片長計算。** sprite 的 `startTimeOffset`、`endTimeOffset` 與 `totalCount` 都以輸出的時間軸為準，所以 sprite 要涵蓋整支影片，附帶的 mp4 就必須是整支影片，無法靠剪短影片串流壓低費用。補產約 US$636，每月約 US$10（§8.3）。
- **LINE bot 要修改。** LIFF 文章頁以 `<video controls>` 播放 VIDEO 的 `PREVIEW`（§2.6），PREVIEW 改為 JPEG 後無法播放，所以 LIFF 文章頁改為以 `<img>` 顯示 spritesheet。LIFF 經 LINE bot server 以 `x-app-secret` 呼叫 rumors-api，rumors-api 看到的是 LINE bot 的 `appId`，而 `attachmentUrl` 只對 `WEBSITE` 回傳 ORIGINAL，這個條件不變。AUDIO 的 LIFF 文章頁維持現狀，不放 PREVIEW，使用者改看逐字稿。
- **文章詳情頁的呈現已由設計師決定（2026-12-02）。** 12/01 的第一版是一次只顯示一格、hover 時輪播。MrOrz 認為一次看到多格比較有用：查核者能很快認出看過的影片，也能看到大量直式影片排開的樣子。12/02 在 Discord 討論後改為整張網格，取代第一版。前端的互動細節（鍵盤操作、提示的無障礙設定）在 cofacts.ai 實作時處理，本文記錄結論：
  - 格數與尺寸：12 格（4 × 3）、每格高 180 px 照用，job 設定因此定案。每格高度後來在 2026-12-18 改為依方向分組（§5.6）。
  - 未登入的 VIDEO：顯示整張格狀 spritesheet，不放播放鍵或任何圖示。桌機 4 欄，手機 2 欄（4 欄在手機上每格太小）；直式影片在手機可維持 4 欄，依實際畫面調整。點擊或輕點格子時，在游標或手指旁出現「登入後即可播放完整影片」的提示，約 2 秒後消失，不附按鈕，螢幕閱讀器要能唸出（`aria-live`）。替代文字為「影片畫面總覽，共 12 格」。
  - 已登入的 VIDEO：播放器自己佔一行放在最上面，格狀 spritesheet 放在下面，讓查核者快速確認是不是看過的影片。播放器封面用 thumbnail，`preload` 設為 `none`，按播放才下載原檔。點格子跳到該時間點需要影片時長，時長已存在 `articles.attachmentMetadata.duration`（§11 #21），前端可以接著做。
  - 未登入的 AUDIO：顯示播放器，整個設為 50% 透明且不能操作（與設計系統的停用狀態一致）。播放器中央疊一個鎖頭圖示與「登入後收聽」，這段文字不跟著變淡，底色用卡片底色。點擊播放器時出現「登入後即可收聽完整語音」的提示，約 2 秒後消失。下方顯示逐字稿；沒有逐字稿時顯示「這則語音訊息還沒有逐字稿，登入後可收聽原檔」（§5.2）。
  - 前端要把 spritesheet 切成格子，格寬與格高可由圖片尺寸除以 4 與 3 得到，不需要 API 另外回傳。

各處在實作前後的行為如下。「現在」依 §2.6 與 §2.8 讀到的程式碼，「（現狀）」表示不變，畫面樣式由前端與設計師決定。

| 位置 | 使用者 | VIDEO 現在 | VIDEO 之後 | AUDIO 現在 | AUDIO 之後 | 要改程式 |
| --- | --- | --- | --- | --- | --- | --- |
| rumors-site 列表等 9 處（`Thumbnail.tsx`，§2.8） | 未登入 | 「Preview not supported yet」 | THUMBNAIL 縮圖 | 「Preview not supported yet」 | 聲音圖示 | 是：VIDEO 改 `<img>`，AUDIO 改圖示 |
| | 已登入 | 自動播放整支原檔（靜音） | THUMBNAIL 縮圖 | `<audio>` 播放原檔 | 聲音圖示 | 同上 |
| rumors-site 詳情頁 | 未登入 | 提示登入 | （現狀） | 提示登入 | （現狀） | 否 |
| | 已登入 | 播放原檔 | （現狀） | 播放原檔 | （現狀） | 否 |
| cofacts.ai 列表卡（cofacts/ai#207） | 不分 | 「影片 / 無法預覽」 | THUMBNAIL 縮圖 | 「語音訊息」placeholder | （現狀） | 是：開始傳 VIDEO 的 THUMBNAIL |
| cofacts.ai 詳情頁（cofacts/ai#203） | 未登入 | 提示登入 | 整張格狀 spritesheet（設計師，2026-12-02） | 提示登入 | 停用的播放器加鎖頭與「登入後收聽」，下方是逐字稿 | 是 |
| | 已登入 | 播放原檔 | 播放器在上、格狀 spritesheet 在下，封面用 thumbnail（設計師，2026-12-02） | 播放原檔 | （現狀） | 是 |
| LINE 聊天室候選訊息 | 不分 | 不放 hero | hero 為 THUMBNAIL | 不放 hero | （現狀） | 否 |
| LIFF 文章頁 | 不分 | 「Preview not supported yet」 | 整張顯示 spritesheet（§11 #8、#20） | 「Preview not supported yet」 | （現狀），下方原本就顯示 `text` | 是 |
| LIFF 瀏覽紀錄 | 不分 | 文字 | （現狀） | 文字 | （現狀） | 否 |
| 任何位置，變體尚未產生或 job 失敗 | 不分 | | 與「現在」相同，THUMBNAIL 與 PREVIEW 皆為 `null`（§10） | | （現狀） | 否 |

使用者拿到的內容變少的只有 rumors-site 的列表：登入者原本在列表上自動播放整支原檔、直接播放 AUDIO，之後改為靜態縮圖與聲音圖示。這是刻意的取捨。列表上自動播放整支原檔很耗流量，cofacts.ai 的列表卡也不這樣做。要看或聽原檔，就進詳情頁。

### 5.6 sprite 解析度與檔案大小實驗（2026-12-18）

實驗當時 §5.1 的 sprite 是 4 × 3、每格高 180、quality 80。backfill 之後很難改，所以要在 backfill 前，用真實轉檔確認夠不夠用。

**結論（2026-12-18）：** 依方向分組，橫式每格高 180，直式與正方形 290。這是下面唯一能同時讓直式手機達 2x、橫式最大值在 200 KB 內的組合。建立 job 前用 mediainfo.js 探測方向。檔案本身讀不到寬高時用 180。讀 GCS 這類暫時失敗時重試一次，仍失敗也用 180 建 job，並回報 Rollbar。兩者都不擋建立文章（§11 #21）。

**目前的實測（真實 Transcoder 轉檔，3 支 production 影片，各一個 job 輸出 5 組 sprite）：**

| 每格高 / quality | 橫式 640×360，90 秒 | 直式，301 秒 | 直式，55 秒 |
| --- | --- | --- | --- |
| 180 / 80（§5.1 現況） | 150 KB（1280×540） | 54 KB（400×540） | 41 KB（400×540） |
| 180 / 60 | 103 KB | 37 KB | 27 KB |
| 216 / 70 | 162 KB（1536×648） | 56 KB（480×648） | 43 KB（480×648） |
| 240 / 60 | 161 KB | 58 KB | 43 KB |
| 240 / 70 | 190 KB（1704×720） | 68 KB（536×720） | 51 KB（536×720） |
| 290 / 90 | 451 KB（2056×870） | 161 KB（648×870） | 132 KB（648×870） |

橫式 180/80 的 150 KB 與 H4 的估計相符。橫式來源只有 640×360，240 高已接近來源解析度。

**production 影片的來源（抽樣 99 支，2026-12-18）：** 橫式 16%、直式 80%、方形 4%。短邊 ≤360 佔 9%，361 到 480 佔 20%，481 到 720 佔 70%，沒有 1080p。時長中位數 101 秒，第 90 百分位 252 秒，最長 300 秒。

**第一段實驗：固定 quality 70，各種每格高（12 支抽樣影片，真實轉檔）：**

| 每格高 | 橫式 KB（中位數 / 最大） | 橫式每格寬 | 手機橫式 2 欄倍率 | 直式 KB（中位數 / 最大） | 直式每格寬 | 手機直式 4 欄倍率 |
| --- | --- | --- | --- | --- | --- | --- |
| 180 | 82 / 140 | 320 | 2.1 | 42 / 60 | 100 | 1.35 |
| 216 | 104 / 185 | 384 | 2.5 | | | |
| 240 | 123 / 215 | 426 | 2.8 | 65 / 99 | 134 | 1.8 |
| 290 | 166 / 288 | 514 | 3.4 | 87 / 137 | 162 | 2.2 |
| 360 | 221 / 390 | 640 | 4.2 | 119 / 193 | 202 | 2.7 |
| 400 | | | | 135 / 226 | 224 | 3.0 |

橫式與直式各 6 支，其中短邊 481 到 720 與 ≤480 各佔一部分。倍率是每格寬除以版面每格 CSS 寬（手機橫式 151、手機直式 74，桌機橫式 258 時 180 高約 1.24、290 高約 2.0）；桌機直式的版面寬度未定，沒有算。大小最大的是 640×368 的橫式與 480×854 的直式，來源本身壓縮雜訊多。這一段只比較每格高，quality 固定為 70。

**第二段實驗：quality 統一為 80（現況設定），同一批 12 支影片重跑，只比每格高（真實轉檔）：**

| 方向 · 每格高 | 中位數 KB | 最大 KB | 手機倍率 | 電腦倍率 |
| --- | --- | --- | --- | --- |
| 橫式 · 180 | 100 | 173 | 2.12 | 1.24 |
| 橫式 · 240 | 151 | 266 | 2.82 | 1.65 |
| 橫式 · 290 | 206 | 356 | 3.40 | 1.99 |
| 直式 · 180 | 52 | 73 | 1.35 | 0.60 |
| 直式 · 240 | 80 | 121 | 1.81 | 0.80 |
| 直式 · 290 | 107 | 167 | 2.19 | 0.97 |

中位數與最大是每個方向 6 支抽樣影片各轉一張 q80 sprite 的檔案大小中位數與最大值。12 支中短邊 480 以下 4 支、481 到 720 共 8 支。

手機與電腦的每格寬度是假設值，沒有量過真實版面，待設計師修正，倍率也會跟著變：手機以 375 寬計，橫式一列 2 格約 151 CSS px，直式一列 4 格約 74；電腦內容區約 1040，橫式一列 4 格約 258，直式一列 6 格約 167。倍率是 sprite 每格像素寬除以該每格 CSS 寬。

以「直式手機 2x 倍率 ≥ 2、橫式最大值 ≤ 200 KB」為標準：直式只有 290 高達到 2x（2.19，最大 167 KB）。橫式只有 180 高的最大值在 200 KB 內（173 KB），240 高最大 266 KB 已超過。所以單一高度無法同時滿足；橫直分組（橫式 180 高、直式 290 高）可以，代價是要先探測長寬比（約 0.2 秒 / 支）。電腦直式在任何高度都達不到 2x。

**已回答（2026-12-18）：**

- 手機直式偏軟：直式改為 290 高，手機 4 欄約 2.19 倍。
- 橫直是否分組：分組（§11 #21）。
- 橫式是否壓到約 100 KB：橫式 180、quality 80 的中位數是 100 KB，最大 173 KB，quality 維持 80。

**仍開放，第一版不做：**

- 桌機另做一組較大的變體。桌機直式在任何高度都到不了 2x。
- 用真實版面寬度重算倍率。上面的寬度是假設值，待設計師提供。

原本規劃的 20 支以上抽樣與盲測不做。backfill 之後若要改高度，需要重建 job 並再付一次轉檔費用。

## 6. 存取範圍

### 6.1 規則

| 變體 | 未登入者 | 登入的網站使用者（`appId === 'WEBSITE'`） |
| --- | --- | --- |
| `THUMBNAIL` | 可取得 | 可取得 |
| `PREVIEW` | 可取得 | 可取得 |
| `ORIGINAL` | **不可取得（回傳 `null`）** | 可取得 |

這與 IMAGE 目前的行為相同（§2.1 線上實測）。LINE bot 等非 WEBSITE 的 client 也會拿到 thumbnail 與 preview。這是 #326 原本的需求（thumbnail 給 LINE bot 列表），LINE bot 的程式碼也已經在查詢這兩個變體（§2.6、§2.7）。

### 6.2 儲存位置與 URL 形式

建議**沿用現有做法**：

- **儲存位置：** 與 original 同一個 bucket、同一個目錄（§5.4）。
- **URL 形式：** 與 IMAGE 相同的 GCS V4 signed URL。有效期限 24 到 48 小時（§2.1），每個變體各自簽名。
- **權限控制：** 由 `Article.attachmentUrl` resolver 決定要不要簽名。只有 `ORIGINAL` 加上 `appId === 'WEBSITE'` 才會簽 original 的 URL。其他請求拿不到 original 的 URL。

### 6.3 前提：bucket 不開放匿名讀取（已查證）

上述控制只有在 **bucket 本身不開放公開讀取** 時才完整。理由是：

- `attachmentHash` 是公開的 GraphQL 欄位。
- original 的路徑可以直接由它組出來：`production/video/<hash>/original`。
- 如果 bucket 設為 allUsers 可讀，任何人都能不經 API 直接取得 original。

rumors-api 的 `.env.sample` 寫「Make data public」，與 API 回傳 signed URL 的行為矛盾，所以實測確認（2026-11-13）。以 API 取得的真實 `attachmentHash` 組出路徑，不帶簽名直接請求 `storage.googleapis.com/cofacts-media-collection/...`：

| 請求 | 結果 |
| --- | --- |
| IMAGE 的 `original` | 403 |
| IMAGE 的 `jpg240h` | 403 |
| VIDEO 的 `original` | 403 |
| 列出 `production/video/` 前綴 | 403 |

匿名使用者（allUsers）無法讀取上面四個物件。MrOrz 另外查了 bucket 設定（2026-11-20）：bucket 在 asia-east1，已啟用 uniform bucket-level access，IAM 中沒有 allUsers 與 allAuthenticatedUsers。uniform bucket-level access 讓個別物件不能有自己的公開 ACL，所以上述結果適用於整個 bucket，R2 成立。

### 6.4 替代方案（不建議在第一版採用）

把 thumbnail 與 preview 另外放在一個公開讀取的 bucket 或前綴，用固定、可被 CDN 快取的 URL，original 留在私有 bucket。好處是 URL 不隨每日簽名變動，CDN 命中率高，也能徹底避免 6.3 的風險。代價是要新增 bucket 與 IAM，media-manager 的單一 bucket 假設也要放寬。

流量大到傳輸成本變得明顯時，再考慮這個方案。以 §8 的估算，目前不需要。

### 6.5 文章封鎖後的變體

文章沒有「刪除」狀態，只有 `NORMAL` 與 `BLOCKED`（§2.5）。文章被封鎖後，thumbnail 與 preview 能不能再被取得，取決於 resolver 是否還會為它簽 URL，而不是檔案是否還在：

- bucket 不開放匿名讀取（§6.3），沒有簽名就拿不到檔案。
- 已經發出的 signed URL 在到期前仍然有效，最長 48 小時（§2.1）。這段時間無法收回。
- BLOCKED 的文章仍拿得到 `attachmentUrl`。[`GetArticle`](https://github.com/cofacts/rumors-api/blob/master/src/graphql/queries/GetArticle.js) 以 id 直接載入文章，不看 status，`attachmentUrl` 也不看 status。IMAGE 目前就是如此（§11 #17）。

決定**沿用 IMAGE 的現行做法，不刪除變體檔案**，resolver 也不因封鎖而回傳 `null`。不刪檔的理由有二：

- 封鎖可以解除。刪掉檔案後，解除封鎖時要重新產生。
- 同一個 `attachmentHash` 可能被多篇文章引用。`Article.js` 的程式碼註解寫明，同時建立的兩篇文章可能因 race condition 有相同的 `attachmentHash`（rumors-api `9f1cde8`）。刪除檔案會影響其他仍然正常的文章。

日後若認為 VIDEO 的 preview 風險高於 IMAGE，需要在封鎖時立即無法取得，對策是讓 resolver 對 BLOCKED 的文章一律回傳 `null`，而不是刪檔。這個做法以文章為單位判斷，同一個 `attachmentHash` 若被另一篇正常的文章引用，那篇文章仍然會取得該檔案的 URL。

## 7. 流程設計（方案 A）

### 7.1 概念

```
使用者上傳
  → rumors-api：media-manager 寫 temp/…/original，算 hash 後 move 到 production/<video|audio>/<hash>/original
  → 建立文章時，rumors-api 用 mediainfo.js 以 range 讀取探測寬、高與時長，存進 articles.attachmentMetadata（§11 #21）
     探測暫時失敗時等 1 秒重試一次，仍失敗就不寫入，留給補產
  → VIDEO 文章以同一次探測的方向呼叫 createJob（§4.5）；探測失敗時用橫式高度 180，確保每支新影片都有預覽
     查詢時存下、沒變成文章的檔案不建 job
  → 建立 job 前先檢查變體是否已存在，存在就跳過
  → Transcoder job
      輸入：gs://…/production/video/<hash>/original
      輸出：同一目錄下的 thumbnail 與 preview
  → rumors-api 的 attachmentUrl 在變體存在時回傳 signed URL
```

幾個細節：

- **job 設定：** 一個 H.264 視訊串流 mux 成 `discard.mp4`，加上兩個 sprite：thumbnail 與 preview。不設 `editList`，不宣告音訊串流，尺寸只填高度（§4.6 補測）。preview 的高度依探測到的方向決定（§5.6）。AUDIO 不建立 job（§5.2）。

  ```json
  {
    "elementaryStreams": [
      {"key": "v", "videoStream": {"h264": {"heightPixels": 360, "bitrateBps": 400000, "frameRate": 24, "profile": "main"}}}
    ],
    "muxStreams": [
      {"key": "discard", "container": "mp4", "elementaryStreams": ["v"]}
    ],
    "spriteSheets": [
      {"filePrefix": "jpg240h", "format": "jpeg", "spriteHeightPixels": 240, "quality": 80,
       "totalCount": 1, "startTimeOffset": "1s", "endTimeOffset": "2s"},
      {"filePrefix": "sprite", "format": "jpeg", "spriteHeightPixels": 180 或 290, "quality": 80,
       "columnCount": 4, "rowCount": 3, "totalCount": 12}
    ]
  }
  ```

- **刪除附帶的 mp4：** ensure-variants script 看到兩個變體都在時，刪除 `discard.mp4`，不看 job 狀態（§9.1）。沒有排程掃描（§9.1），新文章影片的這支檔案會一直留著，直到有人重跑 script 為止，補產完成後也要跑一次來清掉。它不在 resolver 查詢的變體名稱中，留著也不會被回傳，只多占儲存空間。
- **Transcoder 直接讀寫 `gs://`，不經過我們的機器。** 方案 C 要處理的記憶體、暫存檔與逾時問題在這裡都不存在。Transcoder 的 service agent 預設就能讀寫同 project 的 bucket（§11 #1）。
- **在 `move` 完成後才建立 job。** media-manager 先把檔案寫在 `temp/`，`move` 後才在正式路徑出現，job 的輸入必須是正式路徑。

### 7.2 狀態怎麼記

不新增資料庫欄位。**變體是否存在，以 GCS 上檔案是否存在為準**，與 media-manager 現在的作法一致。好處是補產、重試與日常觸發共用同一套邏輯：「缺哪個變體就補哪個」。

不寫 job 紀錄。§9 的 script 每次執行時，先列出 Transcoder 保留的 job（`jobs.list`），取每支影片最新的一個 job 判斷狀態。Transcoder 在 job 結束後保留 30 天（`ttlAfterCompletionDays` 的預設值，可設 1 到 90）。超過 30 天的 job 會被刪除，script 就當成從未建立過。

job 屬於哪支影片，看它的輸出目錄 `config.output.uri`。`outputUri` 只在建立時填寫，讀回來一律是空字串（[rumors-api#446](https://github.com/cofacts/rumors-api/issues/446)）。`jobs.list` 每分鐘上限 100 次，script 每頁讀 100 個 job，補產後約 2.2 萬個 job 要讀 220 頁，超過配額時會等待並重試。

建立文章時建立的 job 也會出現在列表中，所以 script 不會在 job 排隊或執行時重複建立。

### 7.3 失敗與重試

| 情況 | 處理 |
| --- | --- |
| `createJob` 呼叫失敗（網路、配額） | 不影響建立文章。寫 error log 並告警，由人工重跑 §9 的 script 補建（§9.1） |
| 建立文章時探測暫時失敗（讀 GCS、載入 WASM） | 等 1 秒重試一次。仍失敗就不寫入 `attachmentMetadata`，用橫式高度 180 建 job，並回報 Rollbar。代價是這支影片若是直式，會一直用橫式高度，因為 script 看到變體已存在就略過。相較之下，沒有預覽的體驗更差（Lance，2026-12-18） |
| job 仍在排隊或執行 | script 讀到最新 job 為 PENDING 或 RUNNING 時略過，計為 `in-progress`。批次模式的 job 可能排隊數小時，這條規則讓重跑不會多付一次費用 |
| job 失敗（壞檔、不支援的編碼、短於 5 秒，見 §5.1） | script 讀到最新 job 為 FAILED 時略過，計為 `failed`，log 記下 job 的錯誤。加 `--retry-failed` 才重建 |
| job 成功但變體不存在 | 視為 bug，計為 `missing-after-success` 並寫 error log。不自動重建，以免掩蓋輸出路徑或設定的錯誤 |
| 變體尚未產生完成時使用者就請求 | resolver 回傳 `null`，前端顯示 placeholder（§10） |

Transcoder 預設保留 job 30 天（§7.2）。超過 30 天的失敗 job 查不到，script 會當成從未建立而重建一次。沒有排程後，兩次執行的間隔由人決定，所以 30 天內重跑不會重複付費。

### 7.4 觀測

- script 每次執行輸出統計：完成、新建、排隊或執行中、失敗、成功但缺變體、沒有 `attachmentMetadata` 的數量。
- 每支失敗的 job 以名稱與錯誤寫進 log。費用從 GCP 帳單讀，因為 Transcoder 依輸出長度計費，與處理時間無關（§8.3）。

### 7.5 若改採方案 C

PoC 未達標時，產生端換成 Cloud Run 上的 ffmpeg，其他部分（變體名稱、狀態以 GCS 為準、resolver、§9 的 script）不變：

- GCS 事件經 Eventarc 觸發 Cloud Run 服務（concurrency 1，max instances 設上限以限制花費）。服務以 ffmpeg 產生變體，以「不覆蓋」條件寫回 GCS（`ifGenerationMatch=0`），讓重複送達的事件不會重複寫入。
- ffmpeg 輸入用 signed URL 或 GCS FUSE，不要先下載整檔到 `/tmp`。Cloud Run 的檔案系統是記憶體檔案系統，下載長影片會吃掉記憶體配額。
- THUMBNAIL 改用 ffmpeg 的 `thumbnail` 濾鏡挑代表幀。AUDIO 第一版沒有 thumbnail（§5）。日後若需要，可用 `showwavespic` 產生波形圖。
- 壞檔寫入失敗標記並回傳 2xx 停止重試。一直失敗的事件送到 Pub/Sub dead-letter topic 並告警。
- 採用前的驗收線：20 支真實影片在 2 vCPU、2 GiB 上，每支處理時間中位數 ≤ 60 秒、p95 ≤ 180 秒，沒有 OOM。

## 8. 成本估算

### 8.1 假設

| # | 假設 | 來源 |
| --- | --- | --- |
| H1 | 既有 VIDEO 21,598、AUDIO 324 | §2.5 |
| H2 | 每月新增約 330 支 VIDEO、16 個 AUDIO（取近 365 天的平均，偏保守）。job 在建立文章時建立（§4.5），所以 job 數等於文章數。查詢時存下、沒變成文章的影片不建 job | §2.5（GCS 影片原檔約 4 萬個，文章約 2.16 萬篇） |
| H3 | VIDEO 平均長度 117 秒（約 1.96 分鐘）。方案 A 依整支影片計費（§5.5），方案 B 的儲存費也依片長計算 | 隨機抽樣 300 支實測（§2.5）。方案 B 的表格仍以 1／3／5 分鐘三種情境表示 |
| H4 | VIDEO preview（spritesheet）約 150 KB、thumbnail 約 15 KB（取上限）。AUDIO 不產生變體 | thumbnail 為 PoC 實測。spritesheet 依方向分組後實測（§5.6，2026-12-18）：橫式 180 中位數 100 KB、最大 173 KB，直式 290 中位數 107 KB、最大 167 KB。兩者的中位數都低於 150 KB，所以 150 KB 仍是偏高的估計，§8.5 的金額不變 |
| H5 | 方案 C 每支處理 30／60／180 秒，2 vCPU、2 GiB | 假設，待 PoC 驗證 |
| H6 | 傳輸以 US$0.12 / GiB 估算 | 官方 Premium Tier 網際網路傳出，到亞洲（韓國與印尼除外），1 GiB 到 1,024 GiB 區間 |
| H7 | 實際請求量（列表曝光、preview 播放次數） | **查不到，待確認**。以單位成本表示，不假設總量 |

### 8.2 單價（官方，2026-11-10 查詢）

| 項目 | 單價 | 來源 |
| --- | --- | --- |
| Transcoder SD（小於 1280 × 720） | US$0.015 / 輸出分鐘 | [Transcoder pricing](https://cloud.google.com/transcoder/pricing) |
| Transcoder 純音訊輸出 | US$0.005 / 輸出分鐘 | 同上 |
| Cloudflare Stream 儲存 | US$5 / 每月每 1,000 分鐘（預付） | [Stream pricing](https://developers.cloudflare.com/stream/pricing/) |
| Cloudflare Stream 播放 | US$1 / 1,000 播放分鐘 | 同上 |
| Cloud Run（依請求計費）CPU | US$0.000024 / vCPU 秒 | [Cloud Run pricing](https://cloud.google.com/run/pricing)，Tier 1（含 asia-east1） |
| Cloud Run（依請求計費）記憶體 | US$0.0000025 / GiB 秒 | 同上 |
| Cloud Run 免費額度（依請求計費） | 每月 180,000 vCPU 秒、360,000 GiB 秒、200 萬次請求，約合 US$5.2 | 同上 |
| GCS Standard 儲存，asia-east1 | 約 US$0.02 / GiB 月（頁面列 US$0.000027397 / GiB 小時） | [Cloud Storage pricing](https://cloud.google.com/storage/pricing)。asia-east1 在頁面中出現在兩個價格群組，需以 SKU 確認（待確認，量級不影響結論） |
| GCS Class A 操作（單一 region） | US$0.005 / 1,000 次 | 同上 |
| 網際網路傳出，到亞洲，1 GiB 到 1,024 GiB | US$0.12 / GiB，每月前 1 GiB 免費 | [Network pricing](https://cloud.google.com/vpc/network-pricing) |

Cloud Run 這裡取依請求計費的單價（比 Job 與依實例計費的 US$0.000018 / vCPU 秒貴），因此是偏高的估計。

### 8.3 轉檔成本

**一次性補產（既有 21,598 VIDEO，AUDIO 不產生變體）：**

| 方案 | 計算 | 金額 |
| --- | --- | --- |
| A：Transcoder（整支影片的 spritesheet） | 21,663 × 1.96 分鐘 × US$0.015。AUDIO 不產生 | **約 US$636**（以抽樣平均的 95% 信賴區間計算為 US$587 到 687）。sprite 不另計費（2026-12-18 帳單確認：3 個 job 共 7.48 分鐘，US$0.112，與單價相符，§11 #4）。正式上線每個 job 只有 1 支 `discard.mp4`，加 THUMBNAIL 與 PREVIEW 兩張 sprite，費用以 `discard.mp4` 的分鐘數計。`discard.mp4` 必須鎖在 SD（高 360，§5.1）：若沒指定解析度而繼承來源，可能被當成 HD 計費，費用約加倍（約 US$1,270，推測） |
| B：Cloudflare Stream | 無轉檔費（ingest 與 encoding 免費）。儲存費見下 | 儲存費另計 |
| C：Cloud Run | 每支成本 = 秒數 × (2 × 0.000024 + 2 × 0.0000025) = 秒數 × US$0.000053。21,598 支 | 30 秒 US$34；60 秒 US$69；180 秒 US$206。未扣免費額度約 US$5.2 |
| 參考：A，前 30 秒 mp4（已不採用，§5.5） | 21,598 × 0.5 分鐘 × US$0.015 | 約 US$162 |

**每月新增（約 330 VIDEO）：**

| 方案 | 金額 |
| --- | --- |
| A | 330 × 1.96 分鐘 × US$0.015 = **約 US$10** |
| C | 330 × 每支成本 = 30／60／180 秒情境分別約 **US$0.52／1.0／3.1** |

以上以文章數計。job 在建立文章時建立，沒變成文章的影片不產生（§4.5、H2）。

### 8.4 方案 B 的儲存費

儲存費以整個影片庫的總分鐘數計價，每 1,000 分鐘 US$5 每月：

| 平均長度 | 總分鐘數（21,598 支） | 區塊數 | 每月 | 每年 | 每新增 330 支影片，每月再增加 |
| --- | --- | --- | --- | --- | --- |
| 1 分鐘 | 21,598 | 22 | US$110 | US$1,320 | US$1.65 |
| 3 分鐘 | 64,794 | 65 | US$325 | US$3,900 | US$4.95 |
| 5 分鐘 | 107,990 | 108 | US$540 | US$6,480 | US$8.25 |

這是 recurring 費用，AUDIO 若也要存則另外加上。播放費 US$1 / 1,000 分鐘另計。Cloudflare 文件寫明「檢視動畫縮圖不計入播放分鐘」，靜態縮圖是否計費文件未說（待確認）。

### 8.5 儲存與傳輸（三個方案共通，Stream 除外）

| 項目 | 計算 | 金額 |
| --- | --- | --- |
| GCS 儲存（thumbnail 加 preview） | 21,663 支 VIDEO × 165 KB ≈ 3.4 GiB × US$0.02 | **約 US$0.07 每月** |
| GCS 寫入操作 | 3 個物件（含附帶的 mp4）× 21,663 = 64,989 次 Class A × US$0.005 / 1,000。刪除不收費 | **約 US$0.32（一次性）** |
| 傳輸：每 1,000 次 preview 載入 | 1,000 × 150 KB ≈ 0.14 GiB × US$0.12 | **約 US$0.02** |
| 傳輸：每 1,000 次 thumbnail 載入 | 1,000 × 15 KB ≈ 0.014 GiB × US$0.12 | **約 US$0.002** |

signed URL 每天換一次簽名，瀏覽器與 CDN 的快取命中會受影響，所以以上是偏高的估計。即使每月有 10 萬次 preview 載入，傳輸費也只有約 US$2。實際請求量待確認（H7）。

### 8.6 總結

| 方案 | 補產（一次性） | 每月固定成本 | 備註 |
| --- | --- | --- | --- |
| A | 約 US$636 | 約 US$10（以文章數計，H2）。儲存費可忽略 | sprite 不另計費（§11 #4） |
| B | 0 | US$110 到 540 加播放費 | 持續增加 |
| C | US$34 到 206 | 約 US$1.6 到 4.3（轉檔 0.55 到 3.3 加儲存 1） | 處理時間待實測。未計入 Eventarc、Pub/Sub、Artifact Registry 的費用，量級預期很小，待確認 |

## 9. 既有檔案補產（backfill）與上線

### 9.1 做法

寫一支可重複執行的 script「ensure variants」，放在 rumors-api 的 `src/scripts/`，沿用 [`backfillVertexEmbeddings.ts`](https://github.com/cofacts/rumors-api/blob/9f1cde8/src/scripts/migrations/backfillVertexEmbeddings.ts) 的模式（`getAllDocs` scroll、`cli-progress`、`--limit`、`--concurrency`、`--from`、指數退避重試）。

**補產分兩段（2026-12-18）：** 先跑 `fillAttachmentMetadata`，對所有有文章的圖片、影片與音訊補 `attachmentMetadata`，已有 `error` 的不再探測。再跑下面步驟所述的 ensure-variants，依已存的方向建 job（§11 #21）。

1. 以 scroll 走訪 `articles` 中 `articleType` 為 VIDEO、`status` 為 `NORMAL` 的文件。AUDIO 沒有變體，不需要走訪（§5.2）。BLOCKED 的文章不補產，沒有變體時 resolver 回傳 `null`，維持現狀（§6.5）。
2. 對每個 `attachmentHash` 呼叫 `mediaManager.get()`，檢查缺少哪些變體。preview 高度讀文章已存的 `attachmentMetadata`，這支 script 不探測。沒有 `attachmentMetadata` 的文章先跳過，計為 `no-metadata`。有 `error` 但沒有寬高的，用 180。
3. 變體齊全的項目，刪除附帶的 `discard.mp4`（§7.1）。
4. 依執行開始時列出的 job（§7.2），略過最新 job 為排隊中、執行中、失敗，或成功但缺變體的項目（§7.3）。
5. 對其餘缺少變體的項目建立批次模式的 Transcoder job。
6. 執行結束時輸出各結果的數量。script 不寫紀錄，重跑只會處理仍缺變體的項目。

**不做排程掃描**（MrOrz，2026-12-01）。既有檔案由這支 script 一次性補產，與 `backfillVertexEmbeddings.ts` 放在同一個資料夾。新的 VIDEO 文章在建立的當下由 rumors-api 建立 job（§4.5），不再有定期掃描補漏。這樣補產與手動重跑共用同一套邏輯，狀態都以 GCS 為準，script 可以隨時中斷、重跑，但不能同時跑兩個。job 清單只在開始時讀一次，同時跑會替同一支影片重複建立 job，重複付費。

沒有排程後，漏掉或失敗的項目要靠人發現，所以要補兩件事：

- **`createJob` 呼叫失敗時寫 error log 並觸發告警**（§7.3）。這是新 VIDEO 文章唯一的補漏入口，不能只寫一般 log。
- **失敗與漏掉的項目由人工重跑 script 補上**，需要時加 `--from` 縮小範圍、加 `--retry-failed` 重試失敗項目。重建會建立新的 job，失敗的 job 是否計費待確認。

### 9.2 順序與節奏

- **不指定順序。** production 的開關在補產完成並驗收後才開啟（§9.5），補產期間使用者看不到變體，所以先補哪些不影響結果。`getAllDocs` 也不支援排序，沿用即可。
- **用批次模式，分批送出。** 批次模式每個 region 同時執行上限 10 個 job，排隊上限 10,000 個（§4.4）。script 依排隊量分批建立 job，不要一次送出 21,922 個。日常上傳若用互動模式，兩者不會互相搶配額（此行為待確認）。
- **先用 `--max-jobs 50` 小批次驗證**設定與輸出，再放大。`--max-jobs` 限制建立的 job 數，也就是費用；`--limit` 限制走訪的文章數，重複執行會走訪同一批。
- **預估時間：** PoC 實測每個 job 的處理時間中位數 1.7 秒、最長 5 秒（§4.6）。同時 10 個 job，即使每個都要 5 秒，每分鐘也能處理 120 個，所以瓶頸是建立 job 的 API 配額（mutation 每分鐘 100 次，§4.4）。21,922 項約 3.7 小時。排隊時間會再拉長一些，PoC 中最長約 2 分鐘。配額能否提高待確認。

### 9.3 驗收

- script 結束後統計仍缺變體的項目數與標記失敗的數量，附在維運紀錄中。
- 抽樣 50 支，人工確認 thumbnail 與 preview 內容正確（含直式影片、無聲影片、極短影片），並記下黑畫面縮圖的比例。

### 9.4 若改採方案 C

script 的步驟 3 與 4 改為呼叫 Cloud Run 服務（與日常事件觸發使用同一個處理端點），失敗狀態改讀 §7.5 的失敗標記。併發改由 Cloud Run 的 max instances 限制。其餘邏輯不變。

### 9.5 上線順序與關閉方式

rumors-api 一開始回傳 VIDEO 的 URL，LINE bot 的聊天室與 LIFF 就會跟著改變（§2.6），網站也一樣。這些 client 沒有自己的開關，所以開關放在 rumors-api：新增環境變數 `VIDEO_VARIANTS_ENABLED`，預設關閉。關閉時，VIDEO 與 AUDIO 的 `THUMBNAIL`、`PREVIEW` 維持原本的行為：網站登入者拿到原檔，其他 client 拿到 `null`。開啟後，VIDEO 回傳變體，AUDIO 回傳 `null`。

建立 job 由另一個環境變數 `VIDEO_VARIANT_JOBS_ENABLED` 控制，同樣預設關閉，所以可以先產生變體，之後再開始顯示。

上線順序：

1. **部署 rumors-api，開關關閉。** 內容包括變體常數、存在檢查與開關（§10）。對外行為不變。
2. **開始產生變體。** 開啟 `VIDEO_VARIANT_JOBS_ENABLED`（§4.5），並以 `--max-jobs 50` 跑 script 驗證設定與輸出（§9.2）。
   - **量 job 的端到端時間。** 在 staging 連續上傳 10 到 20 支影片（橫式、直式、長短都要有），再以唯讀的 `jobs.get` 讀每個 job 的 `createTime`、`startTime`、`endTime`。排隊時間是 `startTime − createTime`，處理時間是 `endTime − startTime`，各自記下最小、中位數與最大值。這不另外計費。目前只有 PoC 的處理時間與一組併發測試（§4.6），以及 3 個 job 一起送出約 26 秒後全部完成的粗略觀察，沒有逐支的端到端分布。補產用批次模式，排隊會更久，要另外記錄。
3. **部署 client 的修改。** LIFF 文章頁不再以 `<video>` 播放 VIDEO 的 PREVIEW，改為顯示 spritesheet（§5.5、§11 #20）。rumors-site 的 `Thumbnail.tsx` 把 VIDEO 改為 `<img>`、AUDIO 改為圖示（§2.8）。cofacts.ai 的詳情頁加上 spritesheet 的呈現。這一步必須在 production 開啟開關前完成，否則 LIFF 與 rumors-site 會把 JPEG 放進 `<video>`。
4. **在 staging 開啟開關。** 以 LINE bot 與網站的 staging 確認聊天室 Flex Message、LIFF 與網站列表的呈現，包含直式影片、變體尚未產生的文章，以及 AUDIO 維持現狀。
5. **跑完整補產**，完成後依 §9.3 驗收。補產期間新建立的 VIDEO 文章照常由觸發方式處理。
6. **在 production 開啟開關。** 此時既有檔案都已有變體，使用者不會看到部分文章有縮圖、部分沒有的過渡狀態。

存在檢查讓補產完成前就開啟開關也是安全的（沒有變體的文章回傳 `null`，維持現狀）。第一版選擇等補產完成，代價是功能晚幾個小時上線（§9.2 的估算約 4 小時）。

關閉方式：

- **停止顯示：** 關閉開關並重新部署（或重新啟動）rumors-api。LINE bot 立即回到現狀；網站的影片沒有縮圖。已發出的 signed URL 在到期前仍可使用。
- **停止產生：** 關閉 `VIDEO_VARIANT_JOBS_ENABLED` 並重新部署（或重新啟動）rumors-api。已送出的 Transcoder job 會跑完，不會再有新的 job。
- 已產生的變體檔案留在 GCS，不必刪除。重新開啟時直接沿用。

## 10. rumors-api 的變更範圍

主要動 `Article.attachmentUrl` 與周邊。由 rumors-api 在建立 VIDEO 文章時直接呼叫 `createJob`（§4.5），所以建立文章的流程多一步探測與一個呼叫，上傳流程不變。另外 rumors-db 的 `articles` 要加 `attachmentMetadata` 並升版（§11 #21）。

| 檔案 | 變更 |
| --- | --- |
| `src/util/mediaManager.js` | 新增常數 `VIDEO_THUMBNAIL`（`jpg240h0000000000.jpeg`）、`VIDEO_PREVIEW`（`sprite0000000000.jpeg`），值為 §5.4 的變體名稱（Transcoder 的輸出檔名）。AUDIO 沒有變體 |
| `src/util/videoVariants.js` | `startVideoVariantJob` 以傳入的探測結果決定 sprite 高度，呼叫 `createJob`（讀不到寬高時用 180）。失敗回報 Rollbar，不影響呼叫端。新增 `@google-cloud/video-transcoder` 依賴。上傳流程（`src/graphql/util.js` 的 `onUploadStop`）不變 |
| `src/graphql/mutations/CreateMediaArticle.js` | 建立新文章時，圖片、影片與音訊都探測一次，以 `client.update` 加 `retry_on_conflict` 寫入 `attachmentMetadata`。VIDEO 文章再以同一次探測呼叫 `startVideoVariantJob`，不等它完成。失敗都不影響建立文章 |
| `src/scripts/replaceMedia.js` | 換檔後重新探測，並換掉 `attachmentMetadata`。VIDEO 文章以同一次探測為新檔建立 job |
| `src/util/mediaMetadata.js`（新增） | 用 mediainfo.js 以 GCS range 讀取檔頭，取寬、高（影片 Rotation 為 90 或 270 時對調）與 `General.Duration`（轉成整數毫秒）。建立文章、replaceMedia 與 §9 的 script 共用。新增 `mediainfo.js` 依賴 |
| `src/graphql/models/AttachmentMetadata.js`（新增） | GraphQL 的 `Article.attachmentMetadata { width, height, duration, error { code } }`。`error.message` 可能含內部細節，不開放 |
| `src/graphql/models/Article.js` | `attachmentUrl` 改以 `${articleType}_${variant}` 查表（如同 #334）。`PREVIEW` 與 `THUMBNAIL` 的 GraphQL 描述改成涵蓋 VIDEO，註明 VIDEO 的 PREVIEW 是 JPEG spritesheet（4 × 3），AUDIO 回傳 `null` |
| 同上 | **只在變體檔案存在時才回傳 URL，否則回傳 `null`。** resolver 目前只從 context 取 `user`，要多取 `loaders`。 目前 resolver 不檢查檔案是否存在。VIDEO 的變體會晚於 original 才出現，簽出不存在的 URL 會得到 404 |
| `src/graphql/dataLoaders/`（新增 factory，並在 `index.ts` 註冊） | 檢查檔案存在的方式：用 DataLoader 批次，key 為 `attachmentHash + variant`，只在單一 request 內去重。rumors-api 的 DataLoader 本來就是每個 request 新建一份（`src/contextFactory.ts`），所以不另做跨 request 的快取，狀態仍以 GCS 為準。GCS 的 metadata 讀取是 Class B 操作，US$0.0004 / 1,000 次。**這項是必要的。** 網站可以用 `<img onerror>` 退回 placeholder，但 LINE bot 的 Flex Message 沒有這種機制，URL 指向不存在的檔案時聊天室會出現破圖（§2.6）。壞檔永遠不會有變體，所以這不只是產生期間的短暫問題 |
| 同上 | 新增開關 `VIDEO_VARIANTS_ENABLED`，預設關閉。關閉時 VIDEO 與 AUDIO 的 `THUMBNAIL`、`PREVIEW` 維持原本的行為（§9.5） |
| `.env.sample` | 新增 `VIDEO_VARIANTS_ENABLED`（顯示變體）、`VIDEO_VARIANT_JOBS_ENABLED`（建立文章時建立 job，預設關閉）與 `TRANSCODER_LOCATION`（job 的 region，預設 `asia-east1`） |
| 測試、schema 文件 | 補單元測試，更新 schema 與文件。既有的 attachmentUrl 相關測試與 snapshot 也要檢查：`src/graphql/__tests__/media-integration.js`、`queries/__tests__/GetReplyAndGetArticle.js`、`queries/__tests__/ListArticles.js`、`mutations/__tests__/CreateMediaArticle.js`。DataLoader 的測試放 `dataLoaders/__tests__` |
| `src/scripts/` | 新增 §9 的 `fillAttachmentMetadata` 與 ensure-variants script。後者每次執行先列出 Transcoder 保留的 job，不寫自己的紀錄 |

另外：

- 手動執行 script 的環境與權限，**待確認**（§11 #14）。
- rumors-api 不需要 ffmpeg，CI 也不需要 #334 當時換過的 ffmpeg 建置版本。單元測試 mock GCS 與 Transcoder 的 client，端對端的產生流程在 PoC 與 staging 驗證。

## 11. 待確認事項與風險

下表列出待確認的問題，以及誰能回答。已有答案的項目保留編號，並寫出結論。標示「阻塞」的項目，沒有答案就不能進入實作。由誰在何時處理，另以 GitHub issue 追蹤，不記在本文。

| # | 項目 | 為什麼重要 | 誰能回答 | 阻塞 |
| --- | --- | --- | --- | --- |
| 1 | **GCP 權限：** 啟用 Transcoder API、建立 job 的 IAM 角色、Transcoder service agent 對 bucket 的讀寫權限 | 方案 A 的前提。**已完成（2026-11-21）：** Transcoder API 已啟用，PoC 用 service account 有 `roles/transcoder.admin` 與 bucket 的 `roles/storage.objectViewer`。service agent 預設就能讀寫同 project 的 bucket。觸發方式不用 Eventarc（#16），所以不需要其他權限 | MrOrz | 否 |
| 2 | bucket `cofacts-media-collection` 是否公開可讀 | **已查證：** 匿名請求一律 403（2026-11-13），且已啟用 uniform bucket-level access，IAM 中沒有 allUsers 與 allAuthenticatedUsers（2026-11-20）。R2 成立（§6.3） | | 否 |
| 3 | 是否核定「在 Cloud Run 上跑 ffmpeg」 | 只在改採方案 C 時需要。R1 只排除 API server 內轉檔，沒有明文允許 Cloud Run | MrOrz | 否 |
| 4 | PoC 結果。**大部分已完成（§4.6）：** 單張 JPEG 縮圖、純音訊輸入、37 支影片與 5 支音訊的成功率、處理時間與黑畫面比例都已驗證。spritesheet 只填高度可行（2026-11-27 補測）。**sprite 是否計費（2026-12-18 已用帳單確認）：** sprite 不另外計費。GCP billing export 顯示，2026-12-06 對 3 支 production 影片各跑 1 個 job，Transcoder 合計 US$0.112，只有「SD Video Transcode」一個 SKU，計費 449 秒（7.48 分鐘）× US$0.015 每分鐘，縮圖、4 × 3 sprite 與 `discard.mp4` 都沒有另外的 SKU 或多算時間。2026-11-21 的 PoC 合計 US$0.355（SD Video Transcode 22.8 分鐘 US$0.343，Audio Only Transcode 2.5 分鐘 US$0.013）。所以成本以「輸出影片分鐘數 × US$0.015」估算即可（§8.3）。 job 狀態保留多久已由 API 文件確認：`ttlAfterCompletionDays` 預設 30 天（§7.2）。**其餘尚未確認：** 損毀檔案行為、超過 40 個並發的配額、旋轉過的影片是否轉正輸出 | 決定方案 A 能否採用（§4.5 驗收線），以及 §9 的時間 | 方案 A 的 PoC；帳單由有帳單權限的人確認 | 否 |
| 5 | bucket 所在的 region | **已查證：** asia-east1。Transcoder job 也建在 asia-east1，沒有跨區傳輸（§4.6） | | 否 |
| 6 | 既有 VIDEO 與 AUDIO 的平均長度與 `original` 總容量（`gcloud storage du`） | **VIDEO 已量測（2026-11-26）：** 平均 117 秒，中位數 89 秒（§2.5）。AUDIO 不產生變體（§5.2），不需要量測。PoC 顯示方案 A 的 job 處理時間與片長沒有明顯關係（§4.6） | 有 GCP 權限的人 | 否 |
| 7 | 實際流量：列表頁曝光、訊息頁 preview 播放次數 | H7。目前只有單位成本 | GA4 或日誌的管理者 | 否 |
| 8 | 設計師已回覆詳情頁的呈現，並確認 spritesheet 為 4 × 3、每格高 180（§5.5，2026-12-02；高度在 2026-12-18 改為依方向分組，§5.6）。LIFF 文章頁整張顯示 spritesheet，已上線（[rumors-line-bot#420](https://github.com/cofacts/rumors-line-bot/pull/420)）。**尚未回答：** 列表卡是否要動態效果、時長標示、載入中 placeholder、聲音圖示在列表卡的樣式 | 這些只影響前端與是否另開變體，不影響 §5.1 的 job 設定 | 設計師（Penpot 檔案維護者） | 否 |
| 9 | LINE bot 與其他非 WEBSITE client 取得 thumbnail 與 preview 是否合適 | **已釐清：** #326 原文即要求 thumbnail 給 LINE bot 列表，LINE bot 也已在查詢這兩個變體（§2.6、§2.7） | | 否 |
| 10 | AV1 vs H.264 | **不再適用：** PREVIEW 改為 JPEG（§5.5）。附帶的 `discard.mp4` 用 H.264，job 成功後刪除（§7.1） | | 否 |
| 11 | `ListArticles` 的 `totalCount` 是否包含已封鎖的文章 | **已釐清：** 不含。文章沒有刪除狀態，BLOCKED 的 VIDEO 與 AUDIO 目前是 0 篇，§2.5 的數字沒有低估 | | 否 |
| 12 | 若改採方案 C：ffmpeg 在 Cloud Run 的處理時間、記憶體、輸出大小；Eventarc 路徑比對與重試行為 | 方案 C 的可行性（§7.5 驗收線）與 §8 的數字 | 方案 C 的 PoC | 否 |
| 13 | 方案 B 的 token 能否限縮成只能存取 thumbnail、是否支援純音訊、靜態縮圖是否計費 | 方案 B 的存取控制與成本 | 實作者（Cloudflare 文件或試用帳號） | 否 |
| 14 | job 設定與 script 放在哪裡、在哪裡跑 | **已決定（MrOrz，2026-12-01）：** script 放 rumors-api 的 `src/scripts/`，與 backfill embedding 放一起，不做排程。仍待確認：由誰在哪個環境手動執行，以及 job 設定檔的位置（§9.1） | MrOrz | 否 |
| 15 | R4 是否要求 AUDIO thumbnail 由檔案產生，或前端圖示即可 | **已決定：** 回傳 `null`、由前端顯示圖示即可，不需要波形圖。§4.5 維持方案 A | | 否 |
| 16 | 觸發方式：rumors-api 直接呼叫 `createJob`，或 Eventarc 加函式 | **已決定：** rumors-api 直接呼叫 `createJob`，漏掉的由 ensure-variants script 補上（§4.5）。MrOrz 原本同意的是上傳完成後呼叫（2026-11-20）。2026-12-21 改為建立 VIDEO 文章時呼叫，因為 R6 的對象是文章（§3），查詢時存下、沒變成文章的影片不需要變體，job 數與成本維持以文章數估算的範圍（§8.1 H2） | | 否 |
| 17 | 封鎖的文章是否仍能經由 API 查到 `attachmentUrl`；VIDEO preview 是否需要比 IMAGE 更嚴的下架處理 | **已釐清：** 查得到，與 IMAGE 現況相同，§6.5 沿用 IMAGE 的做法。BLOCKED 的文章不補產 | | 否 |
| 18 | 補產範圍：只補有對應文章的檔案，或 bucket 裡所有 `original`。GCS 原檔數約為文章數的 2 到 4 倍（§2.5） | **已決定（2026-11-24）：** 只補有對應文章的檔案，約 2.2 萬個，VIDEO 約 US$636（§8.3；決定當時以 30 秒 mp4 估為 US$162）。多出來的原檔是查詢時存下的上傳（§2.5） | | 否 |
| 19 | 建立 job 前如何取得片長與有無音軌 | **已解決：** PoC 發現剪輯終點超過片長，或沒有音軌卻宣告音訊串流時，job 會失敗（§4.6）。改為整支影片的 spritesheet 後（§5.5），job 不剪輯、不宣告音訊串流，sprite 也只填高度（2026-11-27 補測），所以不需要探測。**2026-12-18 起改為依橫直分組設定 sprite 高度，所以要探測長寬比，見 #21。片長與音軌仍不需要探測** | | 否 |
| 20 | 是否讓 LINE bot 取得 ORIGINAL | **已決定：不開放（MrOrz，2026-12-01）。** LIFF 文章頁改為顯示 spritesheet，AUDIO 維持現狀並改看逐字稿。`attachmentUrl` 的 `appId` 條件不變，也就沒有額外的原檔傳輸費（§5.5） | MrOrz | 否 |
| 21 | 建立 job 前是否探測影片方向（橫式或直式） | **已決定（2026-12-18，[rumors-api#442](https://github.com/cofacts/rumors-api/issues/442)）：** 用 mediainfo.js（npm 套件約 4.5 MB，WASM）在 rumors-api 內以 GCS range 讀取檔頭，不必下載整支檔案。建立文章時，圖片、影片與音訊都探測一次，存進 `articles.attachmentMetadata`；VIDEO 文章再以同一次探測的方向決定 sprite 高度（§5.6），所以每篇新文章只探測一次。讀 GCS 這類暫時失敗時重試一次，仍失敗就不寫入，記 error log 並回報 Rollbar。檔案讀不到寬高，或暫時失敗後重試仍失敗時，用橫式高度 180 建 job，確保每支新影片都有預覽。兩者都不擋建立文章。本機實測一次探測需要 3 到 11 次 range 讀取，16 MB、moov 在檔尾的影片讀 2.7 MB，約 1 秒內完成，且與逐字稿、embedding 並行。欄位：`width`、`height`（圖片與影片，整數像素）、`duration`（影片與音訊，整數毫秒，與 Gemini embedding 設計文件的 `mediaDuration` 一致）。MrOrz 提議存下來，避免只探測不存。**失敗的記法：** 檔案本身的問題（`UNRECOGNIZED_FORMAT`、`NO_MEDIA_TRACK`、`MISSING_DIMENSIONS`、`MISSING_DURATION`、`PARSE_FAILED`）存成 `error { code, message }`，讀到一半的值照存，補產跳過。讀 GCS 失敗這類暫時的問題不寫入，補產下次重試。欄位不存在就代表還沒探測。GraphQL 只開放 `error.code`。**驗證：** 24 支 production 影片的寬高與 ffprobe 全部一致，`General.Duration` 有 23 支差距在 0.001 秒內；圖片 60 張寬高全部一致；音訊 10 個長度全部一致。production 掃描 2,400 支影片都沒有旋轉資訊。合成影片顯示 mediainfo.js 回傳的寬高是旋轉前的值，Rotation 的方向與 ffprobe 相反（ffprobe 90 對應 mediainfo 270），所以規則是 Rotation 為 90 或 270 時對調寬高，不看正負號。目前上傳都來自 LINE，LINE 會先轉正；保留這條規則是為了日後的其他來源。**限制：** 圖片的寬高是儲存的原始值，mediainfo.js 不讀 EXIF 方向（合成的 EXIF orientation 6 圖片仍回報原始寬高）。Transcoder 是否依旋轉資訊轉正輸出，**尚未實測**；production 沒有旋轉過的影片，目前不影響。**未採用：** 在容器映像裝 ffmpeg 取得 ffprobe，映像約增加 125 MB，且與 R1（§3）衝突；單一高度，無法同時滿足直式清晰度與橫式檔案大小（§5.6） | | 否 |

**已辨識的風險：**

- **處理時間或配額不足：** 補產時間會拉長（§9.2）。對策是批次模式分批送出，必要時申請提高配額。
- **壞檔：** LINE 與使用者上傳的影片格式不一。對策是 job 失敗標記與告警（§7.3）。
- **補產的花費：** Transcoder 依輸出分鐘計費，總額約 US$636，sprite 不另計費（§8.3），沒有執行個體數量失控的問題。片長分布有長尾，實際金額以抽樣的信賴區間 US$587 到 687 為準。仍先用 `--max-jobs 50` 驗證設定（§9.2）。
- **黑畫面縮圖：** 固定時間點取幀可能取到片頭黑畫面。PoC 抽查沒有黑畫面（§4.6）。補產時仍抽樣統計比例，必要時調整取幀時間點。
- **client 把 JPEG 放進 `<video>`：** production 開啟開關時，若 LIFF 或 rumors-site 的 `Thumbnail.tsx` 尚未修改，`<video>` 會收到 JPEG 而無法播放。對策是 §9.5 第 3 步先部署 client。
- **LINE bot 出現破圖：** resolver 若回傳不存在的檔案，Flex Message 無法退回預設圖。對策是 §10 的存在檢查。
- **公開預覽的內容風險：** 未登入者與搜尋引擎都能取得 thumbnail 與 preview。整支影片的 spritesheet 涵蓋全片畫面，可能包含不當內容（§2.7 nonumpa 的顧慮）。IMAGE 的 thumbnail 與 preview 已有同樣情況，本文沿用現行做法，是否需要額外對策待決定。文章封鎖後的處理見 §6.5。

## 12. 參考資料

**內部：**

- [Cofacts multimedia support research](../research/multimedia-support.md)（Video summarization for thumbnails、Cloudflare Stream、Google transcoding API 各節）
- [Cofacts media manager implementation](media-manager.md)
- [OCR and AI transcripts](ocr-and-ai-transcripts.md)
- [rumors-api#326](https://github.com/cofacts/rumors-api/issues/326)
- [rumors-api#334](https://github.com/cofacts/rumors-api/pull/334)（分支 `video-thumbnail`，head `fb5362c`）
- [cofacts/ai#183](https://github.com/cofacts/ai/issues/183)（Phase 3 / Track 1 列表、篩選與搜尋）
- [Cofacts.ai (nDX) project](https://github.com/orgs/cofacts/projects/12)
- [rumors-line-bot](https://github.com/cofacts/rumors-line-bot)：`src/webhook/handlers/utils.ts`、`src/liff/pages/Article.svelte`、`src/liff/components/ArticleCard.svelte`、`src/liff/components/ViewedArticle.svelte`
- [rumors-site](https://github.com/cofacts/rumors-site)：`components/Thumbnail.tsx`、`pages/article/[id].js`、`components/NewReplySection/Mobile.js`
- [Phase 3 網站遷移與前端架構](cofacts.ai/Phase%203%20網站遷移與前端架構.md)（§2.6 切換策略、§8.2 順序）
- 會議記錄：[20220629](../meetings/2022/20220629.md)（GCS 圖片對外）、[20240304](../meetings/2024/20240304.md)（Thumbnails for video and audio）

**官方文件與定價（2026-11-10 查詢）：**

- [Transcoder API pricing](https://cloud.google.com/transcoder/pricing)
- [Transcoder API quotas](https://docs.cloud.google.com/transcoder/quotas)
- [Transcoder API：產生 sprite sheet](https://docs.cloud.google.com/transcoder/docs/how-to/generate-spritesheet)
- [Cloud Run pricing](https://cloud.google.com/run/pricing)
- [Cloud Storage pricing](https://cloud.google.com/storage/pricing)
- [Network pricing](https://cloud.google.com/vpc/network-pricing)
- [Cloudflare Stream pricing](https://developers.cloudflare.com/stream/pricing/)
- [Cloudflare Stream：thumbnails](https://developers.cloudflare.com/stream/viewing-videos/displaying-thumbnails/)
- [Cloudflare Stream：signed URLs](https://developers.cloudflare.com/stream/viewing-videos/securing-your-stream/)
- [LINE Messaging API OpenAPI 定義](https://github.com/line/line-openapi/blob/main/messaging-api.yml)（`FlexImage`，2026-11-13 查詢）
