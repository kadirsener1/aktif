import aiohttp
from aiohttp import web
import asyncio
import json
import os
import base64
import time
from html import escape
from urllib.parse import unquote

CONFIG_FILE = "channels.json"
CACHE_TTL_SEC = float(os.environ.get("CHANNEL_CACHE_TTL", "30.0"))

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
GITHUB_REPO = os.environ.get("GITHUB_REPO")
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "iptv123")

_cache_data = {}
_cache_ts = 0.0


def load_channels(force_refresh=False):
    global _cache_data, _cache_ts
    now = time.time()
    if not force_refresh and _cache_data and (now - _cache_ts) < CACHE_TTL_SEC:
        return _cache_data

    local_channels = {}
    github_channels = {}

    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    local_channels = data
        except Exception:
            pass

    if GITHUB_TOKEN and GITHUB_REPO:
        try:
            import requests
            url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{CONFIG_FILE}"
            headers = {
                "Authorization": f"Bearer {GITHUB_TOKEN}",
                "Accept": "application/vnd.github+json",
            }
            res = requests.get(url, headers=headers, timeout=5)
            if res.status_code == 200:
                fd = res.json()
                if "content" in fd:
                    dc = base64.b64decode(fd["content"]).decode("utf-8")
                    data = json.loads(dc)
                    if isinstance(data, dict):
                        github_channels = data
        except Exception as e:
            print(f"GitHub Load Error: {e}")

    merged = {**local_channels, **github_channels}
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=4)
    except Exception:
        pass

    _cache_data = merged
    _cache_ts = now
    return merged


def save_and_push_channels(channels):
    global _cache_data, _cache_ts
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(channels, f, ensure_ascii=False, indent=4)
    except Exception as e:
        print(f"Local Save Error: {e}")

    if GITHUB_TOKEN and GITHUB_REPO:
        try:
            import requests
            url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{CONFIG_FILE}"
            headers = {
                "Authorization": f"Bearer {GITHUB_TOKEN}",
                "Accept": "application/vnd.github+json",
            }
            res = requests.get(url, headers=headers, timeout=10)
            sha = res.json().get("sha") if res.status_code == 200 else None

            cs = json.dumps(channels, ensure_ascii=False, indent=4)
            ce = base64.b64encode(cs.encode("utf-8")).decode("utf-8")
            payload = {
                "message": "channels.json güncellendi",
                "content": ce,
            }
            if sha:
                payload["sha"] = sha

            put_res = requests.put(url, headers=headers, json=payload, timeout=15)
            if put_res.status_code not in (200, 201):
                print(f"GitHub Push Error: {put_res.status_code} {put_res.text[:200]}")
        except Exception as e:
            print(f"GitHub Sync Error: {e}")

    _cache_data = channels
    _cache_ts = time.time()


def check_auth(request):
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        return False
    try:
        auth_type, encoded = auth_header.split(None, 1)
        if auth_type.lower() == "basic":
            decoded = base64.b64decode(encoded).decode("utf-8")
            u, p = decoded.split(":", 1)
            return u == ADMIN_USER and p == ADMIN_PASS
    except Exception:
        pass
    return False


def basic_auth_required(handler):
    async def wrapper(request):
        if not check_auth(request):
            return web.Response(
                status=401,
                headers={"WWW-Authenticate": 'Basic realm="IPTV Admin Paneli"'},
                text="Yetkisiz erişim.",
            )
        return await handler(request)
    return wrapper


async def ping(request):
    return web.Response(text="OK", status=200)


# ─────────────────────────────────────────────
# Sadece HTTP 302 Yönlendirme (Akış Render'a girmez)
# ─────────────────────────────────────────────

async def handle_play(request):
    channel_name = request.match_info.get("channel_name", "").strip().lower()
    channels = load_channels()
    if channel_name not in channels:
        return web.Response(text="Kanal bulunamadı.", status=404)

    sources = channels.get(channel_name) or []
    # İsterseniz ?idx=1 gibi parametreyle yedek linke yönlendirebilirsiniz
    try:
        idx = int(request.query.get("idx", "0"))
    except ValueError:
        idx = 0

    valid_urls = [str(u).strip() for u in sources if u and str(u).strip().startswith(("http://", "https://"))]
    if not valid_urls:
        return web.Response(text="Geçerli yönlendirme URL'si yok.", status=503)

    target_url = valid_urls[idx % len(valid_urls)]
    raise web.HTTPFound(location=target_url, headers={
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    })


async def handle_proxy_redirect(request):
    target_url = unquote(request.query.get("u", "")).strip()
    if not target_url.startswith(("http://", "https://")):
        return web.Response(text="Geçersiz URL.", status=400)
    raise web.HTTPFound(location=target_url, headers={
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    })


@basic_auth_required
async def admin_save(request):
    data = await request.post()
    old_name = data.get("old_name", "").strip().lower()
    channel_name = data.get("channel_name", "").strip().lower()
    urls_raw = data.get("urls", "").strip()

    if channel_name and urls_raw:
        urls = [u.strip() for u in urls_raw.replace(",", "\n").split("\n") if u.strip()]
        channels = load_channels(force_refresh=True).copy()

        if old_name and old_name != channel_name and old_name in channels:
            del channels[old_name]

        channels[channel_name] = urls
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, save_and_push_channels, channels)

    raise web.HTTPFound("/")


