# 架設你自己的 GuDuu 伺服器

本教學帶你從一台空的伺服器開始，到在 GuDuu App 裡和你自己伺服器上的主 AI 對話。全程約
30 分鐘，包含第一次建置的時間。

[English](guide.en.md) · [日本語](guide.ja.md) · [한국어](guide.ko.md) ·
完整參考：[server/distro/private-node/README.md](../../server/distro/private-node/README.md)

> GuDuu 目前是**公開測試版（Public Beta）**，1.0 之前仍會有變動。在既有伺服器上安裝更新的
> 方法尚未提供。

## 你需要準備

| | |
|---|---|
| **一台伺服器** | 2 核心 CPU、8 GiB 記憶體（Docker 至少 4 GiB）、15 GiB 可用硬碟空間。本教學使用 Ubuntu 24.04 的雲端伺服器；家用電腦也可以，請見完整參考。 |
| **一個網域** | 例如 `chat.example.com`，你要能修改它的 DNS 紀錄。它會成為伺服器永久的名稱。 |
| **一個電子郵件帳號** | 它的 SMTP 設定，用來寄送登入驗證碼。沒有它，任何人都無法登入。 |
| **一組模型 API** | 相容 OpenAI 的 API 位址、模型名稱和 key（OpenAI、Google Gemini，或你自己電腦上的 Ollama）。 |
| **GuDuu App** | Mac、iPhone 或 iPad 版皆可。 |

你伺服器上的帳號和 GuDuu 官方服務是分開的，也不使用 GuDuu 點數：主 AI 使用你選擇的模型
API，由該服務商向你收費。

## 1. 讓網域指向伺服器

1. 在你的 DNS 服務商新增一筆 **A 紀錄**，指向伺服器的公開 IPv4 位址（IPv6 則新增 **AAAA 紀錄**）。
2. 在伺服器的防火牆開放 **TCP 80 和 443 埠**。80 埠只用來取得 HTTPS 憑證。

網域也會成為每個帳號名稱的一部分，例如 `@anna:chat.example.com`，**之後無法更改**。

## 2. 安裝 Docker、Git 和 Python

用 SSH 登入伺服器，執行：

```sh
sudo apt update
sudo apt install -y git python3-venv
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
```

登出後重新登入，讓 `docker` 不必加 `sudo` 也能使用，然後確認：

```sh
docker compose version
python3 --version
```

