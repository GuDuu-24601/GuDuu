<div align="center">

# GuDuu：自分で管理するサーバーで動く、あなたのパーソナル AI

**[🌐 公式サイト](https://www.guduu.co) · [📖 インストールガイド](docs/selfhost/guide.ja.md) · [クイックスタート](#クイックスタート) · [今後の機能](#今後の機能) · [ロードマップ](#ロードマップ) · [お問い合わせ](CONTACT.md#日本語)**

[English](README.md) · [繁體中文](README.zh-TW.md) · 日本語 · [한국어](README.ko.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png">
  <img alt="GuDuu、自分のサーバーで動くパーソナル AI" src="docs/assets/banner-light.png" width="760">
</picture>

![状態: パブリックベータ](https://img.shields.io/badge/%E7%8A%B6%E6%85%8B-%E3%83%91%E3%83%96%E3%83%AA%E3%83%83%E3%82%AF%E3%83%99%E3%83%BC%E3%82%BF-7EDC9A?labelColor=2B2F36)
[![TestFlight: 1.96.67 (147)](https://img.shields.io/badge/TestFlight-1.96.67%20%28147%29-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](https://testflight.apple.com/join/1FxhUgFM)
[![macOS: 公開済み](https://img.shields.io/badge/macOS-%E5%85%AC%E9%96%8B%E6%B8%88%E3%81%BF-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#ロードマップ)
[![iOS: 公開済み](https://img.shields.io/badge/iOS-%E5%85%AC%E9%96%8B%E6%B8%88%E3%81%BF-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#ロードマップ)
[![Windows: 2027年1月](https://img.shields.io/badge/Windows-2027%E5%B9%B41%E6%9C%88-C9CED6?labelColor=2B2F36&logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0iI2ZmZiI%2BPHBhdGggZD0iTTIgMmg5LjV2OS41SDJ6TTEyLjUwMCAySDIydjkuNTAwaC05LjUwMHpNMiAxMi41MDBoOS41MDBWMjJIMnpNMTIuNTAwIDEyLjUwMEgyMlYyMmgtOS41MDB6Ii8%2BPC9zdmc%2B&logoColor=white)](#ロードマップ)
[![Android: 2027年1月](https://img.shields.io/badge/Android-2027%E5%B9%B41%E6%9C%88-C9CED6?labelColor=2B2F36&logo=android&logoColor=white)](#ロードマップ)

[![ライセンス: AGPL-3.0](https://img.shields.io/badge/%E3%83%A9%E3%82%A4%E3%82%BB%E3%83%B3%E3%82%B9-AGPL--3.0-8EC5FF?labelColor=2B2F36&logo=gnu&logoColor=white)](LICENSE)
![開発言語: Python, Swift](https://img.shields.io/badge/%E9%96%8B%E7%99%BA%E8%A8%80%E8%AA%9E-Python%20%C2%B7%20Swift-8EC5FF?labelColor=2B2F36&logo=python&logoColor=white)
[![チャット: Matrix](https://img.shields.io/badge/%E3%83%81%E3%83%A3%E3%83%83%E3%83%88-Matrix-8EC5FF?labelColor=2B2F36&logo=matrix&logoColor=white)](https://matrix.org)

<a href="https://wa.me/16463257453"><img src="docs/assets/social/whatsapp.ja.svg" alt="SNS: WhatsApp"></a><a href="https://x.com/GuDuuOS"><img src="docs/assets/social/x-guduuos.svg" alt="X: @GuDuuOS"></a><a href="https://x.com/AnzzoGD"><img src="docs/assets/social/x-anzzogd.svg" alt="X: @AnzzoGD"></a>

<table>
<tr><td><a href="#主な機能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/main-ai.ja.dark.svg"><img alt="メイン AI: 目標を分けてフォロー (利用可能)" src="docs/assets/features/main-ai.ja.light.svg"></picture></a></td><td><a href="#主な機能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/memory.ja.dark.svg"><img alt="記憶: いつでも編集・削除 (利用可能)" src="docs/assets/features/memory.ja.light.svg"></picture></a></td></tr>
<tr><td><a href="#主な機能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/own-server.ja.dark.svg"><img alt="サーバー: アプリを自分のサーバーへ (利用可能)" src="docs/assets/features/own-server.ja.light.svg"></picture></a></td><td><a href="#今後の機能"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/sovereign-ai.ja.dark.svg"><img alt="ソブリン AI: 情報を自分の PC に (近日公開)" src="docs/assets/features/sovereign-ai.ja.light.svg"></picture></a></td></tr>
</table>

</div>

GuDuu は、あなたが成し遂げたいことを一緒に追いかけるパーソナル AI です。会話をし、
目標をステップに分け、結果が出るまでフォローします。大切なことを記憶し、その内容はいつでも編集、削除できます。チャットはオープンな
[Matrix](https://matrix.org) プロトコルで動くため、人と AI が同じ会話に参加できます。

このリポジトリはオープンソースの**個人版**です。自分で動かせるサーバーと、
Mac、iPhone、iPad のアプリを収録しています。Windows と Android のアプリは 2027 年 1 月中旬に公開する予定です。

> **パブリックベータ。** [手順ガイド](docs/selfhost/guide.ja.md)に沿って、自分のサーバーで GuDuu を
> 試せます。設定にはコマンドラインの経験が必要です。機能は今後変わることがあるため、バックアップを取ってください。[現在の状況](#現在の状況)をご覧ください。

## アプリを試す

アプリはまだ App Store で公開していません。iOS 17 以降の iPhone または iPad でテストに参加できます。

**[TestFlight でテストに参加する](https://testflight.apple.com/join/1FxhUgFM)** · 現在のテストバージョン：**1.96.67 (147)**

1. Apple の無料アプリ TestFlight を App Store からインストールし、上のリンクを開きます。
2. インストールする前に、TestFlight で GuDuu のバージョンが **1.96.67 (147)** であることを確認してください。
   「以前のビルド」から古いバージョンを選ばないでください。
3. すでに古いバージョンが入っている場合は、TestFlight で「アップデート」をタップします。

参加人数には上限があり、各バージョンは 90 日で期限切れになります。これは GuDuu の公式アプリです。ログイン画面で自分のサーバーを
選ばない限り公式サービスを使い、このリポジトリにない部分も一部含まれます。Mac では[ソースからビルド](apple/README.md)してください。

## 主な機能

- **メイン AI**：目標、ファイル、履歴を理解するアシスタントです。代わりに操作する前に確認します。
- **目標**：目標をステップに分け、実際の結果に基づいて完了にし、未完了の目標を定期的に見直します。
- **自分で管理できる記憶**：AI が知っている内容を確認、承認、編集、削除できます。
- **メッセージ**：Matrix 上の個別チャットとチャンネルに、人も AI も参加できます。
- **ファイルと調査**：文書を作成し、公開ウェブページを引用付きで調べます。
- **アプリ連携**：Google Workspace、Notion、Slack、GitHub、Dropbox、MCP サーバー向けのコードを含みます。
  セルフホストのサーバーでは、Google、Notion、Slack、Dropbox、X、および OAuth を使う MCP サーバーへの
  ブラウザーログインはまだ利用できません。

<p align="center">
  <img alt="メイン AI がランニングの目標を段階的な計画に分ける画面" src="docs/assets/app-goal-plan.png" width="270">
  &nbsp;&nbsp;
  <img alt="メイン AI がメールを下書きし、送信前に確認を待つ画面" src="docs/assets/app-email-draft.png" width="270">
</p>

*ベータ版の iPhone アプリです。会話は架空のものです。*

## 今後の機能

### ソブリン AI：プライバシーを中心に設計

私たちが最も力を入れている方向です。ソブリン AI（Sovereign AI）は、プライベートな情報を自分が
所有する機器に置いておけるようにする計画です。

- **自分のコンピューターで動くモデル**：日常の依頼をローカルで処理します。まず Mac から始めます。
- **記憶は手元に**：個人の記憶と知識は、暗号化して自分の機器に保存します。
- **先に個人情報を隠す**：より大きなクラウドモデルが必要なときは、名前や番号などを置き換えてから送信します。
- **共有する内容は自分で決める**：何を、誰に、なぜ送るのかを確認してから、許可または拒否できます。

最初のバージョンは 2027 年 1 月に公開する予定です。現在は開発中で、今回のリリースには含まれていません。

### アプリのオープンソース化

- **Mac、iPhone、iPad**：公開済みです。[`apple/`](apple/README.md) をご覧ください。
- **Windows と Android**：2027 年 1 月中旬の予定です。

### その他の予定

- セルフホストのサーバーから Google、Notion、Slack などにログインする
- Mac と Linux 向けのワンコマンドインストール（2027 年 1 月の予定）

これらは計画であり、時期は変わることがあります。順序は[ロードマップ](#ロードマップ)をご覧ください。

## 現在の状況

| 項目 | 状況 |
| --- | --- |
| ローカルサーバーでのログインと Matrix メッセージ | 開発用として利用可能 |
| 自分のモデルキーを使うセルフホスト用パーソナル AI API | 利用可能。管理者がアプリの「サーバー設定」で設定します（設定ページも使えます） |
| ソースからビルドする Mac、iPhone、iPad のアプリ | ソースコードを公開済み |
| アプリから自分のサーバーへの接続 | 利用可能。ログイン画面で選択します |
| [自分のサーバー用インストーラー](server/distro/private-node/README.md) | パブリックベータ。Docker、Python 3.11 以降、ログインコードを送るメールアカウントが必要 |
| ワンコマンドインストール | 未対応。2027 年 1 月に提供予定 |

## クイックスタート

Docker（Compose を含む）、Python 3.12、Git が必要です。すべて `127.0.0.1` だけで待ち受けます。

```bash
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock.txt
.venv/bin/python distro/dev/bootstrap.py
docker compose -f distro/dev/docker-compose.yml up -d --build
.venv/bin/python distro/dev/e2e_login.py
```

最後のコマンドは、テストユーザーでログインし、ルームを作成してメッセージを送信し、動作を確認します。
ここで起動するのはログインとメッセージ機能です。AI サービスを追加するには
[パーソナル API ガイド](server/distro/personal-api/README.md)（英語）をご覧ください。

停止するには `docker compose -f distro/dev/docker-compose.yml down` を実行します。
この開発環境はログインコードをローカルファイルに書き込むため、インターネットに公開しないでください。

## ロードマップ

1. サーバーのソースコードとローカル開発環境（今回のリリース）
2. Mac、iPhone、iPad アプリのソースコード（今回のリリース）
3. Windows と Android のソースコード（2027 年 1 月中旬の予定）
4. ソブリン AI：自分のコンピューターで動くプライベートな AI（最初のバージョンは 2027 年 1 月の予定）
5. Mac と Linux 向けのワンコマンドインストーラー（2027 年 1 月の予定）

## オープンソースと公式サービス

個人版は自由ソフトウェアです。AGPL の条件に従って、使用、変更、ホスティング、販売ができます。
モデルの利用を含む GuDuu の公式サービスは、別途有料のサブスクリプションです。
このソースコードには、サービスの認証情報やモデルの利用枠は含まれていません。

## 企業向けエディション

このリポジトリは個人版です。会社や組織で企業向けエディションが必要な場合は、[お問い合わせ](CONTACT.md#日本語)ください。

## 参加とライセンス

[コントリビューションガイド](CONTRIBUTING.md)と[行動規範](CODE_OF_CONDUCT.md)をお読みください。
セキュリティの問題は、[SECURITY.md](SECURITY.md) の手順に従って非公開で報告してください。

Copyright © 2026 GUDUUOS INC. GuDuu 独自のコードは [AGPL-3.0-only](LICENSE) で提供されます。
第三者のコンポーネントにはそれぞれのライセンスが適用されます（[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。
GuDuu の名称とロゴはライセンスの対象外です（[TRADEMARKS.md](TRADEMARKS.md)）。

この翻訳と[英語版](README.md)の内容が異なる場合は、英語版が優先されます。
