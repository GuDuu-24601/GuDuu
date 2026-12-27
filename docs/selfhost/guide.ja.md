# 自分の GuDuu サーバーを立てる

このガイドでは、空のサーバーから始めて、GuDuu App で自分のサーバーのメイン AI と話せるように
なるまでを説明します。所要時間は最初のビルドを含めて約 30 分です。

[English](guide.en.md) · [繁體中文](guide.zh-TW.md) · [한국어](guide.ko.md) ·
リファレンス：[server/distro/private-node/README.md](../../server/distro/private-node/README.md)

> GuDuu は**パブリックベータ（Public Beta）**です。1.0 までに変更があります。既存の
> サーバーにアップデートを入れる手順はまだありません。

## 必要なもの

| | |
|---|---|
| **サーバー** | CPU 2 コア、メモリ 8 GiB（Docker に最低 4 GiB）、空きディスク 15 GiB。このガイドでは Ubuntu 24.04 のクラウドサーバーを使います。自宅のコンピューターでも動きます（リファレンス参照）。 |
| **ドメイン** | `chat.example.com` のように DNS レコードを変更できる名前。サーバーの変更できない名前になります。 |
| **メールアカウント** | サインインコードを送るための SMTP 設定。これがないと誰もサインインできません。 |
| **モデル API** | OpenAI 互換 API のアドレス、モデル名、キー（OpenAI、Google Gemini、または自分のマシンの Ollama）。 |
| **GuDuu App** | Mac、iPhone、iPad のいずれか。 |

自分のサーバーのアカウントは GuDuu 公式サービスとは別で、GuDuu のクレジットも使いません。
メイン AI は選んだモデル API を使い、料金はそのプロバイダーから請求されます。

## 1. ドメインをサーバーに向ける

1. DNS サービスで、ドメインの **A レコード**にサーバーの公開 IPv4 アドレスを設定します（IPv6 なら
   **AAAA レコード**）。
2. サーバーのファイアウォールで **TCP 80 番と 443 番ポート**を開けます。80 番は HTTPS 証明書の
   取得にだけ使います。

ドメインはすべてのアカウント名の一部にもなり（例：`@anna:chat.example.com`）、**あとから変更
できません**。

## 2. Docker、Git、Python を入れる

SSH でサーバーにサインインし、次を実行します。

```sh
sudo apt update
sudo apt install -y git python3-venv
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
```

`sudo` なしで `docker` を使えるように一度サインアウトしてサインインし直し、確認します。

```sh
docker compose version
python3 --version
```

