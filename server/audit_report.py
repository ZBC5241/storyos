#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""【18号 2026-11-13】「谁来过」清单页生成器

两个数据来源严格分开，不混着冒充：
  A. server.log —— 旧版「联网登录」时期的服务端登录记录（看板 10-23 ~ 11-12 21:44，会员系统同期）
  B. audit.log  —— 新版「本地登录 + 顺手留痕」，每条带浏览器端事件真实发生时刻 at

铁律：断网补报时行首时间是「收到时刻」，绝不拿它冒充登录时刻；
页面显式列出覆盖不到的空档期，不拿本页生成时间冒充数据采集时刻。
"""
import os
import re
import json
import time
import threading
from urllib.parse import unquote
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
SERVER_LOG = os.path.join(BASE, 'logs', 'server.log')
AUDIT_LOG = os.path.join(BASE, 'logs', 'audit.log')
OUT = '/Users/mac/WorkBuddy/2026-09-24-20-39-28/登录记录-最新版.html'
# 【18号 2026-11-13 17:30】上网地址 -> 归属地缓存（只存本机 logs/，不进 git、不上公网）
GEO_CACHE = os.path.join(BASE, 'logs', 'ip_geo_cache.json')

SYS_CN = {
    'board': '数据看板', 'board_old': '数据看板（旧版）',
    'inventory': '库存查询', 'mms': '会员管理系统',
}
ACT_CN = {
    'ok': '登录成功', 'fail': '账号或密码错误', 'logout': '退出登录',
    'open': '打开页面', 'search': '搜库存', 'trace': '查串码',
    'detail': '看明细', 'export': '导出', 'copy': '复制',
    '200': '登录成功', '401': '账号或密码错误', '429': '尝试太频繁',
}


_geo_lock = threading.Lock()


def _load_geo_cache():
    try:
        with open(GEO_CACHE, encoding='utf-8') as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_geo_cache(d):
    try:
        os.makedirs(os.path.dirname(GEO_CACHE), exist_ok=True)
        tmp = GEO_CACHE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, GEO_CACHE)
    except Exception:
        pass


def _private_ip(ip):
    return (not ip or ip in ('127.0.0.1', '::1', 'localhost')
            or ip.startswith(('10.', '192.168.', '169.254.'))
            or any(ip.startswith('172.%d.' % i) for i in range(16, 32)))


def geo_lookup(ip, cache):
    """公网地址 -> 归属地：查第三方 IP 库得到的「推测」，不是设备 GPS 坐标。
    查不到就返回空，页面显式显示「未查到」，绝不拿旧结果或猜一个地名顶上。"""
    if not ip:
        return ''
    if _private_ip(ip):
        return '本机 / 内网'
    hit = cache.get(ip)
    now = time.time()
    if hit and (hit.get('loc') or now - hit.get('ts', 0) < 600):
        return hit.get('loc', '')
    loc = ''
    try:
        from urllib.request import urlopen
        from urllib.parse import quote as urlquote
        url = 'https://whois.pconline.com.cn/ipJson.jsp?ip=%s&json=true' % urlquote(ip)
        with urlopen(url, timeout=2.5) as r:
            raw = r.read().decode('gbk', 'replace').strip()
        d = json.loads(raw)
        if not d.get('err'):
            parts = []
            for k in ('pro', 'city', 'region'):
                v = (d.get(k) or '').strip()
                if v and v not in parts:
                    parts.append(v)
            loc = ' '.join(parts)
    except Exception:
        loc = ''
        cache[ip] = {'loc': loc, 'ts': now}
        return loc


# 【18号 2026-11-19】门店坐标：用审计日志里店员真实 GPS 打卡点反推（比网查坐标更准）。
# 晨哥口径：只看 GPS，1 公里内就写门店名；不写「在店/店外」、不写距离、不写省市区。
# 判定闭环：只看 GPS 到这些点的距离，不再按账号归属硬套，也不查网络定位。
STORES = [
    ('李家村万达', 34.24530, 108.95609),   # 张博晨/邵乐乐/杨丽华/李泽 真实打卡点（碑林区）
    ('华阳城',     34.28181, 109.06738),   # 李俊琪/张梅/田蕊 真实打卡点（灞桥区）
    ('朝阳益田',   34.27072, 108.96843),   # 张哲B 固定打卡点（新城区长乐西路 益田假日世界）
    ('高新片区',   34.27517, 108.85581),   # zbc/xyz 打卡点（莲湖区，无对应门店名，标注片区）
    ('大兴龙湖',   34.24016, 108.86723),   # 陈妙/xzy 打卡点（雁塔区方向）
]

# 【18号 2026-11-19】账号 → 本人所属门店：只在【没 GPS】时兜底写门店名。
# 有 GPS 时一律按 GPS 坐标判（见 classify_store），不看这里的归属，也不写店内店外。
ACCT_STORE = {
    # 李家村万达（config accounts: ljc）
    '张博晨': '李家村万达', 'zbc': '李家村万达', 'ZBC': '李家村万达',
    '张博成': '李家村万达', 'cndlzhangzhe': '李家村万达',
    '邵乐乐': '李家村万达', 'sll': '李家村万达',
    '杨丽华': '李家村万达', 'ylh': '李家村万达',
    '李泽': '李家村万达',
    # 华阳城（config accounts: hyc）
    '李俊琪': '华阳城', 'lijunqi': '华阳城', 'ljunqi': '华阳城',
    '张梅': '华阳城', '张梅B': '华阳城',
    '田蕊': '华阳城', '王莹莹': '华阳城', '乔玉宇': '华阳城', '高若彤': '华阳城',
    # 朝阳益田（张哲B 固定 GPS 打卡点在长乐西路益田假日世界）
    '张哲B': '朝阳益田', '张哲': '朝阳益田',
    # 莲湖/高新片区、大兴龙湖（按固定 GPS 打卡点兜底）
    'xyz': '高新片区', '陈妙': '大兴龙湖',
}
_STORE_COORD = {name: (lat, lng) for name, lat, lng in STORES}


def _to_float(v):
    try:
        return float(v)
    except Exception:
        return None


def haversine(lat1, lng1, lat2, lng2):
    import math
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(min(1.0, math.sqrt(a)))


def _fmt_dist(d):
    return ('%d 米' % round(d)) if d < 1000 else ('%.1f km' % (d / 1000.0))


def classify_store(lat, lng, acct='', cache=None):
    """【18号 2026-11-20 晨哥定稿口径】只用 GPS 定位，字要短、不写店内店外、不写距离。

      - 有 GPS：找最近的门店坐标，1 公里内 → 直接写门店名（如「李家村万达」「朝阳益田」）；
                1 公里外 → 写 GPS 反查的【短地名「区·街道」】（如「新城区·长乐中路街道」），
                           看得懂在哪、不硬套「XX 附近」、不写坐标数字/位置码。
      - 没 GPS：写本人所属门店名（ACCT_STORE），没有归属就留空（页面显示「未记录」）。
      - 地名查不到就留空（页面显示「未记录」），不猜、不编。
    """
    if lat is None or lng is None:
        return ACCT_STORE.get(acct, '') or ''   # 没定位 → 默认写本人所属门店名
    best = None
    for name, slat, slng in STORES:
        d = haversine(lat, lng, slat, slng)
        if best is None or d < best[1]:
            best = (name, d)
    name, d = best
    if d <= 1000:
        return name                              # 1 公里内：直接门店名
    return reverse_geo(lat, lng, cache if cache is not None else {})  # 1 公里外：真实短地名


def _simplify_zh(s):
    """接口偶尔返回繁体，常见字转简体。"""
    for tr, sm in (('區', '区'), ('長', '长'), ('蓮', '莲'), ('陽', '阳'),
                   ('橋', '桥'), ('靈', '灵'), ('鄭', '郑'), ('東', '东'), ('廣', '广')):
        s = s.replace(tr, sm)
    return s


def reverse_geo(lat, lng, cache):
    """【18号 2026-11-20 晨哥定稿】lat/lng -> 最近的【小区/商场/标志性建筑】名。
    只用于 1 公里外、要写真实位置的记录，如「通化门地铁站」「华府御园」「泾渭湿地观光园」。

    数据源：高德网页逆地理 /service/regeo 的 pos 字段（"在XXX附近, 在YY旁边, 靠近ZZ路口"），
    取第一段「在XXX附近」的地标；失败回退 bigdatacloud 的「区·街道」。查不到返回空、不猜。
    地标相对稳定，按坐标缓存（7 天）；每条 GPS 记录现场走本函数，不拿旧页面顶。"""
    if lat is None or lng is None:
        return ''
    key = 'gpoi:%.4f,%.4f' % (lat, lng)   # 新命名空间：语义=地标，和旧 gname/g 隔离
    now = time.time()
    hit = cache.get(key)
    if hit and (hit.get('loc') or now - hit.get('ts', 0) < 7 * 86400):
        return hit.get('loc', '')
    loc = ''
    # —— 主源：高德 regeo 的 pos → 地标名 ——
    try:
        from urllib.request import Request as _Req, urlopen as _open
        url = 'https://www.amap.com/service/regeo?longitude=%s&latitude=%s' % (lng, lat)
        req = _Req(url, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.amap.com/'})
        with _open(req, timeout=4) as r:
            d = json.loads(r.read().decode('utf-8', 'replace')).get('data') or {}
        pos = _simplify_zh(str(d.get('pos') or ''))
        m = re.search(r'在(.+?)附近', pos)
        if m:
            land = m.group(1).strip()
            # 去掉方位/出入口/门的尾巴：地铁站C东南口 / 华府御园(东南门)
            land = re.sub(r'[A-Za-z]?[东南西北]{1,4}(口|门)$', '', land).strip()
            land = re.sub(r'[（(][东南西北]{1,4}门[）)]$', '', land).strip()
            if len(land) > 16:   # 太长（如"如家精选酒店(西安大雁塔大唐不夜城店)"）截到括号前
                land = re.split(r'[（(]', land)[0].strip()[:16]
            loc = land
        # 没有"在XXX附近"但有最近道路，用地名兜底：「区·XX路」
        if not loc:
            roads = d.get('road_list') or []
            if roads and roads[0].get('name'):
                road = _simplify_zh(roads[0]['name'].strip())
                district = _simplify_zh(str(d.get('district') or '').strip())
                loc = (district + '·' + road) if district else road
    except Exception:
        loc = ''
    # —— 回退：bigdatacloud 的「区·街道」——
    if not loc:
        try:
            from urllib.request import urlopen as _open
            url = ('https://api.bigdatacloud.net/data/reverse-geocode-client?latitude=%s'
                   '&longitude=%s&localityLanguage=zh') % (lat, lng)
            with _open(url, timeout=4) as r:
                d = json.loads(r.read().decode('utf-8', 'replace'))
            adm = (d.get('localityInfo') or {}).get('administrative') or []
            names = []
            for it in adm:
                nm = _simplify_zh((it.get('name') or '').strip())
                if nm and nm not in names:
                    names.append(nm)
            district = next((n for n in names if n.endswith('区')), '')
            street = next((n for n in names if n.endswith(('街道', '镇', '乡')) and n != district), '')
            loc = (district + '·' + street) if (district and street) else (district or street)
        except Exception:
            loc = ''
    cache[key] = {'loc': loc, 'ts': now}
    return loc


def attach_locations(rows):
    """IP -> 推测归属地（IP 库）；GPS -> 在店判定 + 街道级定位码。两者都只查一次并缓存；
    老记录没有这些字段就留空，不冒充、不回填。"""
    with _geo_lock:
        cache = _load_geo_cache()
        dirty = False
        for r in rows:
            # —— 上网地址 -> 推测归属地（IP 库）——
            ip = r.get('ip', '')
            if ip and not _private_ip(ip):
                before = cache.get(ip)
                r['loc'] = geo_lookup(ip, cache)
                if before != cache.get(ip):
                    dirty = True
            elif ip and _private_ip(ip):
                r['loc'] = '本机 / 内网'
            else:
                r['loc'] = ''
            # —— GPS 精确位置 ——
            lat = _to_float(r.get('lat'))
            lng = _to_float(r.get('lng'))
            if lat is not None and lng is not None:
                gname_key = 'gname:%.4f,%.4f' % (lat, lng)
                before_g = cache.get(gname_key)
                r['geo'] = classify_store(lat, lng, r.get('acct', ''), cache)
                # 【18号 2026-11-20】geo_addr 不再用，留空；1 公里外的短地名写进 geo 字段。
                r['geo_addr'] = ''
                r['acc'] = r.get('acc') or ''
                if cache.get(gname_key) != before_g:
                    dirty = True
            elif r.get('geo') == 'denied':
                r['geo'] = '拒绝授权'
                r['geo_addr'] = ''
                r['acc'] = ''
            else:
                r['geo'] = ''
                r['geo_addr'] = ''
                r['acc'] = ''
        if dirty:
            _save_geo_cache(cache)
    return rows


def parse_ts(s):
    try:
        return datetime.strptime(s, '%Y-%m-%d %H:%M:%S')
    except Exception:
        return None


def old_records():
    """旧版联网登录：服务端本来就有真实登录日志，直接收进来，不编造。"""
    out = []
    if not os.path.exists(SERVER_LOG):
        return out
    pat = re.compile(
        r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+(/api/(?:mms/)?login)\s+'
        r'(\d{3})\s+\S+\s+account=(\S*)(?:\s+store=(\S*))?')
    with open(SERVER_LOG, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = pat.match(line.strip())
            if not m:
                continue
            ts, path, code, acct, store = m.groups()
            out.append({
                'at': ts, 'recv': ts,
                'sys': 'mms' if 'mms' in path else 'board_old',
                'act': ACT_CN.get(code, '登录' + code),
                'acct': acct or '(空)', 'store': store or '',
                'dev': '', 'ua': '旧版服务端记录', 'ip': '', 'loc': '',
                'lat': '', 'lng': '', 'acc': '', 'geo': '',
                'src': '旧版联网登录', 'delay': False,
            })
    return out


def new_records():
    """新版留痕：at=事件真实发生时刻，行首=Mac 收到时刻，两者分开存。
    中间的 info/dev/ip/lat/lng/acc/geo 用 key=value 逐对解析，顺序无关、缺字段不漏行。"""
    out = []
    if not os.path.exists(AUDIT_LOG):
        return out
    pat = re.compile(
        r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+'
        r'at=(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+'
        r'sys=(\S+)\s+act=(\S+)\s+acct=(\S*)\s+store=(\S*)\s+'
        r'(.*?)\s+ua=(.*)$')
    kv = re.compile(r'(\w+)=(\S*)')
    with open(AUDIT_LOG, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = pat.match(line.strip())
            if not m:
                continue
            recv, at, sysx, act, acct, store, mid, ua = m.groups()
            d = {k: v for k, v in kv.findall(mid)}
            a, b = parse_ts(at), parse_ts(recv)
            delayed = bool(a and b and abs((b - a).total_seconds()) > 60)
            out.append({
                'at': at, 'recv': recv,
                'sys': sysx if sysx in SYS_CN else 'board',
                'act': ACT_CN.get(act, act),
                'acct': acct or '(空)', 'store': store or '',
                'dev': d.get('dev', ''), 'ua': ua.strip(), 'ip': d.get('ip', '') or '', 'loc': '',
                'lat': d.get('lat', '') or '', 'lng': d.get('lng', '') or '',
                'acc': d.get('acc', '') or '', 'geo': d.get('geo', '') or '',
                'info': unquote(d.get('info', '') or ''),
                'src': '新版留痕', 'delay': delayed,
            })
    return out


_build_lock = threading.Lock()


def log_bytes():
    return sum(os.path.getsize(p) for p in (SERVER_LOG, AUDIT_LOG) if os.path.exists(p))


# 与前端模板 audit_report_template.html 的 IDENTITY_ALIAS 完全一致（真人归并口径）
_IDENTITY_ALIAS = {
    'zbc': '张博晨', 'ZBC': '张博晨', '张博成': '张博晨', 'cndlzhangzhe': '张博晨',
    'ljunqi': '李俊琪', 'sll': '邵乐乐', 'ylh': '杨丽华',
    'xyz': 'xzy', 'Xzy': 'xzy', '张哲B': '张哲', '张梅B': '张梅', '谢伟B': '谢伟', '解伟B': '谢伟',
}


def _canon_acct(a):
    a = str(a or '(空)')
    return _IDENTITY_ALIAS.get(a, a)


def _daily_stats(all_rows, gen_day, days=7):
    """近 N 天每日「真人去重数 / 操作次数」的极小统计（几十字节/天）。
    供页面只装今天明细时，仍真实呈现「昨天对比」和「近7天趋势」——
    数字来自全量日志现场聚合，口径与前端 canon 一致，不是估算。"""
    from datetime import datetime as _dt, timedelta as _td
    base = _dt.strptime(gen_day, '%Y-%m-%d')
    out = {}
    for i in range(days - 1, -1, -1):
        out[(base - _td(days=i)).strftime('%Y-%m-%d')] = {'p': set(), 'n': 0}
    for r in all_rows:
        at = r.get('at') or ''
        ds = at[:10]
        if ds not in out or at == '-':
            continue
        c = _canon_acct(r.get('acct'))
        if c != '(空)':
            out[ds]['p'].add(c)
        out[ds]['n'] += 1
    return [{'d': ds, 'p': len(v['p']), 'n': v['n'], 'pl': sorted(v['p'])} for ds, v in out.items()]


def build(scope='today', window_days=0, person=None, out=None):
    """线程安全：服务端每收到一条纸条就刷新一次，多个请求并发也不互相写坏文件。

    【18号 2026-11-13 16:30 晨哥定调】清单页默认**只装今天**（自然日 00:00 起）：
    历史数据不在页面里出现，但日志文件一条都不删。
    --days / --all / --person 仍可随时把历史单独导出来。
    scope: today=今天 / days=近 N 天 / all=全部历史。
    """
    with _build_lock:
        all_rows = old_records() + new_records()
        # 同一秒有多笔时，让「后写进日志的」排在前面；sort 稳定，按人聚合取第一条才是真正最后一次
        all_rows.reverse()
        all_rows.sort(key=lambda r: r['at'], reverse=True)
        from datetime import timedelta
        cutoff = ''
        if scope == 'today':
            cutoff = datetime.now().strftime('%Y-%m-%d') + ' 00:00:00'
        elif window_days:
            cutoff = (datetime.now() - timedelta(days=window_days)).strftime('%Y-%m-%d %H:%M:%S')
        # 今天口径下，没有真实发生时刻的记录无法归到今天，不冒充今天的记录
        rows = [r for r in all_rows if not cutoff or (r['at'] != '-' and r['at'] >= cutoff)]
        if person:
            rows = [r for r in rows if person in r['acct']]
        rows = attach_locations(rows)
        gen = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        # 用「日志库」最后一条，不用本页最后一条：筛选/窗口下也不会让人误以为记录断了
        last = all_rows[0]['at'] if all_rows else '（暂无记录）'
        valid_ats = [r['at'] for r in all_rows if not r['at'].startswith('-')]
        devices = sorted({r['dev'] for r in rows if r['dev']})
        accounts = sorted({r['acct'] for r in rows if r['acct'] and r['acct'] != '(空)'})
        data = {
            'rows': rows, 'generatedAt': gen, 'lastAt': last,
            'devices': devices, 'accounts': accounts,
            'sysCn': SYS_CN,
            # 近7天每日真人/次数统计：只装今天明细也能真实画昨天对比与趋势（全量日志现场聚合）
            'dailyStats': _daily_stats(all_rows, gen[:10], 7),
            'meta': {
                'scope': scope,
                'scopeLabel': '今天' if scope == 'today' else ('全部历史' if scope == 'all' else '近 %d 天' % window_days),
                'windowDays': window_days,
                'totalAll': len(all_rows),
                'shown': len(rows),
                'earliestAll': min(valid_ats) if valid_ats else '（暂无）',
                'logBytes': log_bytes(),
                'logSize': '%.1f KB' % (log_bytes() / 1024.0),
                'person': person or '',
            },
        }
        tpl = open(os.path.join(BASE, 'audit_report_template.html'), encoding='utf-8').read()
        # 内联 JSON 里若出现 </script> 会提前闭合脚本块，统一转义 < 防注入
        payload = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
        html = tpl.replace('__DATA__', payload)
        target = out or OUT
        tmp = target + '.tmp.%d' % os.getpid()
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(html)
        os.replace(tmp, target)
        return len(rows)


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='生成使用监控台清单页')
    ap.add_argument('--days', type=int, default=0, help='装最近 N 天（默认只装今天）')
    ap.add_argument('--all', action='store_true', help='把日志库全部历史装进这一页')
    ap.add_argument('--person', default='', help='只导某个人（姓名可只写一部分）')
    ap.add_argument('--out', default=OUT, help='输出文件')
    a = ap.parse_args()
    kw = {'person': a.person or None, 'out': a.out}
    if a.all:
        kw['scope'] = 'all'
    elif a.days:
        kw['scope'], kw['window_days'] = 'days', a.days
    else:
        kw['scope'] = 'today'
    n = build(**kw)
    print('✅ 已生成 %s | 口径 %s | 本页 %d 条' % (a.out, kw['scope'], n))