需要含 compose 外掛的 Docker，以及 Python 3.11 以上。其他系統請參考
[Docker 安裝說明](https://docs.docker.com/engine/install/)。

## 3. 下載 GuDuu

```sh
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3 -m venv ~/guduu-installer
. ~/guduu-installer/bin/activate
pip install --require-hashes -r distro/private-node/requirements.lock.txt
```

以下步驟都在 `GuDuu/server` 資料夾內、且已啟用這個環境時執行（重新登入後先執行
`. ~/guduu-installer/bin/activate`）。

## 4. 填寫寄信設定

建立一個只有你能讀取的檔案，例如 `~/smtp.json`：

```sh
nano ~/smtp.json
chmod 600 ~/smtp.json
```

```json
{"host": "smtp.example.com", "port": 465, "security": "ssl",
 "username": "noreply@example.com", "password": "你的 SMTP 密碼",
 "sender": "noreply@example.com", "sender_name": "GuDuu"}
```

- `host` 和 `port` 請照你的郵件服務商提供的 SMTP 設定填寫。`security` 填 `ssl`（通常是 465 埠）
  或 `starttls`（通常是 587 埠）。
- 許多服務商在這裡要填「應用程式密碼」或 SMTP 專用密碼，而不是帳號密碼。Gmail 必須先開啟兩步驟
  驗證才能建立應用程式密碼，部分 Google Workspace 帳號無法建立；這時請改用其他郵件服務。
- `sender` 必須是這個帳號可以用來寄信的地址。

## 5. 安裝並啟動

把網域換成你自己的：

```sh
python3 distro/private-node/setup.py --directory ~/guduu-node \
  --domain chat.example.com --smtp-config ~/smtp.json --start
```

第一次執行會建置各項服務，約需 5 到 15 分鐘。結束時會顯示：

```text
In the GuDuu App sign-in screen tap the server button, choose "Your own server" and enter: chat.example.com

Set up this server in the GuDuu App: sign in, then enter this setup code (single use, valid for 30 minutes):
    K7QDM-9P2FX
The account that enters it becomes this server's administrator.
```

請記下這組設定碼，第 8 步要在 App 裡輸入。安裝資料夾（`~/guduu-node`）存有伺服器的金鑰，
請和資料庫一起備份。

## 6. 檢查伺服器

```sh
python3 distro/private-node/doctor.py --directory ~/guduu-node --online --runtime
```

每一項都應該顯示 `pass`。沒通過的項目會寫出該怎麼處理（`remedy`）。

## 7. 在 App 登入

1. 打開 GuDuu App，點登入畫面左上角的伺服器按鈕（**GuDuu 官方**）。
2. 點 **自己的伺服器**，下方會出現 **伺服器地址** 欄位。填入你的網域，點 **連接**。

   ![選擇伺服器](images/zh-TW/01-choose-server.png)

   如果網域剛設定好還連不上，等一分鐘再點一次 **連接**。
3. App 會顯示你的伺服器並確認它的憑證。點 **使用這台伺服器**。

   ![找到伺服器](images/zh-TW/02-server-found.png)

4. 在 **電子郵件 / GuDuu 號碼** 輸入你的電子郵件並繼續。第 4 步設定的郵件帳號會寄來 6 位數驗證碼
   （也請查看垃圾郵件）。輸入後點 **驗證並繼續**。新帳號可以在這裡取顯示名稱，或點 **略過**。
   接著點 **同意並登入**。

   ![登入驗證碼](images/zh-TW/03-email-code.png)

## 8. 成為管理員

第一次登入後，App 會直接打開 **伺服器設定**，請你輸入第 5 步的 **設定碼**。在 Mac 上，它是同一個視窗裡
**設定** 的其中一頁；在 iPhone 和 iPad 上會直接彈出。輸入後點 **確認**，你的帳號就成為這台伺服器的
管理員；其他帳號看不到這些設定。也可以點 **稍後**，之後再從 **設定** 回到這裡。

![設定碼](images/zh-TW/04-setup-code.png)

如果設定碼過期（30 分鐘）或遺失，在伺服器上產生一組新的：

```sh
docker compose -f ~/guduu-node/compose.json exec -T personal-api python -c 'import app; app.setup_code()'
```

## 9. 選擇模型

在 **模型服務商** 選一種：

- **OpenAI**：填入 **模型**（例如 `gpt-4o-mini`）和你的 **API 金鑰**。
- **其他**：任何相容 OpenAI 的 API。填入 **API 位址**、**模型** 和 **API 金鑰**。Google Gemini 的位址是
  `https://generativelanguage.googleapis.com/v1beta/openai`，小型模型可用 `gemini-3.1-flash-lite`。
- **Ollama**：你自己電腦上的模型。需要 GPU 或效能夠快的電腦，詳見完整參考。

點 **儲存**。key 只存在你的伺服器上，儲存後不會再顯示；之後要保留原本的 key，欄位留空即可。

![模型服務商](images/zh-TW/05-model-provider.png)

**和其他伺服器聊天** 預設為 **未開啟**，只有你伺服器上的帳號能互相聊天。之後可以在這裡更改。

## 10. 和主 AI 對話

點 **完成**。看完簡短的導覽後，傳一則訊息給主 AI。第一次使用時，App 會說明主 AI 如何使用你的資料：
訊息會交給你選的模型，並依該服務商的規則處理。點 **同意並繼續**，主 AI 就會用這個模型回答。

![主 AI 回覆](images/zh-TW/06-main-ai.png)

## 之後

- 管理員的 App **設定** 裡會一直有 **伺服器設定**。在 Mac 上，點左下角名字旁的齒輪，再點
  **伺服器設定**。這裡顯示是否一切正常，也可以更改模型或和其他伺服器聊天的設定。

  ![伺服器設定](images/zh-TW/07-server-settings.png)

- **新成員**打開 App、選擇你的伺服器，用電子郵件登入即可。每個帳號都會拿到一個 GuDuu 號碼。
- **寄信設定**存放在 `~/guduu-node/secrets/smtp.json`。修改後執行
  `docker compose -f ~/guduu-node/compose.json restart identity`。
- **備份**：安裝資料夾（包含 `secrets/` 和簽章金鑰）以及資料庫。沒有簽章金鑰，其他伺服器將無法再
  認得你的伺服器。
- **重新安裝**：請沿用同一個安裝資料夾。新的資料夾會產生新的金鑰，GuDuu 不會再以同一個網域
  發號碼給它。

## 疑難排解

| 你看到的狀況 | 處理方式 |
|---|---|
| App 說無法連上這個地址 | 修改 DNS 後等一分鐘再試。確認 80 和 443 埠已開放，並執行第 6 步。 |
| 收不到登入驗證碼 | 查看垃圾郵件。檢查 `smtp.json`（host、port、security、應用程式密碼），然後重新啟動 `identity`。 |
| 伺服器重新安裝後，登入時顯示「無法驗證認證回應，請重新開始」 | 再試一次。App 會重新向這台伺服器登記。 |
| 自己編譯的 App 顯示「Secure storage is unavailable」 | 用你的開發團隊替 App 簽章；未簽章的版本無法使用鑰匙圈。 |
| 設定碼被拒絕 | 設定碼只能用一次、30 分鐘內有效；請產生新的一組（第 8 步）。 |
| 第 6 步的 `numbers` 顯示 `KEY_CHANGED` | 這個網域之前用別的金鑰安裝過。請改用原本的安裝資料夾，或換一個新網域。 |
| 主 AI 沒有回答 | 在 **伺服器設定** 檢查 API 位址、模型和 key；服務商必須接受這組 key。 |
