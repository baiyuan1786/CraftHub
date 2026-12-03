
##########################################################################################################
#   Description: 网页代理模块
#                支持 ADB 设备连接及 TCP 端口映射
#   Authors:     BaiYuan <V:gzq395642104>
##########################################################################################################
from page import Page
from path import PATH_HUB_ROOT

import subprocess
import sys
import os
import re
import shutil

from typing import Optional

from PyQt6.QtWidgets import (
    QApplication, QVBoxLayout, QHBoxLayout,
    QLineEdit, QPushButton, QComboBox, QLabel,
    QMessageBox, QGroupBox, QCheckBox
)

PATH_DATA = PATH_HUB_ROOT / "tool" / "webProxy" / "data.yaml"


class ADBForwardError(Exception):
    """ADB 设备连接或端口映射异常"""
    pass


class ADBPortForwarder:
    """ADB TCP 端口映射管理器"""

    def __init__(self, device: str, localPort: int, remotePort: int):
        self.device = device.strip()
        self.localPort = localPort
        self.remotePort = remotePort
        self.adbPath = shutil.which("adb")

        # 表示本次操作是否新建了映射，用于失败时回滚
        self.created = False

    def runADB(self, *args: str, timeout: int = 15) -> str:
        """执行 ADB 命令并检查执行结果"""

        if not self.adbPath:
            raise ADBForwardError(
                "未找到 ADB 程序！\n\n"
                "请确认已安装 ADB，并将 adb.exe 所在目录添加到系统 PATH 环境变量。\n"
                "也可以安装 Android SDK Platform-Tools。"
            )

        command = [self.adbPath, *args]

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=(
                    subprocess.CREATE_NO_WINDOW
                    if sys.platform == "win32" else 0
                )
            )

        except subprocess.TimeoutExpired:
            raise ADBForwardError(
                f"ADB 命令执行超时（{timeout} 秒）。\n"
                f"命令：{' '.join(command)}"
            )

        except OSError as e:
            raise ADBForwardError(f"无法执行 ADB 程序：{e}")

        output = result.stdout.strip()
        error = result.stderr.strip()

        if result.returncode != 0:
            raise ADBForwardError(
                f"ADB 命令执行失败：\n"
                f"{' '.join(command)}\n\n"
                f"{error or output or '未知错误'}"
            )

        return output

    def connect(self):
        """连接指定 ADB 设备并验证其在线状态"""

        if not re.fullmatch(r"[A-Za-z0-9_.:-]+", self.device):
            raise ADBForwardError(
                "ADB 设备号格式不正确。\n"
                "请填写 IP:端口，例如 192.168.1.100:5557，"
                "或有效的 ADB 设备序列号。"
            )

        # TCP 设备地址需要先尝试 adb connect。
        # USB 或已发现的设备序列号直接使用。
        if ":" in self.device:
            output = self.runADB("connect", self.device, timeout=15)

            print(f"[ADB] 连接设备：{output}")

            if "connected" not in output.lower():
                raise ADBForwardError(
                    f"无法连接 ADB 设备：{self.device}\n\n{output}"
                )

        state = self.runADB(
            "-s", self.device, "get-state", timeout=10
        )

        if state.strip() != "device":
            raise ADBForwardError(
                f"ADB 设备未处于可用状态：{self.device}\n"
                f"当前状态：{state}"
            )

        print(f"[ADB] 设备已连接：{self.device}")

    def forward(self):
        """建立映射，检查冲突，避免覆盖已有映射"""

        self.created = False

        if not 1 <= self.localPort <= 65535:
            raise ADBForwardError("本机映射端口必须在 1～65535 之间。")

        if not 1 <= self.remotePort <= 65535:
            raise ADBForwardError("Android 代理端口必须在 1～65535 之间。")

        self.connect()

        local = f"tcp:{self.localPort}"
        remote = f"tcp:{self.remotePort}"

        # 列出 ADB Server 当前维护的所有映射
        output = self.runADB("forward", "--list")

        for line in output.splitlines():
            parts = line.split()

            if len(parts) < 3:
                continue

            device, existingLocal, existingRemote = parts[:3]

            if existingLocal != local:
                continue

            if device == self.device and existingRemote == remote:
                print(
                    f"[ADB] 复用已有映射："
                    f"{self.device} {local} -> {remote}"
                )
                return

            raise ADBForwardError(
                f"本机 ADB 端口 {self.localPort} 已被其他映射占用。\n\n"
                f"已有映射：{device} {existingLocal} -> {existingRemote}\n"
                f"目标映射：{self.device} {local} -> {remote}\n\n"
                "请更换本机映射端口。"
            )

        # --no-rebind 可以避免意外覆盖现有的 ADB 转发
        self.runADB(
            "-s", self.device,
            "forward", "--no-rebind",
            local, remote
        )

        self.created = True

        # 验证映射确实进入 ADB 转发列表
        output = self.runADB("forward", "--list")
        expected = f"{self.device} {local} {remote}"

        if expected not in output.splitlines():
            self.rollback()
            raise ADBForwardError(
                "ADB 执行映射命令后，未能确认映射已经建立。"
            )

        print(f"[ADB] 映射成功：{expected}")

    def rollback(self):
        """只撤销本次新创建的端口映射"""

        if not self.created:
            return

        try:
            self.runADB(
                "-s", self.device,
                "forward", "--remove",
                f"tcp:{self.localPort}"
            )
            print(f"[ADB] 已撤销本次映射：{self.localPort}")
        except ADBForwardError as e:
            print(f"[ADB] 映射回滚失败：{e}")
        finally:
            self.created = False


