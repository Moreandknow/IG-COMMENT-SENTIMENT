import time
import json
import random
import os
import re
import gspread
import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright
from oauth2client.service_account import ServiceAccountCredentials

load_dotenv()

# ============================================================
# ⚙️ KONFIGURASI
# ============================================================
GROQ_API_KEY    = os.getenv("GROQ_API_KEY")
SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/1gh3HTmkTJxM3V1her2p7Z0ykQUKB1saktxZ0HyeGQSc/edit?usp=sharing"
JSON_KEY_FILE   = "kunci.json"
CBN_USERNAME    = "di_cbn"

HEADER_ROW  = 11
COL_URL     = 8   # Kolom H
COL_NEGATIF = 11  # Kolom K
COL_POSITIF = 12  # Kolom L
COL_NETRAL  = 13  # Kolom M
COL_CBN     = 14  # Kolom N
COL_STATUS  = 15  # Kolom O

MAX_COMMENTS = 500
BATCH_SIZE   = 50

ROCKY_QUOTES = [
    "⏳ Rocky sedang menggunakan akal sehat level dewa...",
    "⏳ Rocky: 'Komentar adalah cermin peradaban internet!'",
    "⏳ Rocky membedah komentar dengan pisau epistemologi...",
    "⏳ Rocky: 'Ini bukan soal wifi, ini soal KEADILAN!'",
    "⏳ Rocky menyusup ke database IG tanpa ketahuan...",
]

# ============================================================
# 🧠 ANALISIS SENTIMEN (GROQ)
# ============================================================
def analyze_rocky(texts):
    if not texts:
        return []

    prompt = f"""Kamu analis sentimen komentar media sosial provider internet Indonesia.
Klasifikasikan setiap komentar. Jawab TEPAT {len(texts)} baris.
HANYA satu kata per nomor (POSITIF, NEGATIF, atau NETRAL), tanpa simbol apapun.

Label:
- POSITIF: pujian, internet lancar, senang, terima kasih, dukungan
- NEGATIF: keluhan, marah, internet mati/lemot, kasar, makian, mau ganti provider
- NETRAL: pertanyaan, info tidak relevan, giveaway, tag teman

Komentar:
"""
    for i, t in enumerate(texts):
        cleaned = t.replace('"', "'").replace('\n', ' ').strip()[:200]
        prompt += f"{i+1}. \"{cleaned}\"\n"

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type":  "application/json"
    }
    payload = {
        "model":       "llama-3.1-8b-instant",
        "messages":    [{"role": "user", "content": prompt}],
        "temperature": 0.1
    }

    try:
        res = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=30
        )
        res.raise_for_status()

        raw   = res.json()['choices'][0]['message']['content'].strip()
        clean = raw.replace("*", "").replace("_", "").replace("`", "")
        lines = [l.strip().upper() for l in clean.split("\n") if l.strip()]

        out = []
        for line in lines:
            if   "POSITIF"  in line: out.append("POSITIF")
            elif "NEGATIF"  in line: out.append("NEGATIF")
            else:                    out.append("NETRAL")

        while len(out) < len(texts): out.append("NETRAL")
        return out[:len(texts)]

    except Exception as e:
        print(f"❌ Error Groq: {e}")
        return ["NETRAL"] * len(texts)


# ============================================================
# 🕵️ ALGORITMA TRANSLASI & IN-BROWSER FETCH API
# ============================================================
def get_media_id(shortcode):
    alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
    media_id = 0
    for char in shortcode:
        media_id = (media_id * 64) + alphabet.index(char)
    return str(media_id)

def extract_shortcode(url):
    url = url.strip().rstrip('/') 
    m = re.search(r'/(?:p|reels?|tv)/([A-Za-z0-9_-]+)', url)
    return m.group(1) if m else None