@basic_auth_required
async def admin_delete(request):
    channel_name = request.match_info.get("channel_name", "").strip().lower()
    channels = load_channels(force_refresh=True).copy()
    if channel_name in channels:
        del channels[channel_name]
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, save_and_push_channels, channels)

    raise web.HTTPFound("/")


@basic_auth_required
async def dashboard(request):
    channels = load_channels()
    channels_json_esc = json.dumps(channels, ensure_ascii=False)

    rows_html = ""
    for name, sources in channels.items():
        safe_name = escape(name)
        safe_js = json.dumps(name)
        play_link = f"/play/{name}"
        delete_link = f"/admin/delete/{name}"
        rows_html += f"""
        <tr>
            <td><strong>{safe_name}</strong></td>
            <td><span class="badge">302 Yönlendirme</span></td>
            <td>
                <a href="{escape(play_link)}" target="_blank">{escape(play_link)}</a><br>
                <small style="color:#94a3b8;word-break:break-all;">{len(sources)} kaynak (varsayılan ilk linke 302)</small>
            </td>
            <td>
                <button class="btn-warn" onclick='editChannel({safe_js})'>Düzenle</button>
                <a href="{escape(delete_link)}" class="btn-del" onclick="return confirm('Silinsin mi?')">Sil</a>
            </td>
        </tr>
        """

    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <title>IPTV 302 Yönlendirme Paneli</title>
    <style>
        body {{ font-family: sans-serif; background: #0f172a; color: #f8fafc; margin: 0; padding: 20px; }}
        .container {{ max-width: 1100px; margin: 0 auto; }}
        .card {{ background: #1e293b; padding: 20px; border-radius: 8px; margin-bottom: 20px; }}
        input, textarea {{ width: 100%; padding: 10px; margin: 6px 0 12px; background: #0f172a; border: 1px solid #334155; color: #fff; border-radius: 4px; box-sizing: border-box; }}
        button {{ background: #0284c7; color: #fff; border: none; padding: 10px 18px; border-radius: 6px; cursor: pointer; }}
        .btn-warn {{ background: #d97706; padding: 6px 12px; font-size: 12px; margin-right: 6px; }}
        .btn-del {{ background: #dc2626; color: #fff; padding: 6px 12px; font-size: 12px; border-radius: 6px; text-decoration: none; }}
        table {{ width: 100%; border-collapse: collapse; }}
        th, td {{ padding: 12px; text-align: left; border-bottom: 1px solid #334155; }}
        th {{ background: #0f172a; color: #38bdf8; }}
        .badge {{ background: #065f46; color: #6ee7b7; padding: 3px 8px; border-radius: 4px; font-size: 12px; }}
        a {{ color: #38bdf8; }}
    </style>
    <script>
        const allChannels = {channels_json_esc};
        function editChannel(name) {{
            const urls = allChannels[name];
            if (urls) {{
                document.getElementById('old_name').value = name;
                document.getElementById('channel_name').value = name;
                document.getElementById('urls').value = urls.join('\\n');
                document.getElementById('cancel-btn').style.display = 'inline-block';
                window.scrollTo({{ top: 0, behavior: 'smooth' }});
            }}
        }}
        function resetForm() {{
            document.getElementById('old_name').value = '';
            document.getElementById('channel_name').value = '';
            document.getElementById('urls').value = '';
            document.getElementById('cancel-btn').style.display = 'none';
        }}
    </script>
</head>
<body>
    <div class="container">
        <h2>IPTV 302 Yönlendirme Paneli</h2>
        <div class="card">
            <form action="/admin/save" method="POST">
                <input type="hidden" id="old_name" name="old_name" value="">
                <label>Kanal Adı:</label>
                <input type="text" id="channel_name" name="channel_name" required placeholder="sportv">
                <label>Hedef M3U8 Linkleri (İlk geçerli linke 302 yönlendirilir):</label>
                <textarea id="urls" name="urls" rows="3" required placeholder="https://ornek.com/yayin.m3u8"></textarea>
                <button type="submit">Kaydet</button>
                <button type="button" id="cancel-btn" style="display:none;background:#475569;" onclick="resetForm()">İptal</button>
            </form>
        </div>
        <div class="card">
            <table>
                <thead><tr><th>Kanal</th><th>Mod</th><th>Link</th><th>İşlem</th></tr></thead>
                <tbody>{rows_html}</tbody>
            </table>
        </div>
    </div>
</body>
</html>"""
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


def create_app():
    app = web.Application()
    app.router.add_get("/ping", ping)
    app.router.add_get("/play/{channel_name}", handle_play)
    app.router.add_get("/proxy", handle_proxy_redirect)
    app.router.add_get("/", dashboard)
    app.router.add_post("/admin/save", admin_save)
    app.router.add_get("/admin/delete/{channel_name}", admin_delete)
    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    web.run_app(create_app(), host="0.0.0.0", port=port)
