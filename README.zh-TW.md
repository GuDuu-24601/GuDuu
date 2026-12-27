<div align="center">

# GuDuu：你的個人 AI，運行在你掌控的伺服器上

**[🌐 官方網站](https://www.guduu.co) · [📖 安裝教學](docs/selfhost/guide.zh-TW.md) · [快速開始](#快速開始) · [未來功能](#未來功能) · [路線圖](#路線圖) · [聯絡我們](CONTACT.md#繁體中文)**

[English](README.md) · 繁體中文 · [日本語](README.ja.md) · [한국어](README.ko.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png">
  <img alt="GuDuu，運行在你自己伺服器上的個人 AI" src="docs/assets/banner-light.png" width="760">
</picture>

![狀態: 公開測試版](https://img.shields.io/badge/%E7%8B%80%E6%85%8B-%E5%85%AC%E9%96%8B%E6%B8%AC%E8%A9%A6%E7%89%88-7EDC9A?labelColor=2B2F36)
[![TestFlight: 1.96.67 (147)](https://img.shields.io/badge/TestFlight-1.96.67%20%28147%29-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](https://testflight.apple.com/join/1FxhUgFM)
[![macOS: 已開源](https://img.shields.io/badge/macOS-%E5%B7%B2%E9%96%8B%E6%BA%90-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#路線圖)
[![iOS: 已開源](https://img.shields.io/badge/iOS-%E5%B7%B2%E9%96%8B%E6%BA%90-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#路線圖)
[![Windows: 2027 年 1 月](https://img.shields.io/badge/Windows-2027%20%E5%B9%B4%201%20%E6%9C%88-C9CED6?labelColor=2B2F36&logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0iI2ZmZiI%2BPHBhdGggZD0iTTIgMmg5LjV2OS41SDJ6TTEyLjUwMCAySDIydjkuNTAwaC05LjUwMHpNMiAxMi41MDBoOS41MDBWMjJIMnpNMTIuNTAwIDEyLjUwMEgyMlYyMmgtOS41MDB6Ii8%2BPC9zdmc%2B&logoColor=white)](#路線圖)
[![Android: 2027 年 1 月](https://img.shields.io/badge/Android-2027%20%E5%B9%B4%201%20%E6%9C%88-C9CED6?labelColor=2B2F36&logo=android&logoColor=white)](#路線圖)

[![授權: AGPL-3.0](https://img.shields.io/badge/%E6%8E%88%E6%AC%8A-AGPL--3.0-8EC5FF?labelColor=2B2F36&logo=gnu&logoColor=white)](LICENSE)
![開發語言: Python, Swift](https://img.shields.io/badge/%E9%96%8B%E7%99%BC%E8%AA%9E%E8%A8%80-Python%20%C2%B7%20Swift-8EC5FF?labelColor=2B2F36&logo=python&logoColor=white)
[![聊天協定: Matrix](https://img.shields.io/badge/%E8%81%8A%E5%A4%A9%E5%8D%94%E5%AE%9A-Matrix-8EC5FF?labelColor=2B2F36&logo=matrix&logoColor=white)](https://matrix.org)

<a href="https://wa.me/16463257453"><img src="docs/assets/social/whatsapp.zh-TW.svg" alt="社群媒體: WhatsApp"></a><a href="https://x.com/GuDuuOS"><img src="docs/assets/social/x-guduuos.svg" alt="X: @GuDuuOS"></a><a href="https://x.com/AnzzoGD"><img src="docs/assets/social/x-anzzogd.svg" alt="X: @AnzzoGD"></a>

<table>
<tr><td><a href="#主要功能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/main-ai.zh-TW.dark.svg"><img alt="主 AI: 把目標拆成步驟並跟進 (現在可用)" src="docs/assets/features/main-ai.zh-TW.light.svg"></picture></a></td><td><a href="#主要功能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/memory.zh-TW.dark.svg"><img alt="記憶: 隨時可以編輯或刪除 (現在可用)" src="docs/assets/features/memory.zh-TW.light.svg"></picture></a></td></tr>
<tr><td><a href="#主要功能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/own-server.zh-TW.dark.svg"><img alt="自建伺服器: App 連接自己的伺服器 (現在可用)" src="docs/assets/features/own-server.zh-TW.light.svg"></picture></a></td><td><a href="#未來功能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/sovereign-ai.zh-TW.dark.svg"><img alt="主權 AI: 隱私留在自己的電腦 (即將推出)" src="docs/assets/features/sovereign-ai.zh-TW.light.svg"></picture></a></td></tr>
</table>

</div>

GuDuu 是一個會跟進你目標的個人 AI。它與你對話，把目標拆成步驟，
並持續跟進直到達成結果。它會記住重要的內容，你隨時可以編輯或刪除。聊天基於開放的 [Matrix](https://matrix.org) 協定，人和 AI 在同一個對話裡協作。

本儲存庫是開放原始碼的**個人版**，包含可以自己執行的伺服器端，
以及 Mac、iPhone 與 iPad App。Windows 與 Android 版預計於 2027 年 1 月中旬開放原始碼。

> **公開測試版。** 照著[逐步教學](docs/selfhost/guide.zh-TW.md)，現在就能在自己的伺服器上試用 GuDuu。
> 安裝需要一些命令列經驗，功能仍可能調整，請記得備份。

## 試用 App

App 尚未在 App Store 上架。你可以在 iOS 17 以上的 iPhone 或 iPad 上參加測試。

**[透過 TestFlight 參加測試](https://testflight.apple.com/join/1FxhUgFM)** · 目前測試版本：**1.96.67 (147)**

1. 先從 App Store 安裝 Apple 的免費 TestFlight App，再開啟上方連結。
2. 安裝前，請在 TestFlight 確認 GuDuu 顯示的版本是 **1.96.67 (147)**，不要在「先前的版本」中選擇舊版。
3. 如果已經裝了舊版，請在 TestFlight 點「更新」。

名額有限，每個版本 90 天後到期。這是 GuDuu 官方 App，預設使用官方服務，你也可以在登入頁改選自己的伺服器；
其中有部分內容不在本儲存庫中。Mac 使用者請[從原始碼建置](apple/README.md)。

## 主要功能

- **主 AI**：了解你的目標、檔案和歷史，代你操作前會先徵求同意。
- **目標**：拆分步驟，按真實結果勾選，定期檢查未完成的目標。
- **可控的記憶**：查看、確認、修改和忘記 AI 知道的內容。
- **訊息**：基於 Matrix 的私聊與頻道，人和 AI 都能參與。
- **檔案與研究**：產生文件，搜尋公開網頁並附引用。
- **連接應用程式**：包含 Google Workspace、Notion、Slack、GitHub、Dropbox 和 MCP 的程式碼；自建伺服器暫不支援以瀏覽器登入 Google、Notion、Slack、Dropbox、X，以及使用 OAuth 的 MCP 伺服器。

<p align="center">
  <img alt="主 AI 把跑步目標拆成分步計劃" src="docs/assets/app-goal-plan.png" width="270">
  &nbsp;&nbsp;
  <img alt="主 AI 草擬電子郵件，等你確認後才發送" src="docs/assets/app-email-draft.png" width="270">
</p>

*測試中的 iPhone App，對話內容為虛構。*

## 未來功能

### 主權 AI：以隱私為核心

這是我們最重要的方向。主權 AI 計劃讓你的私人生活留在自己擁有的裝置上：

- **模型在自己的電腦上執行**：日常請求在本機處理，先從 Mac 開始。
- **記憶留在身邊**：個人記憶與知識庫加密保存在你自己的裝置上。
- **先隱藏隱私，再使用雲端**：需要更強的雲端模型時，姓名、號碼等敏感內容會先被替換，才離開你的電腦。
- **由你決定分享什麼**：送出前可以看到內容、對象和原因，再決定同意或拒絕。

首個版本預計 2027 年 1 月推出。目前仍在開發中，不包含在這次發布中。

### 各平台 App 開放原始碼

- **Mac、iPhone 與 iPad**：已開放原始碼，請見 [`apple/`](apple/README.md)。
- **Windows 與 Android**：預計 2027 年 1 月中旬。

### 其他計劃

- 在自建伺服器上登入 Google、Notion、Slack 等服務
- Mac 與 Linux 一鍵安裝（預計 2027 年 1 月）

以上是計劃，日期可能調整。先後順序見[路線圖](#路線圖)。

## 目前狀態

| 部分 | 狀態 |
| --- | --- |
| 本機伺服器上的登入與 Matrix 訊息 | 可用，供開發使用 |
| 自託管模式的個人 AI 介面（自備模型金鑰） | 可用；管理員在 App 的「伺服器設定」中設定，也可用設定頁面 |
| 從原始碼建置的 Mac、iPhone 與 iPad App | 原始碼已開放 |
| App 連接自建伺服器 | 可用，在登入頁選擇 |
| [自建伺服器安裝程式](server/distro/private-node/README.md) | 公開測試版；需要 Docker、Python 3.11 以上，以及用來寄送登入驗證碼的電子郵件帳號 |
| 一鍵安裝 | 尚未支援，預計 2027 年 1 月推出 |

## 快速開始

需要 Docker（含 Compose）、Python 3.12 和 Git。所有連接埠只綁定 `127.0.0.1`。

```bash
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock.txt
.venv/bin/python distro/dev/bootstrap.py
docker compose -f distro/dev/docker-compose.yml up -d --build
.venv/bin/python distro/dev/e2e_login.py
```

最後一條指令會登入測試使用者、建立房間並發送訊息，用來確認服務正常。以上只啟動登入與訊息；
AI 服務請看[個人 API 說明](server/distro/personal-api/README.md)。
這套開發設定會把登入驗證碼寫入本機檔案，請勿暴露到公開網路。

## 路線圖

1. 伺服器端原始碼與本機開發環境（本次發布）
2. Mac、iPhone 與 iPad App 原始碼（本次發布）
3. Windows 與 Android 版原始碼（預計 2027 年 1 月中旬）
4. 主權 AI：在自己電腦上執行的隱私 AI（首個版本預計 2027 年 1 月）
5. Mac 與 Linux 一鍵安裝（預計 2027 年 1 月）

## 企業版

本儲存庫是個人版。公司或組織需要企業版，歡迎[聯絡我們](CONTACT.md#繁體中文)。

## 參與和授權

請閱讀[貢獻指南](CONTRIBUTING.md)、[行為準則](CODE_OF_CONDUCT.md)和[安全政策](SECURITY.md)。

版權所有 © 2026 GUDUUOS INC。GuDuu 自有程式碼採用 [AGPL-3.0-only](LICENSE)，第三方元件保留各自授權，見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
官方託管服務（含模型用量）是另行付費的訂閱。GuDuu 名稱與標誌不在授權範圍內，見 [TRADEMARKS.md](TRADEMARKS.md)。