def scrape_instagram_api(page, url, row):
    print(f"\n🎤 Rocky sidak Baris {row}: {url}")

    # Buka halaman pancingan
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    time.sleep(4)

    if ("login" in page.url.lower() or page.locator("input[name='username']").is_visible()):
        print("   ❌ Rocky tidak login! Jalankan rocky_login.py dulu.")
        return []

    shortcode = extract_shortcode(url)
    if not shortcode:
        print("   ❌ URL tidak mengandung shortcode valid!")
        return []

    media_id = get_media_id(shortcode)
    print("   💻 Mengeksekusi In-Browser API Fetcher (Anti-Block)...")

    # Injeksi Javascript ke dalam tab browser Playwright
    # Karena dijalanin di dalam browser, IG bakal ngira ini web aslinya!
    js_code = f"""
    async (mediaId) => {{
        const MAX_COMMENTS = {MAX_COMMENTS};
        let allComments = [];
        let seenIds = new Set();
        let nextMinId = "";
        let hasMore = true;
        
        // Ambil token dari brankas browser lu
        let csrf = document.cookie.split('; ').find(row => row.startsWith('csrftoken='))?.split('=')[1] || '';
        let appId = "936619743392459";
        
        async function fetchReplies(parentId) {{
            let maxId = "";
            let hasMoreReplies = true;
            while(hasMoreReplies && allComments.length < MAX_COMMENTS) {{
                let url = `/api/v1/media/${{mediaId}}/comments/${{parentId}}/child_comments/`;
                if(maxId) url += `?max_id=${{maxId}}`;
                
                let res = await fetch(url, {{
                    headers: {{ "x-ig-app-id": appId, "x-csrftoken": csrf, "x-requested-with": "XMLHttpRequest" }}
                }});
                if(!res.ok) break;
                
                try {{
                    let data = await res.json();
                    for(let c of (data.child_comments || [])) {{
                        let cid = String(c.pk);
                        let text = (c.text || "").trim();
                        let username = ((c.user && c.user.username) || "").toLowerCase();
                        if(text && !seenIds.has(cid)) {{
                            seenIds.add(cid);
                            allComments.push({{text, username}});
                        }}
                    }}
                    hasMoreReplies = data.has_more_head_child_comments && data.next_max_child_cursor;
                    maxId = data.next_max_child_cursor || "";
                    
                    // Jeda random 1 - 2 detik buat ngibulin security IG
                    await new Promise(r => setTimeout(r, Math.random() * 1000 + 1000));
                }} catch(e) {{ break; }}
            }}
        }}

        while(hasMore && allComments.length < MAX_COMMENTS) {{
            let url = `/api/v1/media/${{mediaId}}/comments/?can_support_threading=true`;
            if(nextMinId) url += `&min_id=${{nextMinId}}`;
            
            let res = await fetch(url, {{
                headers: {{ "x-ig-app-id": appId, "x-csrftoken": csrf, "x-requested-with": "XMLHttpRequest" }}
            }});
            
            if(!res.ok) return {{error: "HTTP " + res.status, data: allComments}};
            
            try {{
                let data = await res.json();
                for(let c of (data.comments || [])) {{
                    let cid = String(c.pk);
                    let text = (c.text || "").trim();
                    let username = ((c.user && c.user.username) || "").toLowerCase();
                    
                    if(text && !seenIds.has(cid)) {{
                        seenIds.add(cid);
                        allComments.push({{text, username}});
                    }}
                    
                    if(c.child_comment_count > 0) {{
                        await fetchReplies(cid);
                    }}
                }}
                hasMore = data.has_more_comments && data.next_min_id;
                nextMinId = data.next_min_id || "";
                
                // Jeda random 1.5 - 3 detik antar batch parent comment
                await new Promise(r => setTimeout(r, Math.random() * 1500 + 1500));
            }} catch(e) {{
                return {{error: "Not JSON", data: allComments}};
            }}
        }}
        return {{error: null, data: allComments}};
    }}
    """

    # Eksekusi JS di dalam tab Playwright
    result = page.evaluate(js_code, media_id)
    
    if result.get("error"):
        print(f"   ⚠️ API kepotong ({result['error']}), tapi tenang! Data yang udah tersedot bakal diselamatin.")
        
    final_comments = result.get("data", [])
    print(f"   🎯 Terekstrak {len(final_comments)} komentar & balasan!")
    
    return final_comments


# ============================================================
# 📝 TULIS KE SHEET
# ============================================================
def write_to_sheet(sheet, row, negatif, positif, netral, cbn, status):
    try:
        sheet.update(
            range_name=f"K{row}:O{row}",
            values=[[negatif, positif, netral, cbn, status]]
        )
    except Exception as e:
        print(f"❌ Gagal nulis ke sheet baris {row}: {e}")