compose プラグイン付きの Docker と Python 3.11 以上が必要です。ほかの OS では
[Docker のインストールガイド](https://docs.docker.com/engine/install/)に従ってください。

## 3. GuDuu を取得する

```sh
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3 -m venv ~/guduu-installer
. ~/guduu-installer/bin/activate
pip install --require-hashes -r distro/private-node/requirements.lock.txt
```

以降の手順は `GuDuu/server` フォルダーで、この環境を有効にした状態で実行します（サインインし直したら
`. ~/guduu-installer/bin/activate`）。

## 4. メール設定を書く

自分だけが読めるファイルを作ります。例：`~/smtp.json`

```sh
nano ~/smtp.json
chmod 600 ~/smtp.json
```

```json
{"host": "smtp.example.com", "port": 465, "security": "ssl",
 "username": "noreply@example.com", "password": "SMTP パスワード",
 "sender": "noreply@example.com", "sender_name": "GuDuu"}
```

- `host` と `port` はメールサービスの SMTP 設定から写します。`security` は `ssl`（通常 465 番）
  か `starttls`（通常 587 番）です。
- 多くのサービスでは、アカウントのパスワードではなくアプリパスワードや SMTP 専用パスワードが必要
  です。Gmail は 2 段階認証を有効にしないとアプリパスワードを作れず、一部の Google Workspace
  アカウントでは作れません。その場合は別のメールサービスを使ってください。
- `sender` はそのアカウントで送信できるアドレスにします。

## 5. インストールして起動する

ドメインを自分のものに置き換えます。

```sh
python3 distro/private-node/setup.py --directory ~/guduu-node \
  --domain chat.example.com --smtp-config ~/smtp.json --start
```

最初の実行ではサービスをビルドするため、5〜15 分かかります。最後に次のように表示されます。

```text
In the GuDuu App sign-in screen tap the server button, choose "Your own server" and enter: chat.example.com

Set up this server in the GuDuu App: sign in, then enter this setup code (single use, valid for 30 minutes):
    K7QDM-9P2FX
The account that enters it becomes this server's administrator.
```

設定コードを控えておいてください。手順 8 で App に入力します。インストールフォルダー
（`~/guduu-node`）にはサーバーの鍵があるので、データベースと一緒にバックアップしてください。

## 6. サーバーを確認する

```sh
python3 distro/private-node/doctor.py --directory ~/guduu-node --online --runtime
```

すべての項目が `pass` になるはずです。失敗した項目には対処方法（`remedy`）が表示されます。

## 7. App からサインインする

1. GuDuu App を開き、サインイン画面の左上にあるサーバーボタン（**GuDuu 公式**）をタップします。
2. **自分のサーバー** をタップすると、その下に **サーバーアドレス** 欄が表示されます。ドメインを入力して
   **接続** をタップします。

   ![サーバーを選択](images/ja/01-choose-server.png)

   設定したばかりのドメインにつながらない場合は、1 分待ってからもう一度 **接続** をタップします。
3. App にサーバーが表示され、証明書が確認されます。**このサーバーを使用** をタップします。

   ![サーバーが見つかった](images/ja/02-server-found.png)

4. **メール / GuDuu 番号** にメールアドレスを入力して進みます。手順 4 のメールアカウントから 6 桁の
   コードが届きます（迷惑メールも確認してください）。入力して **認証して続ける** をタップします。新しい
   アカウントはここで表示名を決めるか、**スキップ** をタップします。続けて **同意してログイン** をタップします。

   ![サインインコード](images/ja/03-email-code.png)

## 8. 管理者になる

最初のサインインの直後、App が **サーバー設定** を開き、手順 5 の **設定コード** を求めます。Mac では同じ
ウインドウの **設定** の 1 ページとして、iPhone と iPad ではチャットの上に開きます。入力して **確認** を
タップすると、あなたのアカウントがこのサーバーの管理者になります。ほかのアカウントにはこの設定は
表示されません。**あとで** をタップした場合は、**設定** からここに戻れます。

![設定コード](images/ja/04-setup-code.png)

コードの期限（30 分）が切れたり、なくしたりした場合は、サーバーで新しいコードを表示します。

```sh
docker compose -f ~/guduu-node/compose.json exec -T personal-api python -c 'import app; app.setup_code()'
```

## 9. モデルを選ぶ

**モデルプロバイダー** で次のいずれかを選びます。

- **OpenAI**：**モデル**（例：`gpt-4o-mini`）と **API キー** を入力します。
- **その他**：任意の OpenAI 互換 API。**API アドレス**、**モデル**、**API キー** を入力します。
  Google Gemini のアドレスは `https://generativelanguage.googleapis.com/v1beta/openai`、
  小さいモデルは `gemini-3.1-flash-lite` です。
- **Ollama**：自分のマシンのモデル。GPU か高速なマシンが必要です。詳しくはリファレンスを参照してください。

**保存** をタップします。キーはサーバーに保存され、二度と表示されません。あとで同じキーを使い続ける
ときは欄を空のままにします。

![モデルプロバイダー](images/ja/05-model-provider.png)

**他のサーバーとチャット** は初期設定で **停止中** なので、自分のサーバーのアカウント同士だけがチャット
できます。あとからここで変更できます。

## 10. メイン AI と話す

**完了** をタップします。短いツアーのあと、メイン AI にメッセージを送ります。初回は、メイン AI がデータをどう扱うかが
表示されます。メッセージは選んだモデルに送られ、その提供元のルールで扱われます。**同意して続ける** を
タップすると、メイン AI がそのモデルで答えます。

![メイン AI の返信](images/ja/06-main-ai.png)

## その後

- 管理者の App の **設定** には **サーバー設定** が残ります。Mac では左下の名前の横にある歯車を
  クリックし、**サーバー設定** を選びます。すべて正常かどうかが表示され、モデルや他のサーバーとの
  チャットを変更できます。

  ![サーバー設定](images/ja/07-server-settings.png)

- **新しいメンバー** は App を開いてあなたのサーバーを選び、メールでサインインします。各アカウントに
  GuDuu 番号が付きます。
- **メール設定** は `~/guduu-node/secrets/smtp.json` にあります。編集したら
  `docker compose -f ~/guduu-node/compose.json restart identity` を実行します。
- **バックアップ**：インストールフォルダー（`secrets/` と署名鍵を含む）とデータベース。署名鍵が
  ないと、ほかのサーバーがあなたのサーバーを認識できなくなります。
- **再インストール**：同じインストールフォルダーを使ってください。新しいフォルダーには新しい鍵が
  作られ、同じドメインでは GuDuu から番号が配られません。

## うまくいかないとき

| 状況 | 対処 |
|---|---|
| App がアドレスにつながらないと表示する | DNS を変更したら 1 分待って再試行します。80 番と 443 番ポートを確認し、手順 6 を実行します。 |
| サインインコードが届かない | 迷惑メールを確認します。`smtp.json`（host、port、security、アプリパスワード）を確認し、`identity` を再起動します。 |
| サーバーを再インストールした直後、サインインで「認証応答を検証できません」と表示される | もう一度試します。App が再インストールしたサーバーに登録し直します。 |
| 自分でビルドした App に「Secure storage is unavailable」と出る | 開発チームで署名してください。署名なしのビルドはキーチェーンを使えません。 |
| 設定コードが拒否される | 1 回限りで有効期限は 30 分です。新しいコードを表示します（手順 8）。 |
| 手順 6 で `numbers` が `KEY_CHANGED` になる | このドメインは以前に別の鍵でインストールされています。以前のインストールフォルダーを使うか、新しいドメインを使います。 |
| メイン AI が答えない | **サーバー設定** でアドレス、モデル、キーを確認します。プロバイダーがそのキーを受け付ける必要があります。 |
