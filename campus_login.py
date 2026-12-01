# -*- coding: utf-8 -*-
"""
校园网自动登录守护程序（示例大学 netlogin.campus.edu.cn）

认证系统：Dr.COM 城市热点（DrcomServer1.0）
  · 状态查询  GET http://<server>/drcom/chkstatus?callback=dr1002&_=<ts>
  · 登录      GET http://<server>/drcom/login?callback=dr1003&DDDDD=<账号>&upass=<密码>&0MKKey=123456&...
  · 备选登录  GET http://<server>:801/eportal/?c=ACSetting&a=Login&url=drappall&DDDDD=<账号>&upass=<密码>

特性：
  · 仅用 Python 标准库，零第三方依赖
  · 双网卡环境自动把认证请求绑定到校园网网卡（按网卡名 / IP 段识别），不会被另一张网卡抢走路由
  · 未联网、WiFi 未连、认证过期都会自动重试
  · 认证成功后保持后台常驻，定时体检，掉线自动重连
  · 单实例保护，不会重复启动

用法：
  python campus_login.py            后台守护运行（默认）
  python campus_login.py --once     立即登录一次并打印结果（测试用）
  python campus_login.py --status   查看当前认证状态
"""

import argparse
import configparser
import ctypes
import http.client
import json
import os
import random
import re
import socket
import ssl
import struct
import subprocess
import sys
import time
import urllib.parse

APP = "CampusNetLogin"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
SINGLETON_PORT = 52731

# ---------------------------------------------------------------- 基础工具

def app_dir():
    return os.path.dirname(os.path.abspath(__file__))


def log_path():
    return os.path.join(app_dir(), "campus_login.log")


def write_log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        p = log_path()
        # 日志超过 512KB 时保留一份 .old 后重写，避免无限增长
        if os.path.exists(p) and os.path.getsize(p) > 512 * 1024:
            try:
                if os.path.exists(p + ".old"):
                    os.remove(p + ".old")
                os.rename(p, p + ".old")
            except Exception:
                pass
        with open(p, "a", encoding="utf-8", errors="replace") as f:
            f.write(line + "\n")
    except Exception:
        pass


