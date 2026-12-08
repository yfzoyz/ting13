/**
 * ting13 播放解析 Worker（GD 式：签名只在服务端，前端只调自己的 API）
 * GET /?bookId=19353&episode=720   Header: X-Api-Key: <env.API_KEY>
 * → { url } / { error, upstreamStatus }
 * 可选 env：API_KEY（必填）、TING13_COOKIE（VIP 集）
 */
const BASE = "https://www.ting13.cc";
const UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
const PAGE_SIZE = 60;

// dencode 映射：输入 0-9a-zA-Z → 输出（探针 v7 导出，sp 核心已与浏览器抓包逐字核对）
const DENCODE_SRC = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";
const DENCODE_MAP = "kaFVo5XBpDQLhcxb8U6SKiNMyrdtIlPF14gGO91s3EHJmfTvuYzwZ2eA0qW7Cj";
const DENCODE_PAD = [...new Set(DENCODE_MAP)].join("");

function dencode(input) {
  let out = "";
  for (const c of input) {
    const i = DENCODE_SRC.indexOf(c);
    const core = i >= 0 ? DENCODE_MAP[i] : c;
    out +=
      DENCODE_PAD[(Math.random() * DENCODE_PAD.length) | 0] +
      core +
      DENCODE_PAD[(Math.random() * DENCODE_PAD.length) | 0];
  }
  return out;
}


export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!env.API_KEY || request.headers.get("X-Api-Key") !== env.API_KEY) {
      return json({ error: "Unauthorized" }, 401);
    }
    const bookId = parseInt(url.searchParams.get("bookId"), 10);
    const episode = parseInt(url.searchParams.get("episode"), 10);
    if (!bookId || !Number.isInteger(episode) || episode < 1) {
      return json({ error: "bookId/episode 参数错误" }, 400);
    }
    try {
      const playPath = await resolvePlayPath({ bookId }, episode, env);
      if (!playPath) return json({ error: "该集目录中不存在" }, 404);
      const audioUrl = await resolveAudioUrl(playPath, env);
      return json({ url: audioUrl }, 200);
    } catch (err) {
      return json(
        { error: err.message, upstreamStatus: err.upstreamStatus ?? null },
        err.httpStatus ?? 502
      );
    }
  },
};

function json(body, status) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
  });
}

async function resolvePlayPath(book, episode, env) {
  const dirUrl = await resolveDirUrl(book, env);
  const page = Math.ceil(episode / PAGE_SIZE);
  const items = await fetchDirPage(dirUrl, page, env);
  const idx = (episode - 1) % PAGE_SIZE;
  const item = items[idx];
  if (!item) return null;
  // 标题带「第N集」时校验位置，防目录顺序变化错位
  const m = item.title.match(/第(\d+)集/);
  if (m && parseInt(m[1], 10) !== episode) {
    const hit = items.find((it) => {
      const mm = it.title.match(/第(\d+)集/);
      return mm && parseInt(mm[1], 10) === episode;
    });
    return hit ? hit.path : null;
  }
  return item.path;
}

async function resolveDirUrl(book, env) {
  const cacheKey = `https://cache.local/ting13-dir/${book.bookId}`;
  const cached = await cacheGet(cacheKey);
  if (cached) return cached;
  const html = await fetchText(
    `${BASE}/youshengxiaoshuo/${book.bookId}/`,
    env
  );
  const m = html.match(/\/tingdirs\/[A-Za-z0-9]+\/[A-Za-z0-9]+\.html/);
  if (!m) throw upstreamError("小说页未找到目录链接", null, 502);
  const dirUrl = BASE + m[0];
  await cachePut(cacheKey, dirUrl, 3600);
  return dirUrl;
}

