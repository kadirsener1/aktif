import asyncio
import base64
from datetime import datetime
from html import escape
import json
import os
import time
from urllib.parse import unquote
import aiohttp
from aiohttp import web

CONFIG_FILE = "channels.json"
# Render CPU ve GitHub API yükünü azaltmak için varsayılan önbellek 300 sn (5 dk)
CACHE_TTL_SEC = float(os.environ.get("CHANNEL_CACHE_TTL", "300.0"))

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
GITHUB_REPO = os.environ.get("GITHUB_REPO")
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "iptv123")

# RAM Önbellek Değişkenleri
_raw_channels = {}      # Panel ve kayıt işlemleri için ham sözlük
_fast_lookup = {}       # /play/ istekleri için önceden filtrelenmiş {kanal: [url1, url2]}
_cache_ts = 0.0
_github_etag = None
_http_session: aiohttp.ClientSession | None = None
_load_lock = asyncio.Lock()


def _build_fast_lookup(raw_data: dict) -> dict:
    """Yönlendirme anında CPU harcamamak için geçerli URL'leri önceden hazırlar."""
    lookup = {}
    for name, val in raw_data.items():
        if isinstance(val, dict):
            sources = val.get("linkler") or []
        elif isinstance(val, list):
            sources = val
        else:
            sources = []

        valid = [
            str(u).strip()
            for u in sources
            if u and str(u).strip().startswith(("http://", "https://"))
        ]
        if valid:
            lookup[name.strip().lower()] = valid
    return lookup


def _read_local_file() -> dict:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def _write_local_file(data: dict):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception:
        pass


async def get_channels_fast(force_refresh: bool = False) -> tuple[dict, dict]:
    """Önbellek geçerliyse disk veya ağa hiç dokunmadan doğrudan RAM'den döner."""
    global _raw_channels, _fast_lookup, _cache_ts, _github_etag

    now = time.time()
    if not force_refresh and _raw_channels and (now - _cache_ts) < CACHE_TTL_SEC:
        return _raw_channels, _fast_lookup

    async with _load_lock:
        # Kilit beklerken başka bir istek önbelleği yenilediyse tekrar işlem yapma
        now = time.time()
        if not force_refresh and _raw_channels and (now - _cache_ts) < CACHE_TTL_SEC:
            return _raw_channels, _fast_lookup

        local_channels = _raw_channels if _raw_channels else _read_local_file()
        updated = False

        if GITHUB_TOKEN and GITHUB_REPO and _http_session:
            url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{CONFIG_FILE}"
            headers = {
                "Authorization": f"Bearer {GITHUB_TOKEN}",
                "Accept": "application/vnd.github+json",
            }
            if _github_etag and not force_refresh:
                headers["If-None-Match"] = _github_etag

            try:
                async with _http_session.get(url, headers=headers) as res:
                    if res.status == 304:
                        # Dosya GitHub'da değişmemiş; indirme ve disk yazma yapılmaz
                        _cache_ts = now
                        if not _fast_lookup and local_channels:
                            _raw_channels = local_channels
                            _fast_lookup = _build_fast_lookup(local_channels)
                        return _raw_channels, _fast_lookup

                    if res.status == 200:
                        _github_etag = res.headers.get("ETag")
                        fd = await res.json()
                        if "content" in fd:
                            dc = base64.b64decode(fd["content"]).decode("utf-8")
                            gh_data = json.loads(dc)
                            if isinstance(gh_data, dict):
                                local_channels = {**local_channels, **gh_data}
                                updated = True
            except Exception as e:
                print(f"GitHub Load Error: {e}")

        if not _raw_channels or updated or force_refresh:
            _raw_channels = local_channels
            _fast_lookup = _build_fast_lookup(local_channels)
            if updated:
                _write_local_file(local_channels)

        _cache_ts = now
        return _raw_channels, _fast_lookup


async def save_and_push_channels(channels: dict):
    global _raw_channels, _fast_lookup, _cache_ts, _github_etag

    _write_local_file(channels)
    _raw_channels = channels
    _fast_lookup = _build_fast_lookup(channels)
    _cache_ts = time.time()

    if GITHUB_TOKEN and GITHUB_REPO and _http_session:
        url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{CONFIG_FILE}"
        headers = {
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
        }
        try:
            sha = None
            async with _http_session.get(url, headers=headers) as res:
                if res.status == 200:
                    data = await res.json()
                    sha = data.get("sha")

            cs = json.dumps(channels, ensure_ascii=False, indent=4)
            ce = base64.b64encode(cs.encode("utf-8")).decode("utf-8")
            payload = {
                "message": "channels.json güncellendi",
                "content": ce,
            }
            if sha:
                payload["sha"] = sha

            async with _http_session.put(url, headers=headers, json=payload) as put_res:
                if put_res.status in (200, 201):
                    _github_etag = put_res.headers.get("ETag")
                else:
                    txt = await put_res.text()
                    print(f"GitHub Push Error: {put_res.status} {txt[:200]}")
        except Exception as e:
            print(f"GitHub Sync Error: {e}")


