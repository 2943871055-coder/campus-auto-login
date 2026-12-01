# -*- coding: utf-8 -*-
"""安装开机自启动：写注册表 Run 项，并立即启动一次守护进程。

用法：
    python install_autostart.py
"""
import os
import subprocess
import sys
import time
import winreg

APP = "CampusNetLogin"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def q(s):
    return '"%s"' % s


def make_launcher(d, py):
    """没有 pythonw.exe 时生成一个 VBS 静默启动器（后台运行、不弹黑框）"""
    vbs = os.path.join(d, "run_hidden.vbs")
    script = os.path.join(d, "campus_login.py")
    content = (
        'Set ws = CreateObject("WScript.Shell")\n'
        'ws.CurrentDirectory = %s\n'
        'ws.Run %s & " " & %s, 0, False\n'
        % (q(d).replace('"', '""'), q(q(py)), q(q(script)))
    )
    with open(vbs, "w", encoding="utf-8") as f:
        f.write(content)
    return vbs


def kill_old(d):
    pid_file = os.path.join(d, "campus_login.pid")
    if os.path.exists(pid_file):
        try:
            pid = open(pid_file).read().strip()
            if pid.isdigit():
                subprocess.run(["taskkill", "/pid", pid, "/f"],
                               capture_output=True)
        except Exception:
            pass
        time.sleep(0.5)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    d = os.path.dirname(os.path.abspath(__file__))
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")

    if os.path.exists(pyw):
        cmd = "%s %s" % (q(pyw), q(os.path.join(d, "campus_login.py")))
        how = "pythonw（无窗口）"
    else:
        vbs = make_launcher(d, py)
        cmd = "wscript.exe %s" % q(vbs)
        how = "VBS 静默启动器 + python.exe"

    kill_old(d)

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, cmd)
        print("已写入开机自启：HKCU\\%s\\%s" % (RUN_KEY, APP))
        print("启动方式：%s" % how)
        print("启动命令：%s" % cmd)
    except Exception as e:
        print("写入注册表失败：%s" % e)
        return 1

    try:
        subprocess.Popen(cmd, shell=True)
        print("守护进程已启动")
    except Exception as e:
        print("启动失败：%s" % e)

    print("\n说明：")
    print("  - 这是「用户登录时自动启动」，不需要管理员权限。")
    print("  - 若要「开机即启动（未登录也跑）」，以管理员身份执行：")
    print('    schtasks /create /tn %s /tr "%s" /sc onstart /ru SYSTEM /f' % (APP, cmd.replace('"', '\\"')))
    print("  - 卸载：python uninstall_autostart.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
