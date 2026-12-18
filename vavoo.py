import json
import os
import re
import time
from playwright.sync_api import sync_playwright


def dosya_adi_temizle(ad):
    temiz = re.sub(r'[\\/:*?"<>|]+', "_", ad).strip("._ ")
    return temiz or "yayin"


def yayin_yakala_ve_kaydet(
    hedefler,
    cikti_klasoru="vavoo",
    maks_bekleme_suresi=15,
    bulundugunda_erken_cik=True,
    ek_bekleme_suresi=0.8,
):
    os.makedirs(cikti_klasoru, exist_ok=True)
    engellenecek_kaynaklar = {"image", "media", "font", "stylesheet"}
    tum_kanallar = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
            ],
        )

        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 720},
        )

        def rota_filtrele(route):
            if route.request.resource_type in engellenecek_kaynaklar:
                route.abort()
            else:
                route.continue_()

        context.route("**/*", rota_filtrele)

        for idx, kayit in enumerate(hedefler, 1):
            yayin_adi = kayit.get("ad") or f"Yayin {idx}"
            hedef_url = kayit["url"]
            bulunan_yayinlar = []
            gorulen_linkler = set()

            def response_dinle(response):
                url = response.url
                medya_kaliplari = [".m3u8", ".mpd", "m3u8", "chunklist"]

                if any(kalip in url for kalip in medya_kaliplari):
                    if not url.endswith(".ts") and url not in gorulen_linkler:
                        gorulen_linkler.add(url)
                        bulunan_yayinlar.append(url)
                        print(f"[+] ({yayin_adi}) Akış Tespit Edildi: {url}")

            page = context.new_page()
            page.set_default_timeout(15000)
            page.on("response", response_dinle)

            baslangic = time.time()
            try:
                print(f"[*] ({idx}/{len(hedefler)}) '{yayin_adi}' için bağlanılıyor: {hedef_url}")
                page.goto(hedef_url, timeout=20000, wait_until="domcontentloaded")
                print(f"[*] Ağ trafiği dinleniyor (en fazla {maks_bekleme_suresi} saniye)...")

                while (time.time() - baslangic) < maks_bekleme_suresi:
                    if bulundugunda_erken_cik and bulunan_yayinlar:
                        if ek_bekleme_suresi > 0:
                            page.wait_for_timeout(int(ek_bekleme_suresi * 1000))
                        break
                    page.wait_for_timeout(250)
            except Exception as e:
                print(f"[!] '{yayin_adi}' sırasında hata oluştu: {e}")
            finally:
                page.close()

            if bulunan_yayinlar:
                temiz_ad = dosya_adi_temizle(yayin_adi)
                tum_kanallar[temiz_ad] = bulunan_yayinlar

                for akis_no, link in enumerate(bulunan_yayinlar, 1):
                    # Birden fazla akış yakalanırsa çakışmaması için numaralandırılır
                    ek = "" if len(bulunan_yayinlar) == 1 else f"_{akis_no}"
                    dosya_yolu = os.path.join(cikti_klasoru, f"{temiz_ad}{ek}.m3u8")

                    with open(dosya_yolu, "w", encoding="utf-8") as f:
                        f.write("#EXTM3U\n")
                        f.write("#EXT-X-VERSION:3\n")
                        f.write("#EXT-X-STREAM-INF:BANDWIDTH=8000000\n")
                        f.write(f"{link}\n")

                    print(f"[✓] Kaydedildi ({time.time() - baslangic:.1f}s): {dosya_yolu}")
            else:
                print(f"[-] '{yayin_adi}' için akış bağlantısı bulunamadı, dosya oluşturulmadı.")

        browser.close()

    json_dosya_yolu = os.path.join(cikti_klasoru, "channels.json")
    with open(json_dosya_yolu, "w", encoding="utf-8") as jf:
        json.dump(tum_kanallar, jf, ensure_ascii=False, indent=4)
    print(f"\n[✓] Tüm bulunan kanallar JSON olarak kaydedildi: {json_dosya_yolu}")


