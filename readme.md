# 🎮 Twitch Title Manager

## *このツールは ChatGPT（GPT-5.1）を活用し、人間とAIの共同開発によって制作されています。*

---

## 📘 概要

**Twitch Title Manager** は、Twitch 配信者向けの補助ツールです。
シリーズ配信のタイトル管理・カテゴリー切り替え・Part番号の自動更新をワンクリックで行えるようになります。

OBS で配信準備をするたびにタイトル変更・カテゴリー変更を手打ちする必要はありません。
本ツール上でシリーズ名を選んで「適用」を押すだけで、Twitch API を通じて配信設定が更新されます。

Python/Tkinter ベースの軽量アプリとして動作し、ローカル JSON にシリーズ情報を安全に保存します。

---

## ✨ 主な機能

* 🔑 Twitch API のトークン設定・保存
* 🎮「シリーズ」単位で、タイトル・カテゴリー・サムネ情報を保存
* 🔁 `$count` を含めたタイトル自動更新（例：**Part 3 → Part 4**）
* 🖼 ゲームカテゴリは **検索して候補一覧から選択可能**
* ▶ Twitch API を直接叩いて **配信タイトル & カテゴリーを即時反映**
* 📋「配信タイトル + URL」をワンクリックでコピー
* 💾 JSON でシリーズ管理（GitHubバックアップも簡単）

---

## 🛠 必要環境

* Python **3.9 以上**
* 以下のライブラリ

  ```
  pip install requests
  ```
* Windows / Mac / Linux で動作確認済み

---

## 🚀 セットアップ手順

### 1. Twitch Developer Console でアプリ登録

1. [https://dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps) へアクセス
2. 「アプリケーションを登録」
3. 以下を設定：

| 項目             | 設定                      |
| -------------- | ----------------------- |
| 名前             | 任意（例：title_change_tool） |
| OAuthリダイレクトURL | `http://localhost`      |
| カテゴリー          | *任意*                    |
| クライアントのタイプ     | **機密保持**                |

4. 作成後、表示される **Client ID** をコピー
5. **Client Secret** を発行してコピー
6. OAuth Token Generator を使って **アクセストークン・リフレッシュトークン** を取得

   * [https://twitchtokengenerator.com/](https://twitchtokengenerator.com/) など

取得した情報はツール起動後に入力する。

---

## 📁 JSONファイルの保存場所

初回実行後、以下のファイルが生成される：

```
config.json  → Twitch API設定保存
series.json  → シリーズ一覧の保存
```

GitHub にバックアップする場合、この2つをコミットすれば良い。

---

## 🖥 画面構成

### 🌐 上部：Twitch API 設定欄

* Client ID
* Client Secret
* Access Token
* Refresh Token
* チャンネル名（ログインIDのみ）
* チャンネルURL

**接続テスト** ボタンで、/users API にアクセスして認証確認。

---

### 📚 中央：シリーズ一覧

* シリーズ名
* タイトルテンプレート
* カテゴリー名 / ID
* サムネイルURL（任意）
* Part カウンタ（内部で保持）

「新規作成」「編集」「削除」「適用」が用意されている。

---

### ✏ シリーズ編集ダイアログ

* シリーズ名
* タイトル（例：`【RPG】ゼノブレイド3 Part $count`）
* カテゴリー名
* カテゴリー検索 → 候補一覧から選択
* サムネイルURL
* Part カウンタ初期値

---

### ▶ 適用（Twitch反映）

シリーズの「適用」ボタンを押すと：

1. `$count` が自動置換 → 例：Part 12
2. Twitch API に PATCH

   * `title`
   * `game_id`
3. カウンタが +1 されて `series.json` に保存

---

### 📋 コピー機能

画面下部の「コピー」ボタンで以下の文章をクリップボードにコピー：

```
【RPG】ゼノブレイド3 Part 7
https://www.twitch.tv/xxxxxx
```

SNS告知に即利用できる。

---

## 🔐 セキュリティ

* 配信者本人の PC にのみ設定が保存される
* JSON はプレーンテキストなので、必要なら OS の暗号化フォルダ等に置くこと
* GitHub に公開レポジトリとして置く場合は config.json をコミットしないこと

---

## 🗂 GitHubへの配置例

```
TwitchTitleManager/
 ├── README.md   ← このマニュアル
 ├── twitch_title_manager.py
 ├── config.json   (※公開しない)
 └── series.json   (※必要なら公開)
```

---

## 📝 ライセンス

このツールは以下の条件で自由に利用できます：

* 個人配信での利用 OK
* 改変 OK
* 再配布 OK
* ただし **ChatGPT を利用して作られた旨を明記** すること（クレジット）

---

## 🧩 貢献（Contribution）

バグ報告や機能追加要望は Issue へ。
特に以下の強化案は歓迎される：

* OBS WebSocket 連携
* サムネ画像の自動アップロード
* YouTube 同期版
* GUI のテーマ切り替え
* JSON → SQLite 移行

