#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Twitch 配信タイトル管理ツール (Tkinter 版 + OAuth 対応)

機能:
- Twitch 設定の保存/読み込み (JSON)
- OAuth 認証URL生成 → code から access_token / refresh_token 取得
- シリーズの一覧表示/追加/編集/削除
- $count 付きタイトルテンプレートとカウント管理
- 「適用」ボタンで Twitch API にタイトル＆カテゴリーを更新
- 適用後に告知用テキストを生成
- 「タイトルコピー」ボタンで 「配信タイトル + 改行 + 配信URL」をコピー
- 告知文コピー

必要ライブラリ:
    pip install requests
"""

import json
import os
import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import requests
import webbrowser
import threading
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler

JSON_FILE = "stream_profiles.json"

TWITCH_API_BASE = "https://api.twitch.tv/helix"
TWITCH_OAUTH_BASE = "https://id.twitch.tv/oauth2"
REDIRECT_URI = "http://localhost:3000"
# 必要なスコープ。タイトル/カテゴリ変更には channel:manage:broadcast があればよい
REQUIRED_SCOPES = ["channel:manage:broadcast"]

# OAuth用のローカルサーバー
class OAuthCallbackHandler(BaseHTTPRequestHandler):
    auth_code = None
    
    def do_GET(self):
        # URLからクエリパラメータを解析
        parsed_path = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed_path.query)
        
        if 'code' in params:
            OAuthCallbackHandler.auth_code = params['code'][0]
            self.send_response(200)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write("""
                <html><body style="font-family: sans-serif; text-align: center; padding-top: 50px;">
                <h2>✓ 認証成功！</h2>
                <p>このウィンドウを閉じて、アプリケーションに戻ってください。</p>
                </body></html>
            """.encode('utf-8'))
        else:
            self.send_response(400)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write("""
                <html><body style="font-family: sans-serif; text-align: center; padding-top: 50px;">
                <h2>✗ 認証失敗</h2>
                <p>認証コードが見つかりませんでした。</p>
                </body></html>
            """.encode('utf-8'))
    
    def log_message(self, format, *args):
        pass  # ログを抑制

# =========================
# JSON 読み書きユーティリティ
# =========================

def load_config():
    if not os.path.exists(JSON_FILE):
        return {
            "twitch": {
                "client_id": "",
                "client_secret": "",
                "access_token": "",
                "refresh_token": "",
                "channel_name": "",
                "channel_id": "",
                "channel_url": "",
            },
            "series_list": [],
            "history": [],
        }
    with open(JSON_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(config):
    with open(JSON_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def generate_series_id(series_list, base="series"):
    existing_ids = {s.get("id") for s in series_list}
    i = 1
    while True:
        candidate = f"{base}_{i}"
        if candidate not in existing_ids:
            return candidate
        i += 1


# =========================
# Twitch API / OAuth 関連
# =========================

def twitch_get_headers(twitch_conf):
    """
    Twitch API 用ヘッダを作成
    """
    access_token = twitch_conf.get("access_token") or ""
    client_id = twitch_conf.get("client_id") or ""
    if not access_token or not client_id:
        raise ValueError("TwitchのAccess TokenまたはClient IDが設定されていません。")
    return {
        "Authorization": f"Bearer {access_token}",
        "Client-Id": client_id,
        "Content-Type": "application/json",
    }

def api_call_with_refresh(func, twitch_conf, config_data, *args, **kwargs):
    """
    API呼び出しを実行し、401エラーの場合は自動的にトークンをリフレッシュして再試行
    """
    try:
        return func(twitch_conf, *args, **kwargs)
    except RuntimeError as e:
        error_msg = str(e)
        # 401 Unauthorizedの場合はトークンリフレッシュを試みる
        if "401" in error_msg or "Unauthorized" in error_msg:
            try:
                twitch_conf = refresh_access_token(twitch_conf)
                config_data["twitch"] = twitch_conf
                save_config(config_data)
                # リフレッシュ後に再試行
                return func(twitch_conf, *args, **kwargs)
            except Exception as refresh_error:
                raise RuntimeError(f"トークンの自動更新に失敗しました: {refresh_error}")
        raise

def twitch_get_channel_info(twitch_conf):
    """
    現在のチャンネル情報を取得する (接続テスト用)
    """
    headers = twitch_get_headers(twitch_conf)
    channel_name = twitch_conf.get("channel_name")
    if not channel_name:
        raise ValueError("チャンネル名が設定されていません。")

    # ユーザー情報取得
    params = {"login": channel_name}
    resp = requests.get(f"{TWITCH_API_BASE}/users", headers=headers, params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"/users エラー: {resp.status_code} {resp.text}")

    data = resp.json().get("data", [])
    if not data:
        raise RuntimeError("指定されたチャンネル名のユーザーが見つかりません。")

    user = data[0]
    user_id = user["id"]

    # チャンネル情報取得
    params = {"broadcaster_id": user_id}
    resp = requests.get(f"{TWITCH_API_BASE}/channels", headers=headers, params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"/channels エラー: {resp.status_code} {resp.text}")

    ch_data = resp.json().get("data", [])
    if not ch_data:
        raise RuntimeError("チャンネル情報が取得できませんでした。")

    channel_info = ch_data[0]
    return user_id, channel_info


def twitch_update_channel(twitch_conf, title, category_id=None):
    """
    チャンネルのタイトル & カテゴリーを更新
    """
    headers = twitch_get_headers(twitch_conf)
    channel_name = twitch_conf.get("channel_name")
    if not channel_name:
        raise ValueError("チャンネル名が設定されていません。")

    # ユーザーID取得
    params = {"login": channel_name}
    resp = requests.get(f"{TWITCH_API_BASE}/users", headers=headers, params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"/users エラー: {resp.status_code} {resp.text}")
    data = resp.json().get("data", [])
    if not data:
        raise RuntimeError("指定されたチャンネル名のユーザーが見つかりません。")
    user_id = data[0]["id"]

    # PATCH /channels
    payload = {"title": title}
    if category_id:
        payload["game_id"] = category_id

    resp = requests.patch(
        f"{TWITCH_API_BASE}/channels?broadcaster_id={user_id}",
        headers=headers,
        json=payload,
    )
    if resp.status_code != 204:
        # 204 No Content が正常
        raise RuntimeError(f"/channels 更新エラー: {resp.status_code} {resp.text}")


def twitch_search_categories(twitch_conf, query):
    """
    ゲームカテゴリ検索: query から候補を返す
    戻り値: [{"id": "...", "name": "...", "box_art_url": "..."}, ...]
    """
    if not query:
        raise ValueError("検索キーワードが空です。")
    headers = twitch_get_headers(twitch_conf)
    params = {"query": query}
    resp = requests.get(f"{TWITCH_API_BASE}/search/categories", headers=headers, params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"/search/categories エラー: {resp.status_code} {resp.text}")
    return resp.json().get("data", [])


def build_auth_url(twitch_conf):
    """
    ユーザー認可画面に飛ぶためのURLを生成
    """
    client_id = twitch_conf.get("client_id") or ""
    if not client_id:
        raise ValueError("Client ID が設定されていません。")

    scope_str = " ".join(REQUIRED_SCOPES)
    params = (
        f"client_id={client_id}"
        f"&redirect_uri={REDIRECT_URI}"
        f"&response_type=code"
        f"&scope={scope_str}"
    )
    return f"{TWITCH_OAUTH_BASE}/authorize?{params}"


def exchange_code_for_tokens(twitch_conf, code):
    """
    認可コードから access_token / refresh_token を取得し、twitch_conf を更新して返す
    """
    client_id = twitch_conf.get("client_id") or ""
    client_secret = twitch_conf.get("client_secret") or ""
    if not client_id or not client_secret:
        raise ValueError("Client ID または Client Secret が設定されていません。")
    if not code:
        raise ValueError("認可コードが空です。")

    data = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT_URI,
    }
    resp = requests.post(f"{TWITCH_OAUTH_BASE}/token", data=data)
    if resp.status_code != 200:
        raise RuntimeError(f"トークン取得エラー: {resp.status_code} {resp.text}")

    body = resp.json()
    twitch_conf["access_token"] = body.get("access_token", "")
    twitch_conf["refresh_token"] = body.get("refresh_token", "")
    # scope, expires_in 等も必要なら保存しても良い
    return twitch_conf


def refresh_access_token(twitch_conf):
    """
    refresh_token から access_token を更新
    """
    client_id = twitch_conf.get("client_id") or ""
    client_secret = twitch_conf.get("client_secret") or ""
    refresh_token = twitch_conf.get("refresh_token") or ""
    if not client_id or not client_secret or not refresh_token:
        raise ValueError("Client ID / Client Secret / Refresh Token が不足しています。")

    data = {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    resp = requests.post(f"{TWITCH_OAUTH_BASE}/token", data=data)
    if resp.status_code != 200:
        raise RuntimeError(f"トークン更新エラー: {resp.status_code} {resp.text}")

    body = resp.json()
    twitch_conf["access_token"] = body.get("access_token", "")
    twitch_conf["refresh_token"] = body.get("refresh_token", refresh_token)
    return twitch_conf


# =========================
# GUI: シリーズ編集ダイアログ
# =========================
class CategorySelectDialog(tk.Toplevel):
    """Twitchカテゴリ候補をユーザーに選ばせる簡易ダイアログ"""

    def __init__(self, master, results):
        super().__init__(master)
        self.title("カテゴリー候補を選択")
        self.resizable(False, False)

        self._results = results
        self.result_index = None  # 選ばれたインデックス

        # リストボックス
        lb_height = min(10, len(results)) if results else 5
        self.listbox = tk.Listbox(self, width=60, height=lb_height)
        for r in results:
            name = r.get("name", "")
            cid = r.get("id", "")
            self.listbox.insert(tk.END, f"{name} ({cid})")
        self.listbox.pack(padx=8, pady=8)

        # ボタン
        btn_frame = tk.Frame(self)
        btn_frame.pack(pady=(0, 8))
        tk.Button(btn_frame, text="OK", width=8, command=self.on_ok).pack(side=tk.LEFT, padx=4)
        tk.Button(btn_frame, text="キャンセル", width=8, command=self.on_cancel).pack(side=tk.LEFT, padx=4)

        # ダブルクリックでもOK扱い
        self.listbox.bind("<Double-1>", lambda e: self.on_ok())

        self.protocol("WM_DELETE_WINDOW", self.on_cancel)
        self.grab_set()
        self.listbox.focus_set()

    def on_ok(self):
        sel = self.listbox.curselection()
        if not sel:
            return
        self.result_index = sel[0]
        self.destroy()

    def on_cancel(self):
        self.result_index = None
        self.destroy()

class SeriesDialog(tk.Toplevel):
    """
    シリーズ追加/編集用ダイアログ
    """

    def __init__(self, master, twitch_conf, series=None, on_save=None):
        super().__init__(master)
        self.title("シリーズ編集")
        self.twitch_conf = twitch_conf
        self.series = series or {}
        self.on_save = on_save

        self.resizable(False, False)

        # フィールド用変数
        self.var_series_name = tk.StringVar(value=self.series.get("series_name", ""))
        self.var_title_template = tk.StringVar(value=self.series.get("title_template", ""))
        self.var_count = tk.IntVar(value=self.series.get("count", 0))
        self.var_category_name = tk.StringVar(value=self.series.get("category_name", ""))
        self.var_category_id = tk.StringVar(value=self.series.get("category_id", ""))
        self.var_zero_pad = tk.IntVar(value=self.series.get("count_zero_pad", 0))
        self.var_thumbnail_path = tk.StringVar(value=self.series.get("thumbnail_path", ""))
        self.var_memo = tk.StringVar(value=self.series.get("memo", ""))

        self.create_widgets()
        self.grab_set()
        self.transient(master)

    def create_widgets(self):
        pad = {"padx": 5, "pady": 3}

        row = 0
        tk.Label(self, text="シリーズ名").grid(row=row, column=0, sticky="e", **pad)
        tk.Entry(self, textvariable=self.var_series_name, width=40).grid(row=row, column=1, columnspan=2, sticky="w", **pad)

        row += 1
        tk.Label(self, text="タイトルテンプレート\n(例: Part $count)").grid(row=row, column=0, sticky="e", **pad)
        tk.Entry(self, textvariable=self.var_title_template, width=50).grid(row=row, column=1, columnspan=2, sticky="w", **pad)

        row += 1
        tk.Label(self, text="現在カウント\n(最後に使った番号)").grid(row=row, column=0, sticky="e", **pad)
        tk.Entry(self, textvariable=self.var_count, width=10).grid(row=row, column=1, sticky="w", **pad)

        row += 1
        tk.Label(self, text="カテゴリー名").grid(row=row, column=0, sticky="e", **pad)
        tk.Entry(self, textvariable=self.var_category_name, width=30).grid(row=row, column=1, sticky="w", **pad)
        tk.Button(self, text="ID検索", command=self.search_category_id).grid(row=row, column=2, sticky="w", **pad)

        row += 1
        tk.Label(self, text="カテゴリーID").grid(row=row, column=0, sticky="e", **pad)
        tk.Entry(self, textvariable=self.var_category_id, width=30).grid(row=row, column=1, sticky="w", **pad)

        row += 1
        tk.Label(self, text="ゼロ埋め桁数\n(0=無し)").grid(row=row, column=0, sticky="e", **pad)
        tk.Entry(self, textvariable=self.var_zero_pad, width=10).grid(row=row, column=1, sticky="w", **pad)

        row += 1
        tk.Label(self, text="サムネイル画像").grid(row=row, column=0, sticky="e", **pad)
        tk.Entry(self, textvariable=self.var_thumbnail_path, width=40).grid(row=row, column=1, sticky="w", **pad)
        tk.Button(self, text="参照", command=self.browse_thumbnail).grid(row=row, column=2, sticky="w", **pad)

        row += 1
        tk.Label(self, text="メモ").grid(row=row, column=0, sticky="ne", **pad)
        tk.Entry(self, textvariable=self.var_memo, width=50).grid(row=row, column=1, columnspan=2, sticky="w", **pad)

        row += 1
        btn_frame = tk.Frame(self)
        btn_frame.grid(row=row, column=0, columnspan=3, pady=10)
        tk.Button(btn_frame, text="OK", width=10, command=self.save).pack(side=tk.LEFT, padx=5)
        tk.Button(btn_frame, text="キャンセル", width=10, command=self.destroy).pack(side=tk.LEFT, padx=5)

    def browse_thumbnail(self):
        path = filedialog.askopenfilename(
            title="サムネイル画像を選択",
            filetypes=[("画像ファイル", "*.png;*.jpg;*.jpeg;*.gif;*.webp"), ("すべてのファイル", "*.*")]
        )
        if path:
            self.var_thumbnail_path.set(path)

    def search_category_id(self):
        query = self.var_category_name.get().strip()
        if not query:
            messagebox.showwarning("警告", "カテゴリー名を入力してください。")
            return
        try:
            results = twitch_search_categories(self.twitch_conf, query)
        except Exception as e:
            messagebox.showerror("エラー", f"カテゴリー検索に失敗しました:\n{e}")
            return

        if not results:
            messagebox.showinfo("結果なし", "該当するカテゴリーが見つかりませんでした。")
            return

        # ★ここから変更：候補一覧ダイアログを開いて選ばせる
        dlg = CategorySelectDialog(self, results)
        self.wait_window(dlg)

        if dlg.result_index is None:
            # キャンセルされた
            return

        selected = results[dlg.result_index]
        self.var_category_name.set(selected.get("name", ""))
        self.var_category_id.set(selected.get("id", ""))

        messagebox.showinfo(
            "カテゴリ設定",
            f"カテゴリーIDを設定しました:\n{selected.get('name')} ({selected.get('id')})"
        )


    def save(self):
        series_name = self.var_series_name.get().strip()
        title_template = self.var_title_template.get().strip()
        if not series_name or not title_template:
            messagebox.showwarning("警告", "シリーズ名とタイトルテンプレートは必須です。")
            return

        try:
            count = int(self.var_count.get())
        except ValueError:
            messagebox.showwarning("警告", "現在カウントは数値で入力してください。")
            return

        try:
            zero_pad = int(self.var_zero_pad.get())
        except ValueError:
            zero_pad = 0

        updated = dict(self.series)  # 元のシリーズに上書き
        updated["series_name"] = series_name
        updated["title_template"] = title_template
        updated["count"] = count
        updated["category_name"] = self.var_category_name.get().strip()
        updated["category_id"] = self.var_category_id.get().strip()
        updated["count_zero_pad"] = zero_pad
        updated["thumbnail_path"] = self.var_thumbnail_path.get().strip()
        updated["memo"] = self.var_memo.get().strip()

        if self.on_save:
            self.on_save(updated)
        self.destroy()


# =========================
# GUI: メインアプリ
# =========================

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Twitch 配信タイトル管理ツール")
        self.geometry("900x640")

        self.config_data = load_config()

        self.create_widgets()
        self.refresh_series_list()

    # -------------
    # UI 構築
    # -------------

    def create_widgets(self):
        # Twitch 設定フレーム
        self.create_twitch_frame()

        # シリーズ一覧フレーム
        self.create_series_frame()

        # 告知エリア
        self.create_notice_frame()

    def create_twitch_frame(self):
        frame = ttk.LabelFrame(self, text="Twitch 設定 / OAuth")
        frame.pack(fill=tk.X, padx=5, pady=5)

        tconf = self.config_data["twitch"]

        self.var_client_id = tk.StringVar(value=tconf.get("client_id", ""))
        self.var_client_secret = tk.StringVar(value=tconf.get("client_secret", ""))
        self.var_access_token = tk.StringVar(value=tconf.get("access_token", ""))
        self.var_refresh_token = tk.StringVar(value=tconf.get("refresh_token", ""))
        self.var_channel_name = tk.StringVar(value=tconf.get("channel_name", ""))
        self.var_channel_url = tk.StringVar(value=tconf.get("channel_url", ""))

        # 認可コード入力用
        self.var_auth_code = tk.StringVar()

        pad = {"padx": 5, "pady": 2}

        row = 0
        ttk.Label(frame, text="ストリームキー").grid(row=row, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.var_client_id, width=40).grid(row=row, column=1, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="Client Secret").grid(row=row, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.var_client_secret, width=40, show="*").grid(row=row, column=1, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="Access Token").grid(row=row, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.var_access_token, width=40, show="*").grid(row=row, column=1, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="Refresh Token").grid(row=row, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.var_refresh_token, width=40, show="*").grid(row=row, column=1, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="チャンネル名").grid(row=row, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.var_channel_name, width=40).grid(row=row, column=1, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="チャンネルURL").grid(row=row, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.var_channel_url, width=40).grid(row=row, column=1, sticky="w", **pad)

        # OAuth 認可コード
        row += 1
        ttk.Label(frame, text="認可コード").grid(row=row, column=0, sticky="e", **pad)
        ttk.Entry(frame, textvariable=self.var_auth_code, width=40).grid(row=row, column=1, sticky="w", **pad)

        row += 1
        btn_frame = tk.Frame(frame)
        btn_frame.grid(row=row, column=0, columnspan=2, sticky="w", padx=5, pady=5)
        
        # 既存のボタン3つを削除して、以下の1つに置き換え
        ttk.Button(btn_frame, text="認証して接続テスト", command=self.on_open_auth_url).pack(side=tk.LEFT, padx=3)
        #ttk.Button(btn_frame, text="認証URLを開く", command=self.on_open_auth_url).pack(side=tk.LEFT, padx=3)
        #ttk.Button(btn_frame, text="コードからトークン取得", command=self.on_get_tokens_from_code).pack(side=tk.LEFT, padx=3)
        #ttk.Button(btn_frame, text="トークン更新", command=self.on_refresh_token).pack(side=tk.LEFT, padx=3)
        #ttk.Button(btn_frame, text="接続テスト", command=self.on_test_connection).pack(side=tk.LEFT, padx=3)
        ttk.Button(btn_frame, text="設定保存", command=self.on_save_twitch_settings).pack(side=tk.LEFT, padx=3)

    def create_series_frame(self):
        frame = ttk.LabelFrame(self, text="シリーズ一覧")
        frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # 上部ボタン
        top_frame = tk.Frame(frame)
        top_frame.pack(fill=tk.X)
        ttk.Button(top_frame, text="＋ 新規シリーズ作成", command=self.on_add_series).pack(side=tk.LEFT, padx=3, pady=3)

        # Treeview (シリーズ一覧)
        columns = ("series_name", "category_name", "count", "title_template", "last_title")
        self.series_tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        self.series_tree.heading("series_name", text="シリーズ名")
        self.series_tree.heading("category_name", text="カテゴリー")
        self.series_tree.heading("count", text="カウント")
        self.series_tree.heading("title_template", text="タイトルテンプレート")
        self.series_tree.heading("last_title", text="最終適用タイトル")

        self.series_tree.column("series_name", width=180)
        self.series_tree.column("category_name", width=140)
        self.series_tree.column("count", width=60, anchor="e")
        self.series_tree.column("title_template", width=260)
        self.series_tree.column("last_title", width=260)

        self.series_tree.pack(fill=tk.BOTH, expand=True, padx=3, pady=3)

        # 下部ボタン
        btn_frame = tk.Frame(frame)
        btn_frame.pack(fill=tk.X)
        ttk.Button(btn_frame, text="編集", command=self.on_edit_series).pack(side=tk.LEFT, padx=3, pady=3)
        ttk.Button(btn_frame, text="削除", command=self.on_delete_series).pack(side=tk.LEFT, padx=3, pady=3)
        ttk.Button(btn_frame, text="適用", command=self.on_apply_series).pack(side=tk.LEFT, padx=3, pady=3)

    def create_notice_frame(self):
        frame = ttk.LabelFrame(self, text="配信告知")
        frame.pack(fill=tk.BOTH, padx=5, pady=5)

        pad = {"padx": 5, "pady": 2}

        self.var_preview_title = tk.StringVar()
        self.var_preview_url = tk.StringVar()

        row = 0
        ttk.Label(frame, text="配信タイトル").grid(row=row, column=0, sticky="ne", **pad)
        tk.Entry(frame, textvariable=self.var_preview_title, width=80).grid(row=row, column=1, sticky="w", **pad)
        # ★ここを変更：タイトル＋URLをコピーする
        ttk.Button(
            frame,
            text="コピー",
            command=self.copy_title_and_url
        ).grid(row=row, column=2, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="配信URL").grid(row=row, column=0, sticky="ne", **pad)
        tk.Entry(frame, textvariable=self.var_preview_url, width=80).grid(row=row, column=1, sticky="w", **pad)
        ttk.Button(
            frame,
            text="コピー",
            command=lambda: self.copy_to_clipboard(self.var_preview_url.get())
        ).grid(row=row, column=2, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="告知文").grid(row=row, column=0, sticky="ne", **pad)
        self.txt_notice = tk.Text(frame, width=80, height=4)
        self.txt_notice.grid(row=row, column=1, sticky="w", **pad)
        ttk.Button(frame, text="コピー", command=self.copy_notice).grid(row=row, column=2, sticky="nw", **pad)

    # -------------
    # Twitch 設定 / OAuth
    # -------------

    def sync_twitch_conf_from_vars(self):
        tconf = self.config_data["twitch"]
        tconf["client_id"] = self.var_client_id.get().strip()
        tconf["client_secret"] = self.var_client_secret.get().strip()
        tconf["access_token"] = self.var_access_token.get().strip()
        tconf["refresh_token"] = self.var_refresh_token.get().strip()
        tconf["channel_name"] = self.var_channel_name.get().strip()
        tconf["channel_url"] = self.var_channel_url.get().strip()
        return tconf

    def sync_vars_from_twitch_conf(self):
        tconf = self.config_data["twitch"]
        self.var_client_id.set(tconf.get("client_id", ""))
        self.var_client_secret.set(tconf.get("client_secret", ""))
        self.var_access_token.set(tconf.get("access_token", ""))
        self.var_refresh_token.set(tconf.get("refresh_token", ""))
        self.var_channel_name.set(tconf.get("channel_name", ""))
        self.var_channel_url.set(tconf.get("channel_url", ""))

    def on_save_twitch_settings(self):
        self.sync_twitch_conf_from_vars()
        save_config(self.config_data)
        messagebox.showinfo("保存", "Twitch設定を保存しました。")

    def on_open_auth_url(self):
        """
        認証を自動で行う（ローカルサーバーで認可コードを自動取得）
        """
        try:
            tconf = self.sync_twitch_conf_from_vars()
            url = build_auth_url(tconf)
        except Exception as e:
            messagebox.showerror("エラー", f"認証URLの生成に失敗しました:\n{e}")
            return
        
        # ローカルサーバーを起動
        OAuthCallbackHandler.auth_code = None
        server = HTTPServer(('localhost', 3000), OAuthCallbackHandler)
        
        def run_server():
            server.handle_request()  # 1リクエストのみ処理
        
        # バックグラウンドでサーバー起動
        server_thread = threading.Thread(target=run_server, daemon=True)
        server_thread.start()
        
        # ブラウザで認証画面を開く
        webbrowser.open(url)
        
        # 認可コードの取得を待機（最大30秒）
        for _ in range(30):
            if OAuthCallbackHandler.auth_code is not None:
                break
            self.after(1000)  # 1秒待機
            self.update()
        
        if OAuthCallbackHandler.auth_code is None:
            messagebox.showerror("エラー", "認証がタイムアウトしました。もう一度お試しください。")
            return
        
        # 認可コードからトークンを取得
        try:
            tconf = exchange_code_for_tokens(tconf, OAuthCallbackHandler.auth_code)
            self.config_data["twitch"] = tconf
            save_config(self.config_data)
            self.sync_vars_from_twitch_conf()
            
            # 接続テストも実行
            try:
                user_id, ch_info = twitch_get_channel_info(tconf)
                self.config_data["twitch"]["channel_id"] = user_id
                save_config(self.config_data)
                
                title = ch_info.get("title", "")
                game_name = ch_info.get("game_name", "")
                messagebox.showinfo(
                    "認証成功",
                    f"認証と接続テストに成功しました！\n\n"
                    f"チャンネルID: {user_id}\n"
                    f"現在のタイトル: {title}\n"
                    f"カテゴリー: {game_name}"
                )
            except Exception as e:
                messagebox.showwarning(
                    "注意",
                    f"認証には成功しましたが、接続テストでエラーが発生しました:\n{e}\n\n"
                    f"設定を確認してください。"
                )
        except Exception as e:
            messagebox.showerror("エラー", f"トークン取得に失敗しました:\n{e}")

    def on_get_tokens_from_code(self):
        """
        認可コードからアクセストークンを取得
        """
        code = self.var_auth_code.get().strip()
        if not code:
            messagebox.showwarning("警告", "認可コードを入力してください。")
            return
        try:
            tconf = self.sync_twitch_conf_from_vars()
            tconf = exchange_code_for_tokens(tconf, code)
            self.config_data["twitch"] = tconf
            save_config(self.config_data)
            self.sync_vars_from_twitch_conf()
            messagebox.showinfo("成功", "アクセストークンとリフレッシュトークンを取得しました。")
        except Exception as e:
            messagebox.showerror("エラー", f"トークン取得に失敗しました:\n{e}")

    def on_refresh_token(self):
        """
        Refresh Token から Access Token を更新
        """
        try:
            tconf = self.sync_twitch_conf_from_vars()
            tconf = refresh_access_token(tconf)
            self.config_data["twitch"] = tconf
            save_config(self.config_data)
            self.sync_vars_from_twitch_conf()
            messagebox.showinfo("成功", "アクセストークンを更新しました。")
        except Exception as e:
            messagebox.showerror("エラー", f"トークン更新に失敗しました:\n{e}")

    def on_test_connection(self):
            self.on_save_twitch_settings()  # 一旦保存してから試す
            tconf = self.config_data["twitch"]
            try:
                user_id, ch_info = api_call_with_refresh(
                    twitch_get_channel_info,
                    tconf,
                    self.config_data
                )
            except Exception as e:
                messagebox.showerror("接続エラー", f"接続テストに失敗しました:\n{e}")
                return

            self.config_data["twitch"]["channel_id"] = user_id
            save_config(self.config_data)

            title = ch_info.get("title", "")
            game_name = ch_info.get("game_name", "")
            messagebox.showinfo("接続成功", f"チャンネルID: {user_id}\nタイトル: {title}\nカテゴリー: {game_name}")

    # -------------
    # シリーズ一覧 操作
    # -------------

    def refresh_series_list(self):
        # 一度クリア
        for i in self.series_tree.get_children():
            self.series_tree.delete(i)

        for series in self.config_data.get("series_list", []):
            self.series_tree.insert(
                "",
                tk.END,
                iid=series.get("id"),
                values=(
                    series.get("series_name", ""),
                    series.get("category_name", ""),
                    series.get("count", 0),
                    series.get("title_template", ""),
                    series.get("last_title", ""),
                ),
            )

    def get_selected_series(self):
        sel = self.series_tree.selection()
        if not sel:
            return None
        sid = sel[0]
        for s in self.config_data.get("series_list", []):
            if s.get("id") == sid:
                return s
        return None

    def on_add_series(self):
        def on_save_series(new_series):
            if "id" not in new_series or not new_series["id"]:
                new_series["id"] = generate_series_id(self.config_data["series_list"])
            if "last_title" not in new_series:
                new_series["last_title"] = ""
            self.config_data["series_list"].append(new_series)
            save_config(self.config_data)
            self.refresh_series_list()

        SeriesDialog(self, self.config_data["twitch"], series=None, on_save=on_save_series)

    def on_edit_series(self):
        series = self.get_selected_series()
        if not series:
            messagebox.showwarning("警告", "編集するシリーズを選択してください。")
            return

        def on_save_series(updated):
            # id は固定
            updated["id"] = series["id"]
            # last_title は維持（テンプレ変更しても前回の履歴としては残す）
            updated.setdefault("last_title", series.get("last_title", ""))
            # 置き換え
            lst = self.config_data["series_list"]
            for i, s in enumerate(lst):
                if s.get("id") == series["id"]:
                    lst[i] = updated
                    break
            save_config(self.config_data)
            self.refresh_series_list()

        SeriesDialog(self, self.config_data["twitch"], series=series, on_save=on_save_series)

    def on_delete_series(self):
        series = self.get_selected_series()
        if not series:
            messagebox.showwarning("警告", "削除するシリーズを選択してください。")
            return

        if not messagebox.askyesno("確認", f"シリーズ「{series.get('series_name', '')}」を削除しますか？"):
            return

        lst = self.config_data["series_list"]
        lst = [s for s in lst if s.get("id") != series["id"]]
        self.config_data["series_list"] = lst
        save_config(self.config_data)
        self.refresh_series_list()

    def on_apply_series(self):
        series = self.get_selected_series()
        if not series:
            messagebox.showwarning("警告", "適用するシリーズを選択してください。")
            return

        tconf = self.config_data["twitch"]

        # カテゴリーIDチェック
        category_id = series.get("category_id") or None
        if not category_id:
            if not messagebox.askyesno("確認", "カテゴリーIDが設定されていません。\nタイトルのみ更新しますか？"):
                return

        # count → next_count
        count = int(series.get("count", 0))
        next_count = count + 1
        zero_pad = int(series.get("count_zero_pad", 0))
        if zero_pad and zero_pad > 0:
            count_str = str(next_count).zfill(zero_pad)
        else:
            count_str = str(next_count)

        template = series.get("title_template", "")
        if "$count" in template:
            title = template.replace("$count", count_str)
        else:
            title = template  # 万が一 $count が無くてもそのまま

        try:
            api_call_with_refresh(
                twitch_update_channel,
                tconf,
                self.config_data,
                title,
                category_id=category_id
            )
        except Exception as e:
            messagebox.showerror("エラー", f"Twitchへの適用に失敗しました:\n{e}")
            return

        # 成功したらカウント更新 & last_title 更新
        series["count"] = next_count
        series["last_title"] = title
        # history に追加
        self.config_data.setdefault("history", []).append({
            "datetime": datetime.datetime.now().isoformat(timespec="seconds"),
            "series_id": series.get("id"),
            "title": title,
            "category_name": series.get("category_name", ""),
        })
        save_config(self.config_data)
        self.refresh_series_list()

        # 告知エリア更新
        self.var_preview_title.set(title)
        url = tconf.get("channel_url") or ""
        self.var_preview_url.set(url)
        notice = f"【配信開始】{title}\n▼Twitch\n{url}"
        self.txt_notice.delete("1.0", tk.END)
        self.txt_notice.insert("1.0", notice)

        messagebox.showinfo("適用完了", "Twitchの配信情報を更新しました。")

    # -------------
    # 告知コピー
    # -------------

    def copy_to_clipboard(self, text):
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        messagebox.showinfo("コピー", "クリップボードにコピーしました。")

    def copy_title_and_url(self):
        """
        配信タイトル + 改行 + 配信URL をコピー
        """
        title = self.var_preview_title.get().strip()
        url = self.var_preview_url.get().strip()
        if not title and not url:
            return
        if url:
            text = f"{title}\n{url}" if title else url
        else:
            text = title
        self.copy_to_clipboard(text)

    def copy_notice(self):
        text = self.txt_notice.get("1.0", tk.END).strip()
        if not text:
            return
        self.copy_to_clipboard(text)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
