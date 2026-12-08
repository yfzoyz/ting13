#!/usr/bin/env python3
"""Probe ting13 front-end play API request shape. Logs structure only:
parameter names, value lengths/charsets, header names. No credentials,
cookies, tokens or full audio URLs are printed (public repo, public logs).
No audio is downloaded.
"""
import asyncio
import http.cookiejar
import json
import os
import random
import re
import urllib.parse
import urllib.request

from playwright.async_api import async_playwright

BASE = "https://www.ting13.cc"
PLAY_URL = os.environ.get("PLAY_URL", f"{BASE}/play/19353_1_77737.html")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36")


def describe(v):
    """Value shape without the value (short public numeric ids shown)."""
    s = str(v)
    if re.fullmatch(r"\d{1,7}", s):
        return f"num={s}"
    if re.fullmatch(r"\d+", s):
        return f"digits len={len(s)} head={s[:4]}"
    if re.fullmatch(r"[0-9a-fA-F]+", s):
        return f"hex len={len(s)}"
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", s):
        return f"token-charset len={len(s)}"
    return f"len={len(s)}"


def describe_params(pairs, label):
    print(f"  {label} params ({len(pairs)}):")
    for k, v in pairs:
        print(f"    {k}: {describe(v)}")


async def login(page):
    raw = os.environ.get("TING13", "")
    if "-----" not in raw:
        print("login: TING13 secret missing/malformed, probing unauthenticated")
        return False
    username, password = raw.split("-----", 1)
    await page.goto(f"{BASE}/user/public/login.html",
                    wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_selector("#slider", state="visible", timeout=15000)
    await page.fill('input[name="username"]', username)
    await page.fill('input[name="password"]', password)
    box = await page.evaluate("""() => {
        const s = document.getElementById('slider');
        const c = s.parentElement;
        const sr = s.getBoundingClientRect(), cr = c.getBoundingClientRect();
        return {sx: sr.x + sr.width / 2, sy: sr.y + sr.height / 2,
                tx: cr.x + cr.width - sr.width / 2};
    }""")
    await page.mouse.move(box["sx"], box["sy"])
    await page.mouse.down()
    steps = 25
    for i in range(1, steps + 1):
        x = box["sx"] + (box["tx"] - box["sx"]) * i / steps
        await page.mouse.move(x, box["sy"])
        await asyncio.sleep(0.03)
    await page.mouse.up()
    try:
        await page.wait_for_url("**/user/index/index.html", timeout=20000)
        print("login: ok")
        return True
    except Exception:
        print(f"login: not confirmed, at {urllib.parse.urlparse(page.url).path}")
        return False


async def main():
    captured = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-http2", "--disable-gpu"])
        context = await browser.new_context(
            user_agent=UA, viewport={"width": 1280, "height": 720})
        page = await context.new_page()

        def on_request(req):
            if "/api/" in req.url:
                captured.append(("request", req))

        async def on_response(resp):
            if "/api/mapi/play" in resp.url:
                body = None
                try:
                    body = await resp.json()
                except Exception:
                    pass
                captured.append(("play-response", resp.status, body))

        page.on("request", on_request)
        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        await login(page)
        captured.clear()
        print(f"play page: {urllib.parse.urlparse(PLAY_URL).path}")
        await page.goto(PLAY_URL, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(6)
        # trigger play if autoplay did not fire the request
        if not any(c[0] == "play-response" for c in captured):
            await page.evaluate("""() => {
                document.querySelectorAll('.play-btn, #playButton, .audio-play')
                    .forEach(b => b.click());
                const a = document.querySelector('audio');
                if (a) a.play().catch(() => {});
            }""")
            await asyncio.sleep(6)

        metas = await page.evaluate("""() => Array.from(document.querySelectorAll('meta'))
            .map(m => ({name: m.getAttribute('name') || m.getAttribute('property') || '',
                        content: m.getAttribute('content') || ''}))""")
        print("metas:")
        for m in metas:
            if m["name"]:
                print(f"  meta {m['name']}: {describe(m['content']) if m['content'] else '(empty)'}")
        # match captured param/header values against meta contents (names only)
        reqs = [c[1] for c in captured if c[0] == "request"
                and "/api/mapi/play" in c[1].url]
        if reqs:
            req = reqs[0]
            form = dict(urllib.parse.parse_qsl(req.post_data or ""))
            headers = await req.all_headers()
            for label, val in list(form.items()) + \
                    [(h, headers[h]) for h in ("sc", "sp") if h in headers]:
                print(f"  {label}: {describe(val)}")
                for m in metas:
                    if m["content"] and m["content"] == val:
                        print(f"    == meta {m['name']} content")
                    if m["content"] and len(val) == 3 * len(m["content"]):
                        print(f"    len == 3x meta {m['name']} content len")
        scripts = await page.evaluate(
            "() => Array.from(document.scripts).map(s => s.src || '(inline)')")
        print("scripts:")
        for s in scripts:
            print(f"  {s}")
        inline = await page.evaluate("""() => Array.from(document.scripts)
            .filter(s => !s.src).map(s => s.textContent)""")
        for text in inline:
            for line in text.splitlines():
                if re.search(r"mapi|ajax|fetch\(|XMLHttpRequest|\$\.(post|get)", line):
                    clean = re.sub(r"(['\"])[^'\"]{24,}?\1", r"\1<redacted>\1", line.strip())
                    print(f"inline: {clean[:300]}")
        resources = await page.evaluate(
            "() => performance.getEntriesByType('resource').map(r => r.name)")
        print("api resources:")
        for r in resources:
            if "/api/" in r:
                u = urllib.parse.urlparse(r)
                print(f"  {u.path} query_keys={[k for k, _ in urllib.parse.parse_qsl(u.query)]}")

        for item in captured:
            if item[0] == "request":
                req = item[1]
                u = urllib.parse.urlparse(req.url)
                print(f"REQUEST {req.method} {u.path}")
                describe_params(urllib.parse.parse_qsl(u.query), "query")
                post = req.post_data
                if post:
                    ctype = (await req.all_headers()).get("content-type", "")
                    print(f"  content-type: {ctype}")
                    try:
                        data = json.loads(post)
                        if isinstance(data, dict):
                            describe_params(list(data.items()), "json body")
                        else:
                            print(f"  json body type={type(data).__name__}")
                    except Exception:
                        describe_params(urllib.parse.parse_qsl(post), "form body")
                headers = await req.all_headers()
                print(f"  header names: {sorted(headers)}")
                for h in ("referer", "x-requested-with", "origin"):
                    if h in headers:
                        v = headers[h]
                        if h == "referer":
                            v = urllib.parse.urlparse(v).path
                        print(f"  {h}: {v}")
                if "cookie" in headers:
                    names = [c.split("=")[0].strip()
                             for c in headers["cookie"].split(";")]
                    print(f"  cookie names: {names}")
            else:
                _, http_status, body = item
                print(f"PLAY RESPONSE http={http_status}")
                if isinstance(body, dict):
                    print(f"  keys: {sorted(body)}")
                    for k in ("status", "msg", "megx"):
                        if k in body:
                            print(f"  {k}: {body[k]}")
                    for k in ("url", "ourl", "nextid", "name"):
                        if k in body:
                            v = str(body[k])
                            if v.startswith("http"):
                                u = urllib.parse.urlparse(v)
                                segs = [len(s) for s in u.path.split("/") if s]
                                print(f"  {k}: host={u.netloc} ext={u.path.rsplit('.',1)[-1]}"
                                      f" seg_lens={segs} query={bool(u.query)}")
                            else:
                                print(f"  {k}: {describe(v) if v else '(empty)'}")
        # ── v3: export dencode alphabet mapping + verify direct POST ──
        mapping = await page.evaluate("""() => {
            if (typeof dencode !== 'function') return null;
            const chars = '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ';
            let out = '';
            for (const c of chars) out += dencode(c)[1];
            return out;
        }""")
        print(f"dencode mapping for 0-9a-zA-Z: {mapping}")
        if mapping:
            shift = {c: mapping[i] for i, c in enumerate(
                "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")}
            alphabet = sorted(set(mapping))
            print(f"alphabet size={len(alphabet)} chars={''.join(alphabet)}")
            reqs = [c[1] for c in captured if c[0] == "request"
                    and "/api/mapi/play" in c[1].url]
            meta_c = next((m["content"] for m in metas if m["name"] == "_c"), "")
            if reqs and meta_c:
                captured_sp = (await reqs[0].all_headers()).get("sp", "")
                core = "".join(shift[c] for c in meta_c)
                print(f"sp core match captured: {core == captured_sp[1::3]}")
            # direct (no browser) GET play page -> metas -> POST play
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(jar))
            req = urllib.request.Request(PLAY_URL, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "zh-CN,zh;q=0.9"})
            with opener.open(req, timeout=30) as resp:
                html = resp.read().decode("utf-8", "replace")
                print(f"direct GET http={resp.status} final_path="
                      f"{urllib.parse.urlparse(resp.geturl()).path} len={len(html)}"
                      f" has__b={'_b' in html} has_meta={'<meta' in html}"
                      f" cf={'cloudflare' in html.lower()}"
                      f" login={'login' in html.lower()}")
            found = {}
            for name in ("_b", "_p", "_d", "_c"):
                m = re.search(
                    rf'<meta[^>]+name=["\']{name}["\'][^>]+content=["\']([^"\']*)["\']'
                    rf'|<meta[^>]+content=["\']([^"\']*)["\'][^>]+name=["\']{name}["\']',
                    html)
                found[name] = (m.group(1) or m.group(2)) if m else ""
            print("direct metas found:", {k: bool(v) for k, v in found.items()})
            if not all(found.values()):
                for tag in re.findall(r"<meta[^>]*>", html)[:40]:
                    masked = re.sub(r'content=(["\'])(.*?)\1',
                                    lambda m: f'content={m.group(1)}<len{len(m.group(2))}>{m.group(1)}',
                                    tag)
                    print("meta tag:", masked[:160])
            if all(found.values()):
                pad = "".join(alphabet)
                sp = "".join(random.choice(pad) + shift[c] + random.choice(pad)
                             for c in found["_c"])
                data = urllib.parse.urlencode(
                    {"nid": found["_b"], "cid": found["_p"],
                     "sort": found["_d"]}).encode()
                req = urllib.request.Request(
                    f"{BASE}/api/mapi/play", data=data, method="POST",
                    headers={"User-Agent": UA, "Referer": PLAY_URL,
                             "Origin": BASE, "X-Requested-With": "XMLHttpRequest",
                             "sc": found["_c"], "sp": sp,
                             "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
                try:
                    with opener.open(req, timeout=30) as resp:
                        body = json.loads(resp.read().decode("utf-8", "replace"))
                        print(f"direct POST http={resp.status} keys={sorted(body)}"
                              f" status={body.get('status')} msg={body.get('msg')}")
                        u = urllib.parse.urlparse(str(body.get("url", "")))
                        print(f"direct url host={u.netloc} query={bool(u.query)}")
                except Exception as e:
                    print(f"direct POST error: {type(e).__name__} {e}")
        await browser.close()
    print("probe done")


if __name__ == "__main__":
    asyncio.run(main())