class ProxyBrowserLauncherGUI(Page):

    def __init__(self):
        super().__init__(title="WebProxy", dataPath=PATH_DATA)

        self.proxyLauncher = None
        self.initUI()

        # 初始化所有控件后统一加载配置
        self.load()

    def initUI(self):
        self.setGeometry(300, 300, 450, 420)

        # ==========================================================
        # 代理服务器设置
        # ==========================================================

        proxyGroup = QGroupBox("代理服务器设置", self)
        proxyLayout = QVBoxLayout()

        ipLayout = QHBoxLayout()
        ipLayout.addWidget(QLabel("代理IP:"))

        self.ipInput = QLineEdit("192.168.1.100")
        self.ipInput.setObjectName("ipInput")
        ipLayout.addWidget(self.ipInput)
        proxyLayout.addLayout(ipLayout)

        portLayout = QHBoxLayout()
        portLayout.addWidget(QLabel("代理端口:"))

        self.portInput = QLineEdit("8080")
        self.portInput.setObjectName("portInput")
        portLayout.addWidget(self.portInput)
        proxyLayout.addLayout(portLayout)

        urlLayout = QHBoxLayout()
        urlLayout.addWidget(QLabel("初始URL:"))

        self.urlInput = QLineEdit("https://www.baidu.com")
        self.urlInput.setObjectName("urlInput")
        urlLayout.addWidget(self.urlInput)
        proxyLayout.addLayout(urlLayout)

        proxyGroup.setLayout(proxyLayout)

        # ==========================================================
        # ADB 端口映射控制
        # ==========================================================

        adbGroup = QGroupBox("ADB 端口映射控制", self)
        adbLayout = QVBoxLayout()

        # 启用端口映射
        self.adbEnableInput = QCheckBox("启用 ADB 端口映射")
        self.adbEnableInput.setObjectName("adbEnableInput")
        self.adbEnableInput.setChecked(False)
        adbLayout.addWidget(self.adbEnableInput)

        # ADB 设备号
        deviceLayout = QHBoxLayout()
        deviceLayout.addWidget(QLabel("ADB设备号:"))

        self.adbDeviceInput = QLineEdit(
            f"{self.ipInput.text()}:5557"
        )
        self.adbDeviceInput.setObjectName("adbDeviceInput")
        self.adbDeviceInput.setPlaceholderText(
            "例如 192.168.1.100:5557"
        )

        deviceLayout.addWidget(self.adbDeviceInput)
        adbLayout.addLayout(deviceLayout)

        # 本地映射端口
        localPortLayout = QHBoxLayout()
        localPortLayout.addWidget(QLabel("本机映射端口:"))

        self.adbLocalPortInput = QLineEdit("17890")
        self.adbLocalPortInput.setObjectName("adbLocalPortInput")

        localPortLayout.addWidget(self.adbLocalPortInput)
        adbLayout.addLayout(localPortLayout)

        self.adbInfoLabel = QLabel(
            "启用后，浏览器将连接 127.0.0.1 的映射端口，"
            "由 ADB 转发至 Android 代理端口。"
        )
        self.adbInfoLabel.setWordWrap(True)
        adbLayout.addWidget(self.adbInfoLabel)

        adbGroup.setLayout(adbLayout)

        # 启用时才允许修改相关配置
        self.adbEnableInput.toggled.connect(
            self.updateADBControls
        )

        # 修改代理 IP 时，自动维护默认 ADB 设备号
        self.lastDefaultDevice = f"{self.ipInput.text()}:5557"
        self.ipInput.textChanged.connect(self.updateDefaultDevice)

        # ==========================================================
        # 浏览器选择
        # ==========================================================

        browserGroup = QGroupBox("浏览器选择", self)
        browserLayout = QVBoxLayout()

        self.browserCombo = QComboBox()
        self.browserCombo.addItems([
            "自动选择",
            "Google Chrome",
            "Microsoft Edge"
        ])
        self.browserCombo.setObjectName("browserCombo")

        browserLayout.addWidget(self.browserCombo)
        browserGroup.setLayout(browserLayout)

        # ==========================================================
        # 操作按钮
        # ==========================================================

        buttonLayout = QHBoxLayout()

        self.launchButton = QPushButton("启动浏览器")
        self.launchButton.clicked.connect(self.launchBrowser)
        self.launchButton.setStyleSheet(
            "QPushButton {"
            "background-color: #4CAF50;"
            "color: white;"
            "}"
        )

        self.testButton = QPushButton("测试代理")
        self.testButton.clicked.connect(self.testProxy)

        buttonLayout.addWidget(self.launchButton)
        buttonLayout.addWidget(self.testButton)

        # ==========================================================
        # 主布局
        # ==========================================================

        mainLayout = QVBoxLayout()
        mainLayout.addWidget(proxyGroup)
        mainLayout.addWidget(adbGroup)
        mainLayout.addWidget(browserGroup)
        mainLayout.addLayout(buttonLayout)

        self.setLayout(mainLayout)
        self.updateADBControls()

    def updateADBControls(self, *args):
        """根据复选框状态启用或禁用 ADB 设置"""

        enabled = self.adbEnableInput.isChecked()

        self.adbDeviceInput.setEnabled(enabled)
        self.adbLocalPortInput.setEnabled(enabled)
        self.adbInfoLabel.setEnabled(enabled)

    def updateDefaultDevice(self, newIp: str):
        """代理 IP 变化时更新尚未被用户自定义的设备号"""

        current = self.adbDeviceInput.text().strip()

        if current == self.lastDefaultDevice or not current:
            newDefault = f"{newIp.strip()}:5557"
            self.adbDeviceInput.setText(newDefault)

        self.lastDefaultDevice = f"{newIp.strip()}:5557"

    def getBrowserType(self) -> str:
        """获取选择的浏览器类型"""

        selection = self.browserCombo.currentText()

        if selection == "Google Chrome":
            return "chrome"
        elif selection == "Microsoft Edge":
            return "edge"
        else:
            return "auto"

    @staticmethod
    def parsePort(value: str, name: str) -> int:
        """验证端口号"""

        try:
            port = int(value.strip())
        except ValueError:
            raise ValueError(f"{name}必须是数字！")

        if not 1 <= port <= 65535:
            raise ValueError(f"{name}必须在 1～65535 之间！")

        return port

    def launchBrowser(self):
        """先建立 ADB 映射，再启动带代理的浏览器"""

        forwarder = None

        try:
            proxyIp = self.ipInput.text().strip()

            if not proxyIp:
                raise ValueError("代理 IP 不能为空！")

            proxyPort = self.parsePort(
                self.portInput.text(), "代理端口"
            )

            url = self.urlInput.text().strip() or None

            browserProxyIp = proxyIp
            browserProxyPort = proxyPort

            # ======================================================
            # ADB 端口映射
            # ======================================================

            if self.adbEnableInput.isChecked():

                device = self.adbDeviceInput.text().strip()

                if not device:
                    device = f"{proxyIp}:5557"

                localPort = self.parsePort(
                    self.adbLocalPortInput.text(),
                    "本机映射端口"
                )

                forwarder = ADBPortForwarder(
                    device=device,
                    localPort=localPort,
                    remotePort=proxyPort
                )

                # 任意异常都将终止后续浏览器启动
                forwarder.forward()

                # 浏览器应使用本机映射后的代理地址
                browserProxyIp = "127.0.0.1"
                browserProxyPort = localPort

            # ======================================================
            # 启动浏览器
            # ======================================================

            self.proxyLauncher = BrowserProxyLauncher(
                browserProxyIp, browserProxyPort
            )

            success = self.proxyLauncher.launchBrowserWithProxy(
                browserType=self.getBrowserType(),
                url=url
            )

            if not success:
                if forwarder:
                    forwarder.rollback()

                QMessageBox.warning(
                    self, "错误",
                    "浏览器启动失败，请检查浏览器安装位置！"
                )
                return

            message = (
                "浏览器启动成功！\n\n"
                f"代理地址：{browserProxyIp}:{browserProxyPort}"
            )

            if forwarder:
                message += (
                    f"\n\nADB 设备：{forwarder.device}"
                    f"\n映射："
                    f"tcp:{forwarder.localPort} "
                    f"-> tcp:{forwarder.remotePort}"
                )

            QMessageBox.information(self, "成功", message)

        except (ValueError, ADBForwardError) as e:
            if forwarder:
                forwarder.rollback()

            QMessageBox.critical(
                self, "启动失败", str(e)
            )

        except Exception as e:
            if forwarder:
                forwarder.rollback()

            QMessageBox.critical(
                self, "错误",
                f"发生未知错误：\n{e}"
            )

    def testProxy(self):
        """显示当前有效代理配置（不执行网络测速）"""

        try:
            proxyIp = self.ipInput.text().strip()

            if not proxyIp:
                raise ValueError("代理 IP 不能为空！")

            proxyPort = self.parsePort(
                self.portInput.text(), "代理端口"
            )

            if self.adbEnableInput.isChecked():
                localPort = self.parsePort(
                    self.adbLocalPortInput.text(),
                    "本机映射端口"
                )

                device = (
                    self.adbDeviceInput.text().strip()
                    or f"{proxyIp}:5557"
                )

                message = (
                    "已启用 ADB 端口映射\n\n"
                    f"ADB设备：{device}\n"
                    f"Android代理端口：{proxyPort}\n"
                    f"本机映射端口：{localPort}\n\n"
                    f"浏览器代理地址：127.0.0.1:{localPort}\n\n"
                    "当前仅显示配置，尚未执行实际连通性测试。"
                )
            else:
                message = (
                    "未启用 ADB 端口映射\n\n"
                    f"代理IP：{proxyIp}\n"
                    f"代理端口：{proxyPort}\n\n"
                    "当前仅显示配置，尚未执行实际连通性测试。"
                )

            QMessageBox.information(
                self, "代理配置", message
            )

        except ValueError as e:
            QMessageBox.warning(
                self, "配置错误", str(e)
            )