# ============================================================
# 🚀 COMMAND CENTER ROCKY
# ============================================================
def main():
    print("=========================================")
    print("🎤 ROCKY GERUNG AUTOPILOT — ULTIMATE API EDITION")
    print("   'Bypass UI, tembak langsung database!'")
    print("=========================================")

    if not GROQ_API_KEY:
        print("❌ GROQ_API_KEY tidak ada di .env!")
        return

    print("\n⏳ Rocky menghubungi Google Sheets...")
    try:
        scope  = ["https://spreadsheets.google.com/feeds",
                  "https://www.googleapis.com/auth/drive"]
        creds  = ServiceAccountCredentials.from_json_keyfile_name(JSON_KEY_FILE, scope)
        client = gspread.authorize(creds)
        sheet  = client.open_by_url(SPREADSHEET_URL).sheet1
        print("✅ Google Sheets terhubung!")
    except Exception as e:
        print(f"❌ Gagal konek Sheets: {e}")
        return

    with sync_playwright() as p:
        print("\n⏳ Menyiapkan browser Rocky...")
        browser_ctx = p.chromium.launch_persistent_context(
            "./rocky_user_data",
            headless=False,
            slow_mo=300,
            args=["--disable-blink-features=AutomationControlled"]
        )

        page = browser_ctx.pages[0] if browser_ctx.pages else browser_ctx.new_page()
        page.set_extra_http_headers({
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        })

        print("\n⏳ Cek status login Instagram...")
        page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
        time.sleep(7)

        if "login" in page.url.lower() or page.locator("input[name='username']").is_visible():
            print("❌ Belum login! Jalankan dulu: python3 rocky_login.py")
            browser_ctx.close()
            return

        urls      = sheet.col_values(COL_URL)
        total_row = len(urls) - HEADER_ROW
        print(f"\n📋 Rocky menemukan {total_row} postingan yang perlu dikritisi!\n")

        processed = skipped = errors = 0

        for i in range(HEADER_ROW, len(urls)):
            row = i + 1
            url = urls[i].strip() if i < len(urls) else ""

            if not url or "http" not in url:
                continue

            status_now = sheet.cell(row, COL_STATUS).value or ""
            if "✅" in status_now:
                print(f"⏭️  Baris {row} sudah beres, skip!")
                skipped += 1
                continue

            print(f"\n{'='*50}")
            sheet.update_cell(row, COL_STATUS, random.choice(ROCKY_QUOTES))

            # EKSEKUSI JALUR BELAKANG
            raw_comments = scrape_instagram_api(page, url, row)

            if not raw_comments:
                write_to_sheet(sheet, row, 0, 0, 0, 0, "❌ 0 Komen (Atau Error API)")
                errors += 1
                continue

            cbn_comments = [c for c in raw_comments if CBN_USERNAME.lower() in c.get("username", "")]
            cbn_count = len(cbn_comments)
            
            netizen_texts = [
                c["text"].replace('\n', ' ').strip()
                for c in raw_comments
                if CBN_USERNAME.lower() not in c.get("username", "")
                and c.get("text", "").strip()
            ]

            print(f"📊 Total Akurat: {len(raw_comments)} | Dikirim ke Groq: {len(netizen_texts)} | CBN Reply: {cbn_count}")

            if len(netizen_texts) > MAX_COMMENTS:
                write_to_sheet(sheet, row, 0, 0, 0, cbn_count, f"❌ Skip ({len(netizen_texts)} komen netizen — melebihi limit!)")
                errors += 1
                continue

            if not netizen_texts:
                write_to_sheet(sheet, row, 0, 0, 0, cbn_count, "✅ OK (Hanya reply CBN)")
                processed += 1
                continue

            positif = negatif = netral = 0
            for b in range(0, len(netizen_texts), BATCH_SIZE):
                chunk   = netizen_texts[b:b + BATCH_SIZE]
                end_idx = min(b + BATCH_SIZE, len(netizen_texts))
                print(f"   🔍 Rocky analisis sentimen {b+1}–{end_idx}...")

                results = analyze_rocky(chunk)
                for s in results:
                    if   s == "POSITIF": positif += 1
                    elif s == "NEGATIF": negatif += 1
                    else:                netral  += 1

                if end_idx < len(netizen_texts):
                    time.sleep(3)

            total = len(raw_comments)
            write_to_sheet(sheet, row, negatif, positif, netral, cbn_count, f"✅ Selesai Dikritik ({total} komen)")
            print(f"✅ Baris {row} tuntas! 👍{positif}P / 👎{negatif}N / 😐{netral}Net / 🤖{cbn_count}CBN")
            processed += 1
            time.sleep(4)

        print(f"\n{'='*50}")
        print("🎤 Rocky menutup sidang:")
        print(f"   ✅ Berhasil : {processed} postingan")
        print(f"   ⏭️  Di-skip  : {skipped} postingan")
        print(f"   ❌ Error    : {errors} postingan")
        print("="*50)
        browser_ctx.close()

if __name__ == "__main__":
    main()