def check_auth(request: web.Request) -> bool:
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
    async def wrapper(request: web.Request):
        if not check_auth(request):
            return web.Response(
                status=401,
                headers={"WWW-Authenticate": 'Basic realm="IPTV Admin Paneli"'},
                text="Yetkisiz erişim.",
            )
        return await handler(request)
    return wrapper


async def ping(request: web.Request):
    return web.Response(text="OK", status=200)


# ─────────────────────────────────────────────
# Ultra Hafif HTTP 302 Yönlendirme (Sıfır Akış Trafiği)
# ─────────────────────────────────────────────

async def handle_play(request: web.Request):
    channel_name = request.match_info.get("channel_name", "").strip().lower()
    _, fast_lookup = await get_channels_fast()

    valid_urls = fast_lookup.get(channel_name)
    if not valid_urls:
        return web.Response(text="Kanal bulunamadı veya aktif link yok.", status=404)

    idx_str = request.query.get("idx")
    if idx_str:
        try:
            target_url = valid_urls[int(idx_str) % len(valid_urls)]
        except ValueError:
            target_url = valid_urls[0]
    else:
        target_url = valid_urls[0]

    raise web.HTTPFound(
        location=target_url,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


async def handle_proxy_redirect(request: web.Request):
    target_url = unquote(request.query.get("u", "")).strip()
    if not target_url.startswith(("http://", "https://")):
        return web.Response(text="Geçersiz URL.", status=400)
    raise web.HTTPFound(
        location=target_url,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@basic_auth_required
async def admin_save(request: web.Request):
    data = await request.post()
    old_name = data.get("old_name", "").strip().lower()
    channel_name = data.get("channel_name", "").strip().lower()
    urls_raw = data.get("urls", "").strip()

    if channel_name and urls_raw:
        urls = [u.strip() for u in urls_raw.replace(",", "\n").split("\n") if u.strip()]
        raw_channels, _ = await get_channels_fast(force_refresh=True)
        channels = raw_channels.copy()

        if old_name and old_name != channel_name and old_name in channels:
            del channels[old_name]

        channels[channel_name] = {
            "linkler": urls,
            "son_guncelleme": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        await save_and_push_channels(channels)

    raise web.HTTPFound("/")


@basic_auth_required
async def admin_delete(request: web.Request):
    channel_name = request.match_info.get("channel_name", "").strip().lower()
    raw_channels, _ = await get_channels_fast(force_refresh=True)
    channels = raw_channels.copy()
    if channel_name in channels:
        del channels[channel_name]
        await save_and_push_channels(channels)

    raise web.HTTPFound("/")


@basic_auth_required
async def dashboard(request: web.Request):
    channels, _ = await get_channels_fast()

    # JS düzenleme fonksiyonu için sadeleştirilmiş harita
    edit_map = {}
    rows_html = ""
    for name, val in channels.items():
        if isinstance(val, dict):
            sources = val.get("linkler") or []
            updated_at = val.get("son_guncelleme", "-")
        elif isinstance(val, list):
            sources = val
            updated_at = "-"
        else:
            sources = []
            updated_at = "-"

        edit_map[name] = sources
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
                <small style="color:#94a3b8;">{len(sources)} kaynak | Son: {escape(str(updated_at))}</small>
            </td>
            <td>
                <button class="btn-warn" onclick='editChannel({safe_js})'>Düzenle</button>
                <a href="{escape(delete_link)}" class="btn-del" onclick="return confirm('Silinsin mi?')">Sil</a>
            </td>
        </tr>
        """

    channels_json_esc = json.dumps(edit_map, ensure_ascii=False)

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
                <input type="text" id="channel_name" name="channel_name" required placeholder="atv">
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


async def on_startup(app: web.Application):
    global _http_session
    timeout = aiohttp.ClientTimeout(total=10)
    _http_session = aiohttp.ClientSession(timeout=timeout)
    # Açılışta kanalları bir kez RAM'e yükle
    await get_channels_fast(force_refresh=True)


async def on_cleanup(app: web.Application):
    if _http_session:
        await _http_session.close()


def create_app():
    app = web.Application()
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    app.router.add_get("/ping", ping)
    app.router.add_get("/play/{channel_name}", handle_play)
    app.router.add_get("/proxy", handle_proxy_redirect)
    app.router.add_get("/", dashboard)
    app.router.add_post("/admin/save", admin_save)
    app.router.add_get("/admin/delete/{channel_name}", admin_delete)
    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    # access_log=None her yönlendirmede konsol/disk I/O harcamasını sıfırlar
    web.run_app(create_app(), host="0.0.0.0", port=port, access_log=None)