if __name__ == "__main__":
    HEDEFLER = [
        {"ad": "beingurme", "url": "https://vavoo1.magnitude.workers.dev/play/gurme"},
        {"ad": "beiniz", "url": "https://vavoo1.magnitude.workers.dev/play/beiniz"},
        {"ad": "atv", "url": "https://vavoo1.magnitude.workers.dev/play/atv"},
        {"ad": "atv2", "url": "https://vavoo1.magnitude.workers.dev/play/atv2"},
        {"ad": "now", "url": "https://vavoo1.magnitude.workers.dev/play/now"},
        {"ad": "now2", "url": "https://vavoo1.magnitude.workers.dev/play/now2"},
        {"ad": "cnn", "url": "https://vavoo1.magnitude.workers.dev/play/cnn"},
        {"ad": "szc", "url": "https://vavoo1.magnitude.workers.dev/play/szc"},
        {"ad": "akit", "url": "https://vavoo1.magnitude.workers.dev/play/akit"},
        {"ad": "discovery", "url": "https://vavoo1.magnitude.workers.dev/play/discovery"},
        {"ad": "id", "url": "https://vavoo1.magnitude.workers.dev/play/id"},
        {"ad": "natgeo", "url": "https://vavoo1.magnitude.workers.dev/play/natgeo"},
        {"ad": "natgeowild", "url": "https://vavoo1.magnitude.workers.dev/play/natgeowild"},
        {"ad": "lovenature", "url": "https://vavoo1.magnitude.workers.dev/play/lovenature"},
        {"ad": "bbcearth", "url": "https://vavoo1.magnitude.workers.dev/play/bbcearth"},
        {"ad": "viasathistory", "url": "https://vavoo1.magnitude.workers.dev/play/viasathistory"},
        {"ad": "specialboxbelgesel", "url": "https://vavoo1.magnitude.workers.dev/play/specialboxbelgesel"},
        {"ad": "tarihtv", "url": "https://vavoo1.magnitude.workers.dev/play/tarihtv"},
        {"ad": "yabantv", "url": "https://vavoo1.magnitude.workers.dev/play/yabantv"},
        {"ad": "koytv", "url": "https://vavoo1.magnitude.workers.dev/play/koytv"},
        {"ad": "ssport1", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1"},
        {"ad": "ssport1y0", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1y0"},
        {"ad": "ssport1y1", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1y1"},
        {"ad": "ssport1y2", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1y2"},
        {"ad": "ssport1y3", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1y3"},
        {"ad": "ssport1y4", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1y4"},
        {"ad": "ssport1y5", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1y5"},
        {"ad": "ssport1y6", "url": "https://vavoo1.magnitude.workers.dev/play/ssport1y6"},
        {"ad": "ssport2", "url": "https://vavoo1.magnitude.workers.dev/play/ssport2"},
        {"ad": "eurosport1", "url": "https://vavoo1.magnitude.workers.dev/play/eurosport1"},
        {"ad": "eurosport2", "url": "https://vavoo1.magnitude.workers.dev/play/eurosport2"},
        {"ad": "anigo", "url": "https://vavoo1.magnitude.workers.dev/play/anigo"},
        {"ad": "beinsport1sd", "url": "https://vavoo1.magnitude.workers.dev/play/beinsport1sd"},
        {"ad": "bein1feed720p", "url": "https://vavoo1.magnitude.workers.dev/play/bein1feed720p"},
        {"ad": "bein1sd360p", "url": "https://vavoo1.magnitude.workers.dev/play/bein1sd360p"},
        {"ad": "beinsports1", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1"},
        {"ad": "beinsports1720p", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1720p"},
        {"ad": "beinsports1720pfeed", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1720pfeed"},
        {"ad": "beinsports1liveduringeventsonly", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1liveduringeventsonly"},
        {"ad": "beinsports1plus", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1plus"},
        {"ad": "beinsports150fps", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports150fps"},
        {"ad": "beinsports1feed", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1feed"},
        {"ad": "beinsports1h265", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1h265"},
        {"ad": "beinsports1hdturkey", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports1hdturkey"},
        {"ad": "beinsports720pfeed", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports720pfeed"},
        {"ad": "beinsports8kfeed", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports8kfeed"},
        {"ad": "beinsportsfeedozelfeedyayin", "url": "https://vavoo1.magnitude.workers.dev/play/beinsportsfeedozelfeedyayin"},
        {"ad": "beinsports4kfeedkutu", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports4kfeedkutu"},
        {"ad": "beinsports4kfeeduydu", "url": "https://vavoo1.magnitude.workers.dev/play/beinsports4kfeeduydu"},
        {"ad": "davinci", "url": "https://vavoo1.magnitude.workers.dev/play/davinci"},
        {"ad": "smartcocuk", "url": "https://vavoo1.magnitude.workers.dev/play/smartcocuk"},
        {"ad": "redboxani1", "url": "https://vavoo1.magnitude.workers.dev/play/redboxani1"},
        {"ad": "fffff", "url": "cccccc"},
    ]
    yayin_yakala_ve_kaydet(
        HEDEFLER,
        cikti_klasoru="vavoo",
        maks_bekleme_suresi=15,
        bulundugunda_erken_cik=True,
        ek_bekleme_suresi=0.8,
    )