def setup_console():
    """让中文在 cmd 里正常显示：按控制台当前代码页设置输出编码"""
    try:
        cp = ctypes.windll.kernel32.GetConsoleOutputCP()
        enc = {936: "gbk", 950: "big5", 65001: "utf-8"}.get(cp)
        if enc:
            sys.stdout.reconfigure(encoding=enc, errors="replace")
    except Exception:
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def console(msg):
    try:
        sys.stdout.write(msg + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def say(msg):
    write_log(msg)
    console(msg)


# ---------------------------------------------------------------- 配置

DEFAULT_INI = """[account]
username = PUT_YOUR_STUDENT_ID
password = PUT_YOUR_PASSWORD
; 运营商后缀：校园网账号一般留空；如果办了宽带账号按需填 @dx / @lt / @yd
suffix =

[network]
; 校园网网卡识别方式（三选一或组合，留空表示不限制）
;   网卡名关键词，多个用逗号分隔
adapter_keyword = WLAN,Wireless,无线,Wi-Fi
;   校园网 IP 段前缀，多个用逗号分隔（双网卡时靠它区分）
ip_prefix = 10.0.0.,10.
;   直接强制绑定本机校园网 IP（留空 = 自动获取；自动获取失败时再填这里）
bind_ip =

[portal]
host = netlogin.campus.edu.cn
; 认证服务器 IP，多个用逗号分隔（会依次尝试）。留空则用校园网 DNS 自动解析
server_ip = 10.0.0.101,10.0.0.102
; 实测 443 不通，门户本身走 http；如学校启用了 https 再改成 https + 802 端口
protocol = http
; Dr.COM 传统接口端口
port = 80
; 备选 eportal 接口端口
eportal_port = 801
; 登录模式：drcom（默认）或 eportal
mode = drcom
; 探测超时（秒）
timeout = 8

[behavior]
; 已在线 / online时的体检间隔（秒）。平板/笔记本经常休眠的话可以设小一点，唤醒后能更快重连
check_interval = 30
; 登录失败 / 网络不可用时的重试间隔（秒）
retry_interval = 20
; 连续失败多少次后拉长重试间隔（避免刷屏和被服务器限流）
backoff_after = 5
backoff_interval = 120
"""


def load_config():
    path = os.path.join(app_dir(), "config.ini")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(DEFAULT_INI)
        console("已生成默认配置文件：%s" % path)
    cp = configparser.ConfigParser()
    try:
        cp.read(path, encoding="utf-8-sig")
    except Exception:
        cp.read(path, encoding="gbk")
    cfg = {
        "username": cp.get("account", "username", fallback="").strip(),
        "password": cp.get("account", "password", fallback="").strip(),
        "suffix": cp.get("account", "suffix", fallback="").strip(),
        "adapter_keyword": cp.get("network", "adapter_keyword", fallback="").strip(),
        "ip_prefix": cp.get("network", "ip_prefix", fallback="").strip(),
        "bind_ip": cp.get("network", "bind_ip", fallback="").strip(),
        "host": cp.get("portal", "host", fallback="netlogin.campus.edu.cn").strip(),
        "server_ip": cp.get("portal", "server_ip", fallback="").strip(),
        "protocol": cp.get("portal", "protocol", fallback="http").strip().lower(),
        "port": cp.getint("portal", "port", fallback=80),
        "eportal_port": cp.getint("portal", "eportal_port", fallback=801),
        "mode": cp.get("portal", "mode", fallback="drcom").strip().lower(),
        "timeout": cp.getint("portal", "timeout", fallback=8),
        "check_interval": cp.getint("behavior", "check_interval", fallback=60),
        "retry_interval": cp.getint("behavior", "retry_interval", fallback=20),
        "backoff_after": cp.getint("behavior", "backoff_after", fallback=5),
        "backoff_interval": cp.getint("behavior", "backoff_interval", fallback=120),
    }
    return cfg


# ---------------------------------------------------------------- 网卡识别

def list_adapters():
    """解析 ipconfig /all，返回 [{name, ip, gateway, dns}]"""
    try:
        out = subprocess.run(["ipconfig", "/all"], capture_output=True, timeout=15)
        text = out.stdout.decode("gb18030", errors="ignore")
    except Exception as e:
        write_log("ipconfig 执行失败: %s" % e)
        return []

    name_re = re.compile(r"^(\S.*?):\s*$")
    ipv4_re = re.compile(r"IPv4\s*(?:地址|Address)[\s.\u00a0]*:\s*([0-9]{1,3}(?:\.[0-9]{1,3}){3})")
    gw_re = re.compile(r"(?:默认网关|Default Gateway)[\s.\u00a0]*:\s*([0-9]{1,3}(?:\.[0-9]{1,3}){3})")
    dns_re = re.compile(r"(?:DNS\s*服务器|DNS Servers)[\s.\u00a0]*:\s*([0-9]{1,3}(?:\.[0-9]{1,3}){3})")

    ads, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = name_re.match(line)
        if m and ("适配器" in line or "adapter" in line.lower()):
            name = re.sub(r"^(以太网适配器|无线局域网适配器|未知适配器|隧道适配器)\s*", "", m.group(1))
            name = re.sub(r"(?i)^(ethernet adapter|wireless lan adapter|unknown adapter|tunnel adapter)\s*", "", name)
            cur = {"name": name.strip(), "ip": None, "gateway": None, "dns": []}
            ads.append(cur)
            continue
        if cur is None:
            continue
        m = ipv4_re.search(line)
        if m and cur["ip"] is None:
            cur["ip"] = m.group(1)
            continue
        m = gw_re.search(line)
        if m and cur["gateway"] is None:
            cur["gateway"] = m.group(1)
            continue
        m = dns_re.search(line)
        if m:
            cur["dns"].append(m.group(1))
    return [a for a in ads if a["ip"]]


def pick_bind_ip(cfg):
    """挑出校园网网卡的 IP（认证请求必须从这个 IP 发出，否则会走另一张网卡）"""
    if cfg["bind_ip"]:
        return cfg["bind_ip"], None

    ads = list_adapters()
    if not ads:
        return None, None

    # 网卡名关键词、IP 段都支持逗号分隔多个（换电脑后名字/网段可能不一样）
    kws = [k.strip().lower() for k in re.split(r"[,;]", cfg["adapter_keyword"]) if k.strip()]
    pres = [p.strip() for p in re.split(r"[,;]", cfg["ip_prefix"]) if p.strip()]

    def kw_ok(name):
        if not kws:
            return True
        nl = name.lower()
        return any(k in nl for k in kws)

    def pre_ok(ip):
        if not pres:
            return True
        return any(ip.startswith(p) for p in pres)

    # 依次降级：网卡名+IP段都匹配 -> 只匹配网卡名 -> 只匹配 IP 段
    cands = [a for a in ads if kw_ok(a["name"]) and pre_ok(a["ip"])]
    if not cands and kws:
        cands = [a for a in ads if kw_ok(a["name"])]
    if not cands and pres:
        cands = [a for a in ads if pre_ok(a["ip"])]
    if not cands:
        # 兜底：平板/单网卡设备只有一张带默认网关的网卡，直接用它
        gated = [a for a in ads if a["gateway"]]
        if len(gated) == 1:
            cands = gated
    if not cands:
        return None, None

    # 多个候选时优先选名称匹配的
    if kws and len(cands) > 1:
        named = [a for a in cands if kw_ok(a["name"])]
        if named:
            cands = named
    chosen = cands[0]
    write_log("选中网卡：%s  IP=%s  网关=%s  DNS=%s"
              % (chosen["name"], chosen["ip"], chosen["gateway"], ",".join(chosen["dns"])))
    return chosen["ip"], chosen


# ---------------------------------------------------------------- DNS（走校园网 DNS）

def dns_query(name, dns_servers, src_ip, timeout=3):
    """用校园网 DNS 解析域名（未认证时公网 DNS 解析不到内网域名）"""
    if not dns_servers:
        return []
    qid = random.randint(0, 65535)
    q = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    for lbl in name.split("."):
        q += bytes([len(lbl)]) + lbl.encode()
    q += b"\x00" + struct.pack(">HH", 1, 1)

    for dns in dns_servers:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind((src_ip, 0))
            s.settimeout(timeout)
            s.sendto(q, (dns, 53))
            buf, _ = s.recvfrom(2048)
            s.close()
            if len(buf) < 12 or struct.unpack(">H", buf[:2])[0] != qid:
                continue
            _, flags, qd, an, _, _ = struct.unpack(">HHHHHH", buf[:12])
            off = 12
            for _ in range(qd):
                while buf[off] != 0:
                    off += buf[off] + 1
                off += 5
            ips = []
            for _ in range(an):
                if buf[off] & 0xC0:
                    off += 2
                else:
                    while buf[off] != 0:
                        off += buf[off] + 1
                    off += 1
                rtype, _, _, rdlen = struct.unpack(">HHIH", buf[off:off + 10])
                off += 10
                data = buf[off:off + rdlen]
                off += rdlen
                if rtype == 1 and rdlen == 4:
                    ips.append(".".join(str(b) for b in data))
            if ips:
                return ips
        except Exception:
            continue
    return []


def resolve_servers(cfg, src_ip, adapter):
    """返回可用的认证服务器 IP 列表"""
    ips = []
    if cfg["server_ip"]:
        ips = [x.strip() for x in cfg["server_ip"].split(",") if x.strip()]
        return ips
    dns = (adapter or {}).get("dns") or []
    ips = dns_query(cfg["host"], dns, src_ip)
    if not ips:
        try:
            ips = [socket.gethostbyname(cfg["host"])]
        except Exception:
            ips = []
    if ips:
        write_log("解析 %s -> %s" % (cfg["host"], ",".join(ips)))
    return ips


# ---------------------------------------------------------------- HTTP

def http_get(server_ip, port, path, host_header, src_ip, https=False, timeout=8):
    """发起一次 HTTP 请求，强制从 src_ip 出去（Windows 强主机模型下等价于走那张网卡）"""
    if https:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection(server_ip, port, timeout=timeout,
                                           source_address=(src_ip, 0), context=ctx)
    else:
        conn = http.client.HTTPConnection(server_ip, port, timeout=timeout,
                                          source_address=(src_ip, 0))
    headers = {
        "Host": host_header,
        "User-Agent": UA,
        "Referer": "http://%s/a79.htm" % host_header,
        "Accept": "*/*",
        "Connection": "close",
    }
    try:
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        data = resp.read(4096).decode("utf-8", errors="ignore")
        return resp.status, data
    finally:
        try:
            conn.close()
        except Exception:
            pass


def extract_json(text):
    """从 JSONP 响应里抠出 JSON，例如 dr1002({...})"""
    i, j = text.find("{"), text.rfind("}")
    if i == -1 or j <= i:
        return None
    try:
        return json.loads(text[i:j + 1])
    except Exception:
        return None


# ---------------------------------------------------------------- 认证动作

def check_status(cfg, src_ip, servers):
    """是否已通过校园网认证：result == 1 表示在线"""
    ts = int(time.time() * 1000)
    https = cfg["protocol"] == "https"
    for ip in servers:
        try:
            path = "/drcom/chkstatus?callback=dr%d&_=%d" % (random.randint(1000, 9999), ts)
            st, body = http_get(ip, cfg["port"], path, cfg["host"], src_ip, https, cfg["timeout"])
            js = extract_json(body)
            if js is None:
                continue
            return js.get("result") == 1, js
        except Exception as e:
            write_log("chkstatus %s 失败: %s" % (ip, type(e).__name__))
            continue
    return False, None


def do_login(cfg, src_ip, servers):
    """按配置模式发起登录，返回 (是否成功, 服务器返回信息)"""
    user = urllib.parse.quote(cfg["username"] + cfg["suffix"], safe="")
    pwd = urllib.parse.quote(cfg["password"], safe="")
    ts = int(time.time() * 1000)
    https = cfg["protocol"] == "https"
    last_msg = ""

    for ip in servers:
        try:
            if cfg["mode"] == "eportal":
                port = cfg["eportal_port"]
                path = ("/eportal/?c=ACSetting&a=Login&url=drappall"
                        "&DDDDD=%s&upass=%s&ver=1.0&_%d" % (user, pwd, ts))
            else:
                port = cfg["port"]
                path = ("/drcom/login?callback=dr%d&DDDDD=%s&upass=%s"
                        "&0MKKey=123456&R1=0&R2=0&R3=0&R6=0&para=00&v6ip=&_=%d"
                        % (random.randint(1000, 9999), user, pwd, ts))

            st, body = http_get(ip, port, path, cfg["host"], src_ip, https, cfg["timeout"])

            if cfg["mode"] == "eportal":
                m = re.search(r"msga='([^']*)'", body)
                last_msg = m.group(1) if m else body[:120].replace("\n", " ")
                ok = ("LoginID_3" in body) or (last_msg in ("", "登录成功"))
            else:
                js = extract_json(body)
                if js is None:
                    last_msg = body[:120].replace("\n", " ")
                    continue
                last_msg = str(js.get("msga", "") or js.get("msg", ""))
                ok = js.get("result") == 1

            write_log("登录请求 -> %s:%s  返回: %s" % (ip, port, last_msg))
            if ok:
                return True, last_msg
            if last_msg:
                # 账号/密码类错误换服务器重试没意义，直接返回
                if any(k in last_msg for k in ("error", "错误", "不存在", "密码")):
                    return False, last_msg
        except Exception as e:
            write_log("登录请求 %s 异常: %s: %s" % (ip, type(e).__name__, e))
            continue

    return False, last_msg or "无响应"


# ---------------------------------------------------------------- 单实例 / PID

def acquire_singleton():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", SINGLETON_PORT))
        s.listen(1)
        return s
    except Exception:
        return None


def write_pid():
    try:
        with open(os.path.join(app_dir(), "campus_login.pid"), "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass


# ---------------------------------------------------------------- 主流程

def prepare(cfg):
    """准备好 (源 IP, 网卡信息, 服务器列表)"""
    src_ip, adapter = pick_bind_ip(cfg)
    if not src_ip:
        return None, None, None
    servers = resolve_servers(cfg, src_ip, adapter)
    if not servers:
        write_log("无法获取认证服务器地址")
        return src_ip, adapter, None
    return src_ip, adapter, servers


def run_once(cfg):
    src_ip, adapter, servers = prepare(cfg)
    if not src_ip:
        say("未找到校园网网卡 / campus NIC not found / WiFi not connected? 请检查 config.ini 的 adapter_keyword / ip_prefix / bind_ip")
        return 2
    if not servers:
        say("无法解析认证服务器 / cannot resolve server，请检查 config.ini 的 server_ip")
        return 3

    online, js = check_status(cfg, src_ip, servers)
    if online:
        say("已在线 / online，无需登录 / Already online (IP=%s)" % src_ip)
        return 0

    ok, msg = do_login(cfg, src_ip, servers)
    time.sleep(1)
    online2, _ = check_status(cfg, src_ip, servers)
    if online2:
        say("登录成功 / LOGIN SUCCESS!  IP=%s  server: %s" % (src_ip, msg or "ok"))
        return 0
    say("登录失败 / LOGIN FAILED.  server: %s" % (msg or "无响应"))
    return 1


def run_status(cfg):
    src_ip, adapter, servers = prepare(cfg)
    if not src_ip:
        say("未找到校园网网卡 / campus NIC not found")
        return 2
    online, js = check_status(cfg, src_ip, servers) if servers else (False, None)
    say("校园网 IP / Campus IP: %s" % src_ip)
    say("认证服务器 / Server: %s" % (",".join(servers) if servers else "未知"))
    say("认证状态 / Status: %s" % ("已登录" if online else "未登录 / offline"))
    return 0 if online else 1


def run_daemon(cfg):
    lock = acquire_singleton()
    if lock is None:
        write_log("已有实例在运行 / another instance running，本次退出")
        return 0
    write_pid()

    say("守护进程启动 / daemon started (PID=%d)，配置 / config: %s" % (os.getpid(), os.path.join(app_dir(), "config.ini")))
    fails = 0
    last_state = None

    while True:
        try:
            # 每轮重新读配置：改了账号/密码/地址后无需重启进程，下一轮自动生效
            cfg = load_config()
            if not cfg["username"] or not cfg["password"]:
                say("config.ini 未填写账号或密码 / no username or password，等待中")
                time.sleep(cfg["retry_interval"])
                continue

            src_ip, adapter, servers = prepare(cfg)
            if not src_ip:
                if last_state != "no-nic":
                    say("等待校园网网卡接入 / waiting for campus WiFi...")
                    last_state = "no-nic"
                fails += 1
                time.sleep(backoff(cfg, fails))
                continue

            online, _ = check_status(cfg, src_ip, servers) if servers else (False, None)
            if online:
                if last_state != "online":
                    say("校园网已在线 / online / online (IP=%s)，持续守护中" % src_ip)
                    last_state = "online"
                fails = 0
                time.sleep(cfg["check_interval"])
                continue

            last_state = "offline"
            say("校园网未认证 / not authenticated，尝试登录 / logging in (IP=%s)" % src_ip)
            ok, msg = do_login(cfg, src_ip, servers)
            time.sleep(1)
            online2, _ = check_status(cfg, src_ip, servers)

            if online2:
                say("登录成功 / Login success (IP=%s)" % src_ip)
                fails = 0
                last_state = "online"
                time.sleep(cfg["check_interval"])
            else:
                fails += 1
                say("登录失败 / Login failed [%d]: %s" % (fails, msg or "无响应"))
                time.sleep(backoff(cfg, fails))
        except KeyboardInterrupt:
            say("收到退出信号 / exit signal，结束守护")
            break
        except Exception as e:
            fails += 1
            write_log("循环异常: %s: %s" % (type(e).__name__, e))
            time.sleep(backoff(cfg, fails))

    return 0


def backoff(cfg, fails):
    if fails >= cfg["backoff_after"]:
        return cfg["backoff_interval"]
    return cfg["retry_interval"]


def main():
    setup_console()

    ap = argparse.ArgumentParser(description="校园网自动登录（Dr.COM / eportal）")
    ap.add_argument("--once", action="store_true", help="立即登录一次并打印结果")
    ap.add_argument("--status", action="store_true", help="查看当前认证状态")
    args = ap.parse_args()

    cfg = load_config()
    if not cfg["username"] or not cfg["password"]:
        say("请先在 config.ini 填写账号和密码 / please set username & password")
        return 2

    if args.status:
        return run_status(cfg)
    if args.once:
        return run_once(cfg)
    return run_daemon(cfg)


if __name__ == "__main__":
    sys.exit(main())