class BrowserProxyLauncher:
    """使用指定代理启动浏览器"""

    def __init__(self, proxy_ip: str, proxy_port: int):
        self.proxyIp = proxy_ip
        self.proxyPort = proxy_port
        self.proxyServer = f"{proxy_ip}:{proxy_port}"

    def launchChromeWithProxy(
        self, url: Optional[str] = None
    ) -> bool:
        """启动 Chrome 浏览器并设置代理"""

        chromeArgs = [
            f"--proxy-server={self.proxyServer}",
            "--no-first-run",
            "--disable-extensions",
            "--disable-plugins",
            "--disable-translate"
        ]

        if url:
            chromeArgs.append(url)

        if sys.platform == "win32":
            chromePaths = [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
            ]
        else:
            chromePaths = [
                "google-chrome",
                "chrome",
                "google-chrome-stable"
            ]

        for path in chromePaths:
            try:
                executable = (
                    path if os.path.isfile(path)
                    else shutil.which(path)
                )

                if not executable:
                    continue

                subprocess.Popen([executable] + chromeArgs)

                print(
                    f"Chrome启动成功，使用代理：{self.proxyServer}"
                )
                return True

            except OSError as e:
                print(f"启动 Chrome 失败：{e}")

        return False

    def launchEdgeWithProxy(
        self, url: Optional[str] = None
    ) -> bool:
        """启动 Edge 浏览器并设置代理"""

        edgeArgs = [
            f"--proxy-server=http://{self.proxyServer}",
            "--proxy-bypass-list=<-loopback>"
        ]

        if url:
            edgeArgs.append(url)

        if sys.platform == "win32":
            edgePaths = [
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
            ]
        else:
            edgePaths = [
                "microsoft-edge",
                "msedge"
            ]

        for path in edgePaths:
            try:
                executable = (
                    path if os.path.isfile(path)
                    else shutil.which(path)
                )

                if not executable:
                    continue

                subprocess.Popen([executable] + edgeArgs)

                print(
                    f"Edge启动成功，使用代理：{self.proxyServer}"
                )
                return True

            except OSError as e:
                print(f"启动 Edge 失败：{e}")

        return False

    def launchBrowserWithProxy(
        self,
        browserType: str = "auto",
        url: Optional[str] = None
    ) -> bool:
        """启动带代理的浏览器"""

        browserType = browserType.lower()

        if browserType == "chrome":
            return self.launchChromeWithProxy(url)

        elif browserType == "edge":
            return self.launchEdgeWithProxy(url)

        elif browserType == "auto":
            return (
                self.launchEdgeWithProxy(url)
                or self.launchChromeWithProxy(url)
            )

        return False
