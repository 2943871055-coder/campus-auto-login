# -*- coding: utf-8 -*-
"""卸载开机自启动：删除注册表 Run 项，并结束正在运行的守护进程。

用法：
    python uninstall_autostart.py
"""
import os
import subprocess
import sys
import winreg

APP = "CampusNetLogin"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    d = os.path.dirname(os.path.abspath(__file__))

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, APP)
        print("已删除开机自启项")
    except FileNotFoundError:
        print("开机自启项不存在（可能已卸载）")
    except Exception as e:
        print("删除失败：%s" % e)

    pid_file = os.path.join(d, "campus_login.pid")
    if os.path.exists(pid_file):
        try:
            pid = open(pid_file).read().strip()
            if pid.isdigit():
                r = subprocess.run(["taskkill", "/pid", pid, "/f"], capture_output=True)
                print("已结束守护进程 PID=%s" % pid)
            os.remove(pid_file)
        except Exception as e:
            print("结束进程失败：%s" % e)

    try:
        subprocess.run('schtasks /delete /tn %s /f' % APP, shell=True, capture_output=True)
    except Exception:
        pass

    print("完成。程序文件保留在本目录，需要时重新运行 install_autostart.py 即可。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
