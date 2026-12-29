# a-board-tracker｜產品回饋追蹤器

Hahow 進階班「AI PM 的 AI 課｜業界實務的進階班」第 4–7 章帶學員做的作品。課程用一家虛構的「A 公司」當例子，示範資料都是課程自己寫的（見 [a-board-demo](https://github.com/ainewseveryday123/a-board-demo)）。

報告網頁：https://ainewseveryday123.github.io/a-board-tracker/

## 它做什麼
1. 抓資料：GitHub repo 的 Issues、Discussions，加上論壇的公開貼文，只抓新的。
2. 合併、去重：同一人貼兩次刪一條；不同人講同一個問題合成一筆、記人數。
3. 分類、排優先：分成七類（bug、功能需求、抱怨、跟別家比較、稱讚、使用問題、跟產品無關），每筆附理由。
4. 建議做法：排在前面的問題，各給 2–3 種做法，寫出好處和代價。
5. 產生報告網頁，放上 GitHub Pages；有緊急的 bug 寄信通知。

## 規格和決策（照 PM 流程寫的）
| 檔案 | 內容 |
|---|---|
| [docs/problem-card.md](docs/problem-card.md) | 問題卡 |
| [docs/PRD.md](docs/PRD.md) | PRD：要做的、不做的、怎樣算成功、限制 |
| [docs/stories.md](docs/stories.md) | 使用者故事 |
| [docs/tasks.md](docs/tasks.md) | 拆好的任務，每項都有「要做什麼／不要動什麼／怎樣算做完」 |
| [docs/decisions.md](docs/decisions.md) | 決策紀錄 |
| [checklist.md](checklist.md) | 上線前檢查清單 |
| [CLAUDE.md](CLAUDE.md) | 給 Claude Code 的專案說明 |

## 目前狀態
- 報告頁是 2026/12/02 錄課時產生的版本。排程（每小時更新）只在錄課期間開著，現在沒有持續更新。
- 程式由 Claude Code 照上面的規格一塊一塊寫出來，每一步的版本紀錄都在 commit 歷史裡。

作者：Andy｜AI 軟體 PM。內容是課程示範，A 公司與資料皆為虛構。