async function fetchDirPage(dirUrl, page, env) {
  const cacheKey = `https://cache.local/ting13-dirpage/${encodeURIComponent(dirUrl)}?page=${page}`;
  const cached = await cacheGet(cacheKey);
  if (cached) return JSON.parse(cached);
  const html = await fetchText(`${dirUrl}?page=${page}&sort=asc`, env);
  const items = [];
  const re = /<a\b([^>]*)>([^<]*)</g;
  let m;
  while ((m = re.exec(html)) !== null) {
    const href = m[1].match(/href=["'](\/play\/\d+_\d+_\d+\.html)["']/);
    if (!href) continue;
    const title = m[1].match(/title=["']([^"']*)["']/);
    items.push({ path: href[1], title: (title ? title[1] : m[2] || "").trim() });
  }
  // 目录页可能重复出现同一链接（选集区等），按 path 去重保序
  const seen = new Set();
  const uniq = items.filter((it) =>
    seen.has(it.path) ? false : (seen.add(it.path), true)
  );
  if (!uniq.length) throw upstreamError("目录页解析为空", null, 502);
  await cachePut(cacheKey, JSON.stringify(uniq), 86400);
  return uniq;
}

// ─── 播放解析：播放页 metas → POST play ──────────────────────────────────────
async function resolveAudioUrl(playPath, env) {
  const playUrl = BASE + playPath;
  const html = await fetchText(playUrl, env);
  const meta = {};
  for (const name of ["_b", "_p", "_d", "_c"]) {
    // 注意：meta 属性间无空格，形如 <meta name="_b"content="..."/>
    const m = html.match(
      new RegExp(`<meta[^>]+name=["']${name}["'][^>]*content=["']([^"']*)["']`)
    );
    meta[name] = m ? m[1] : "";
  }
  if (!meta._b || !meta._p || !meta._d || !meta._c) {
    throw upstreamError("播放页 metas 缺失（集可能已删除）", null, 404);
  }

  const resp = await fetch(`${BASE}/api/mapi/play`, {
    method: "POST",
    headers: {
      "User-Agent": UA,
      Referer: playUrl,
      Origin: BASE,
      "X-Requested-With": "XMLHttpRequest",
      "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
      sc: meta._c,
      sp: dencode(meta._c),
      ...(env.TING13_COOKIE ? { Cookie: env.TING13_COOKIE } : {}),
    },
    body: new URLSearchParams({
      nid: meta._b,
      cid: meta._p,
      sort: meta._d,
    }).toString(),
  });
  const data = await resp.json().catch(() => null);
  if (!data) throw upstreamError(`play 接口非 JSON (${resp.status})`, null, 502);
  if (data.status === 200 && data.url) return data.url;
  if (data.status === 305) {
    throw upstreamError("上游限流，稍后再试", 305, 429);
  }
  if (data.status === 406) {
    throw upstreamError("该集为 VIP 专享，当前账号无法播放", 406, 403);
  }
  throw upstreamError(
    `上游拒绝播放 (status=${data.status}${data.msg ? " " + String(data.msg).replace(/<[^>]*>/g, " ").trim() : ""})`,
    data.status ?? null,
    502
  );
}

async function fetchText(target, env) {
  const resp = await fetch(target, {
    headers: {
      "User-Agent": UA,
      Accept: "text/html,application/xhtml+xml",
      "Accept-Language": "zh-CN,zh;q=0.9",
      ...(env.TING13_COOKIE ? { Cookie: env.TING13_COOKIE } : {}),
    },
  });
  if (!resp.ok) {
    throw upstreamError(`上游页面 ${resp.status}`, resp.status, 502);
  }
  return resp.text();
}

function upstreamError(message, upstreamStatus, httpStatus) {
  const err = new Error(message);
  err.upstreamStatus = upstreamStatus;
  err.httpStatus = httpStatus;
  return err;
}

// ─── CF Cache（目录/令牌缓存，减少上游请求与限流）────────────────────────────
async function cacheGet(key) {
  try {
    const hit = await caches.default.match(new Request(key));
    return hit ? await hit.text() : null;
  } catch {
    return null;
  }
}
async function cachePut(key, value, ttlSeconds) {
  try {
    await caches.default.put(
      new Request(key),
      new Response(value, {
        headers: { "Cache-Control": `public, max-age=${ttlSeconds}` },
      })
    );
  } catch {
    /* 缓存失败不影响播放 */
  }
}

