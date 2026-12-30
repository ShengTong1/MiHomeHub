# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""关于对话框：项目信息、功能简介与上游依赖致谢。"""

from PySide6.QtCore import QSize, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import QLabel, QPushButton, QSizePolicy, QVBoxLayout

import qtawesome as qta

from mihomehub import APP_NAME, UPDATE_REPOSITORY, __version__
from mihomehub.ui.overlay_dialog import OverlayDialog
from mihomehub.ui.si_theme import SiColors

GITHUB_URL = f"https://github.com/{UPDATE_REPOSITORY}"
UPSTREAM_URL = "https://github.com/huanyuejue/MiHome-Windows"
MIJIA_API_URL = "https://github.com/Do1e/mijia-api"


class AboutDialog(OverlayDialog):
    PANEL_TONE = 2
    """关于：遮罩 + 居中面板，与设置页同款观感。

    api_version 是上游 mijiaAPI 的实际安装版本（由适配层实时提供，
    见 MijiaService.api_version），与本地版本号同行展示便于排查兼容性。
    """

    def __init__(self, parent=None, api_version: str = ""):
        super().__init__(parent)
        self.setWindowTitle("关于")

        panel = self._panel
        panel.setFixedSize(440, 438)

        # 右上角关闭叉：关于页此前没有任何关闭入口，只能靠点遮罩，
        # 用户容易误以为“打不开也关不掉”。
        self._close_top = self._make_close_button()
        self._close_top.setParent(panel)
        self._close_top.move(panel.width() - 36, 8)
        self._close_top.raise_()

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(28, 24, 28, 20)
        lay.setSpacing(14)

        # ---- 标题 + 版本 ----
        self._title_label = QLabel(APP_NAME)
        self._title_label.setFont(QFont("Microsoft YaHei UI", 14, QFont.Weight.DemiBold))
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self._title_label)

        version_text = f"版本 v{__version__}"
        if api_version:
            version_text += f" | mijiaAPI {api_version}"
        self._version_label = QLabel(version_text)
        self._version_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self._version_label)

        # ---- 功能简介 ----
        self._intro_label = QLabel(
            "在 Windows 上查看米家设备与房间，使用托盘和桌面挂件快捷控制。"
            "定时任务由本机调度，文字指令通过在线小爱音箱交给小米云处理。")
        self._intro_label.setWordWrap(True)
        lay.addWidget(self._intro_label)
        lay.addSpacing(2)

        # ---- 上游依赖：mijiaAPI ----
        self._dep_title_label = QLabel("版权与开源致谢")
        dep_title_font = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
        self._dep_title_label.setFont(dep_title_font)
        self._dep_title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self._dep_title_label)

        self._dep_label = QLabel()
        self._dep_label.setWordWrap(True)
        self._dep_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._dep_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction)
        self._dep_label.setOpenExternalLinks(True)
        lay.addWidget(self._dep_label)

        lay.addStretch(1)

        # ---- 底部：检测更新 + GitHub 入口（上下堆叠）----
        btn_col = QVBoxLayout()
        btn_col.setSpacing(10)
        # 暂不提供手动更新入口，更新来源与仓库按钮共用 UPDATE_REPOSITORY。
        self._github_btn = QPushButton(f" {UPDATE_REPOSITORY}")
        self._github_btn.setToolTip(GITHUB_URL)
        self._github_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._github_btn.setIcon(qta.icon("mdi.github", color=SiColors.TEXT_PRIMARY))
        self._github_btn.setIconSize(QSize(20, 20))
        self._github_btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._github_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_URL)))
        btn_col.addWidget(self._github_btn, alignment=Qt.AlignHCenter)
        self._close_btn_bottom = QPushButton("关闭")
        self._close_btn_bottom.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn_bottom.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._close_btn_bottom.clicked.connect(self.reject)
        btn_col.addWidget(self._close_btn_bottom, alignment=Qt.AlignHCenter)
        lay.addLayout(btn_col)

        self._apply_styles()

    def _apply_styles(self) -> None:
        """主题相关内联样式：构造与 retheme 共用。"""
        self._title_label.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        self._version_label.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;")
        self._intro_label.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 10pt;")
        self._dep_title_label.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        link = f'style="color: {SiColors.TEXT_PRIMARY}; text-decoration: underline"'
        self._dep_label.setText(
            f'© 2026 ShengTong1 · <a {link} href="{GITHUB_URL}/blob/main/LICENSE">GPL-3.0-or-later</a><br>'
            f'基于 <a {link} href="{UPSTREAM_URL}">huanyuejue/MiHome-Windows</a> 二次开发<br>'
            '© 2026 MiHome-Windows contributors<br>'
            f'设备接口 <a {link} href="{MIJIA_API_URL}">Do1e/mijiaAPI</a> · '
            f'<a {link} href="{GITHUB_URL}/blob/main/THIRD_PARTY_NOTICES.md">第三方声明</a>')
        self._dep_label.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 10pt;")
        btn_style = (
            f"QPushButton {{ background: {SiColors.SURFACE}; border: none;"
            f" border-radius: 8px; padding: 8px 18px; color: {SiColors.TEXT_PRIMARY}; }}"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}"
            f"QPushButton:disabled {{ color: {SiColors.TEXT_FAINT}; }}")
        self._github_btn.setStyleSheet(btn_style)
        self._github_btn.setIcon(qta.icon("mdi.github", color=SiColors.TEXT_PRIMARY))
        self._close_btn_bottom.setStyleSheet(btn_style)

    def retheme(self) -> None:
        """主题切换：重设面板底色与全部内联样式。"""
        super().retheme()
        self._apply_styles()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_overlay()
        # 面板居中放置
        x = (self.width() - self._panel.width()) // 2
        y = (self.height() - self._panel.height()) // 2
        self._panel.move(x, y)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._fill_parent_window():
            self.raise_()
            self._fade_in()
            return
        # 无可见父窗口（托盘路径）：铺满可用屏幕
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.availableGeometry())
        self.raise_()
        self._fade_in()
