from __future__ import annotations

import ctypes
import ctypes.wintypes
import re
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QAbstractNativeEventFilter, QEasingCurve, QIODeviceBase, QPropertyAnimation, QRegularExpression, QSettings, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QTextCursor
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QKeySequenceEdit,
    QLayout,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSizePolicy,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)


class ElidedComboBox(QComboBox):
    """在当前显示区域不足时用省略号显示选中项。"""

    def paintEvent(self, event) -> None:
        painter = QStylePainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        edit_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        )
        option.currentText = self.fontMetrics().elidedText(
            self.currentText(),
            Qt.TextElideMode.ElideRight,
            max(0, edit_rect.width() - 6),
        )
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
        painter.end()


class KbdLlHookStruct(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.wintypes.DWORD),
        ("scanCode", ctypes.wintypes.DWORD),
        ("flags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class WindowsHotkeyFilter(QAbstractNativeEventFilter):
    """Register a global Windows hotkey and emit a callback through Qt's event loop."""

    WM_HOTKEY = 0x0312
    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_WIN = 0x0008
    HOTKEY_ID = 0x534C
    WM_APP_HOTKEY = 0x8000 + 0x52
    WH_KEYBOARD_LL = 13
    WM_KEYDOWN = 0x0100
    WM_SYSKEYDOWN = 0x0104
    WM_KEYUP = 0x0101
    WM_SYSKEYUP = 0x0105

    def __init__(self, callback) -> None:
        super().__init__()
        self.callback = callback
        self.registered = False
        self.modifiers = 0
        self.key = 0
        self.window_handle = 0
        self.registration_mode = ""
        self.hook_handle = None
        self.hook_proc = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, ctypes.wintypes.WPARAM, ctypes.c_void_p
        )(self._keyboard_hook_callback)
        self.hotkey_down = False

    def nativeEventFilter(self, event_type, message):
        if event_type in ("windows_generic_MSG", "windows_dispatcher_MSG") and message:
            msg = ctypes.cast(int(message), ctypes.POINTER(ctypes.wintypes.MSG)).contents
            if msg.message in (self.WM_HOTKEY, self.WM_APP_HOTKEY):
                if msg.wParam == self.HOTKEY_ID:
                    self.callback()
                    return True, 0
        return False, 0

    @staticmethod
    def _qt_key_to_windows_vk(qt_key: int) -> int:
        # Qt 的功能键值带有 0x01000000 偏移，Windows RegisterHotKey 需要 VK_* 值。
        if 0x01000030 <= qt_key <= 0x01000047:  # F1-F24
            return 0x70 + (qt_key - 0x01000030)
        if 0x30 <= qt_key <= 0x39 or 0x41 <= qt_key <= 0x5A:
            return qt_key
        common_keys = {
            0x20: 0x20,  # Space
            0x01000004: 0x08,  # Backspace
            0x01000005: 0x09,  # Tab
            0x01000012: 0x1B,  # Escape
            0x01000013: 0x0D,  # Return
            0x01000014: 0x0D,  # Enter
            0x01000001: 0x21,  # PageUp
            0x01000002: 0x22,  # PageDown
            0x01000010: 0x24,  # Home
            0x01000011: 0x23,  # End
            0x01000016: 0x25,  # Left
            0x01000015: 0x26,  # Up
            0x01000017: 0x27,  # Right
            0x01000018: 0x28,  # Down
            0x01000007: 0x2D,  # Insert
            0x01000008: 0x2E,  # Delete
        }
        return common_keys.get(qt_key, 0)

    def register(self, key_sequence: QKeySequence, window_handle: int) -> tuple[bool, str]:
        self.unregister()
        if key_sequence.isEmpty():
            return False, "快捷键不能为空"
        combination = key_sequence[0]
        qt_key = int(combination.key())
        key = self._qt_key_to_windows_vk(qt_key)
        modifiers = combination.keyboardModifiers()
        if not key:
            return False, "快捷键中的按键暂不支持"
        modifier_value = 0
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            modifier_value |= self.MOD_CONTROL
        if modifiers & Qt.KeyboardModifier.AltModifier:
            modifier_value |= self.MOD_ALT
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            modifier_value |= self.MOD_SHIFT
        if modifiers & Qt.KeyboardModifier.MetaModifier:
            modifier_value |= self.MOD_WIN
        if modifier_value == 0:
            return False, "快捷键至少需要包含 Ctrl、Alt、Shift 或 Win"
        if sys.platform != "win32":
            return False, "全局快捷键仅支持 Windows"
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.RegisterHotKey.argtypes = [
            ctypes.wintypes.HWND, ctypes.wintypes.INT, ctypes.wintypes.UINT, ctypes.wintypes.UINT
        ]
        user32.RegisterHotKey.restype = ctypes.wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.INT]
        user32.UnregisterHotKey.restype = ctypes.wintypes.BOOL
        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int, type(self.hook_proc), ctypes.wintypes.HMODULE, ctypes.wintypes.DWORD
        ]
        user32.SetWindowsHookExW.restype = ctypes.wintypes.HHOOK
        user32.UnhookWindowsHookEx.argtypes = [ctypes.wintypes.HHOOK]
        user32.UnhookWindowsHookEx.restype = ctypes.wintypes.BOOL
        user32.PostMessageW.argtypes = [
            ctypes.wintypes.HWND, ctypes.wintypes.UINT, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM
        ]
        user32.PostMessageW.restype = ctypes.wintypes.BOOL
        user32.CallNextHookEx.argtypes = [
            ctypes.wintypes.HHOOK, ctypes.c_int, ctypes.wintypes.WPARAM, ctypes.c_void_p
        ]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        kernel32.GetModuleHandleW.argtypes = [ctypes.wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = ctypes.wintypes.HMODULE
        if not window_handle:
            return False, "窗口句柄尚未准备好"
        self.modifiers = modifier_value
        self.key = key
        self.window_handle = window_handle

        # 统一使用低级键盘钩子。这样 Alt+F2 等可能被系统或其他程序占用的组合，
        # 也能和普通快捷键使用同一套逻辑。
        hook = user32.SetWindowsHookExW(
            self.WH_KEYBOARD_LL,
            self.hook_proc,
            kernel32.GetModuleHandleW(None),
            0,
        )
        if not hook:
            self.window_handle = 0
            return False, "快捷键注册失败，可能已被其他程序占用"
        self.hook_handle = hook
        self.registration_mode = "low_level_hook"
        self.registered = True
        return True, ""

    def _keyboard_hook_callback(self, n_code, w_param, l_param):
        if n_code >= 0 and self.registered and self.registration_mode == "low_level_hook":
            event = ctypes.cast(l_param, ctypes.POINTER(KbdLlHookStruct)).contents
            if event.vkCode == self.key:
                if w_param in (self.WM_KEYDOWN, self.WM_SYSKEYDOWN) and not self.hotkey_down:
                    user32 = ctypes.windll.user32
                    current_modifiers = 0
                    if user32.GetAsyncKeyState(0x11) & 0x8000:
                        current_modifiers |= self.MOD_CONTROL
                    if user32.GetAsyncKeyState(0x12) & 0x8000:
                        current_modifiers |= self.MOD_ALT
                    if user32.GetAsyncKeyState(0x10) & 0x8000:
                        current_modifiers |= self.MOD_SHIFT
                    if user32.GetAsyncKeyState(0x5B) & 0x8000 or user32.GetAsyncKeyState(0x5C) & 0x8000:
                        current_modifiers |= self.MOD_WIN
                    if current_modifiers & self.modifiers == self.modifiers:
                        self.hotkey_down = True
                        # 低级钩子运行在本程序的 Qt 消息线程中，直接切换窗口状态，
                        # 避免自定义 Windows 消息在 PySide 打包程序中丢失。
                        self.callback()
                        return 1
                elif w_param in (self.WM_KEYUP, self.WM_SYSKEYUP):
                    self.hotkey_down = False
        return ctypes.windll.user32.CallNextHookEx(
            self.hook_handle, n_code, w_param, ctypes.c_void_p(l_param)
        )

    def unregister(self) -> None:
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            if self.registration_mode == "register_hotkey" and self.registered:
                user32.UnregisterHotKey(ctypes.wintypes.HWND(self.window_handle), self.HOTKEY_ID)
            if self.hook_handle:
                user32.UnhookWindowsHookEx(self.hook_handle)
        self.registered = False
        self.registration_mode = ""
        self.hook_handle = None
        self.window_handle = 0
        self.hotkey_down = False



class SerialLogWindow(QMainWindow):
    """柔和、简洁的串口日志工具主窗口。"""

    notice = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self.serial_port = QSerialPort(self)
        self.receive_buffer = bytearray()
        self.partial_receive_timer = QTimer(self)
        self.partial_receive_timer.setSingleShot(True)
        self.partial_receive_timer.setInterval(30)
        self.partial_receive_timer.timeout.connect(self.flush_partial_receive_buffer)
        self.last_ports: list[str] = []
        self.user_scrolling_paused = False
        self.is_closing = False
        self.status_animation = None
        self.status_opacity = None
        self.open_glow = None
        self.glow_animation = None
        self.hero_glow = None
        self.hero_animation = None
        self.intro_animation = None
        self.intro_opacity = None
        self.hotkey_filter = WindowsHotkeyFilter(self.toggle_window_visibility)
        QApplication.instance().installNativeEventFilter(self.hotkey_filter)
        self.settings = QSettings("SerialLogTool", "SerialLogTool")
        self.saved_port_name = ""

        self.setWindowTitle("串口日志工具")
        self.resize(1120, 760)
        self.setMinimumSize(900, 600)
        self._build_ui()
        self._apply_style()
        self._connect_signals()
        self._load_defaults()
        self.refresh_ports()
        QTimer.singleShot(80, self._start_intro_animation)

        self.port_refresh_timer = QTimer(self)
        self.port_refresh_timer.setInterval(2000)
        self.port_refresh_timer.timeout.connect(self.refresh_ports)
        self.port_refresh_timer.start()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralWidget")
        self.setCentralWidget(central)
        shell = QVBoxLayout(central)
        shell.setContentsMargins(14, 14, 14, 12)
        shell.setSpacing(0)

        content_splitter = QSplitter(Qt.Orientation.Horizontal)
        content_splitter.setObjectName("contentSplitter")
        content_splitter.setChildrenCollapsible(False)
        content_splitter.setHandleWidth(8)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(260)
        sidebar.setMaximumWidth(520)
        sidebar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(14, 16, 14, 14)
        sidebar_layout.setSpacing(9)

        brand_row = QHBoxLayout()
        brand_mark = QLabel("S")
        brand_mark.setObjectName("brandMark")
        brand_name = QLabel("SerialLog")
        brand_name.setObjectName("brandName")
        brand_row.addWidget(brand_mark)
        brand_row.addWidget(brand_name)
        brand_row.addStretch()
        sidebar_layout.addLayout(brand_row)
        brand_subtitle = QLabel("串口日志工作台")
        brand_subtitle.setObjectName("brandSubtitle")
        sidebar_layout.addWidget(brand_subtitle)
        sidebar_layout.addSpacing(10)

        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("sidebarScroll")
        self.sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        settings_content = QWidget()
        settings_content.setObjectName("sidebarSettings")
        settings_content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        settings_stack = QVBoxLayout(settings_content)
        settings_stack.setContentsMargins(4, 2, 10, 10)
        settings_stack.setSpacing(14)
        settings_stack.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)
        sidebar_layout.addWidget(self.sidebar_scroll, 1)

        def make_setting_pair(label_text: str, control: QWidget) -> QWidget:
            pair = QWidget()
            pair_layout = QHBoxLayout(pair)
            pair_layout.setContentsMargins(0, 0, 0, 0)
            pair_layout.setSpacing(6)
            label = QLabel(label_text)
            label.setObjectName("settingLabel")
            label.setFixedWidth(48)
            pair_layout.addWidget(label)
            pair_layout.addWidget(control, 1)
            return pair

        settings_group = QGroupBox("连接参数")
        settings_layout = QVBoxLayout(settings_group)
        settings_layout.setContentsMargins(12, 18, 12, 12)
        settings_layout.setSpacing(7)

        self.port_combo = ElidedComboBox()
        self.refresh_ports_button = QPushButton("刷新串口")
        self.refresh_ports_button.setObjectName("secondaryButton")
        self.refresh_ports_button.setToolTip("立即刷新可用串口")
        self.open_button = QPushButton("打开串口")
        self.open_button.setObjectName("primaryButton")
        self.open_glow = QGraphicsDropShadowEffect(self.open_button)
        self.open_glow.setBlurRadius(26)
        self.open_glow.setOffset(0, 0)
        self.open_glow.setColor(QColor(91, 166, 214, 105))
        self.open_button.setGraphicsEffect(self.open_glow)
        self.port_status = QLabel("未连接")
        self.port_status.setObjectName("statusPill")
        self.status_opacity = QGraphicsOpacityEffect(self.port_status)
        self.status_opacity.setOpacity(1.0)
        self.port_status.setGraphicsEffect(self.status_opacity)

        self.baud_combo = ElidedComboBox()
        self.baud_combo.addItems(["9600", "19200", "38400", "57600", "115200", "230400", "460800", "921600", "1000000"])
        self.baud_combo.setCurrentText("115200")
        self.data_bits_combo = ElidedComboBox()
        self.data_bits_combo.addItems(["5", "6", "7", "8"])
        self.data_bits_combo.setCurrentText("8")
        self.parity_combo = ElidedComboBox()
        self.parity_combo.addItems(["None", "Even", "Odd", "Mark", "Space"])
        self.stop_bits_combo = ElidedComboBox()
        self.stop_bits_combo.addItems(["1", "1.5", "2"])
        self.encoding_combo = ElidedComboBox()
        self.encoding_combo.addItems(["utf-8", "gbk", "ascii", "latin-1"])
        self.encoding_combo.setCurrentText("utf-8")
        self.window_hotkey_edit = QKeySequenceEdit()
        self.window_hotkey_edit.setToolTip("设置全局快捷键，在程序最小化或后台运行时也可以显示/最小化窗口")

        settings_layout.addWidget(make_setting_pair("串口", self.port_combo))
        settings_layout.addWidget(self.refresh_ports_button)
        settings_layout.addWidget(make_setting_pair("波特率", self.baud_combo))
        settings_layout.addWidget(make_setting_pair("数据位", self.data_bits_combo))
        settings_layout.addWidget(make_setting_pair("校验位", self.parity_combo))
        settings_layout.addWidget(make_setting_pair("停止位", self.stop_bits_combo))
        settings_layout.addWidget(make_setting_pair("编码", self.encoding_combo))
        connection_row = QHBoxLayout()
        connection_row.setContentsMargins(0, 0, 0, 0)
        connection_row.addWidget(self.open_button, 1)
        connection_row.addWidget(self.port_status)
        settings_layout.addLayout(connection_row)
        self._add_shadow(settings_group, blur_radius=18, y_offset=4, alpha=20)
        settings_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        settings_stack.addWidget(settings_group)

        save_group = QGroupBox("保存日志")
        save_layout = QFormLayout(save_group)
        save_layout.setContentsMargins(12, 18, 12, 12)
        save_layout.setVerticalSpacing(7)
        self.save_folder_edit = QLineEdit()
        self.save_folder_edit.setPlaceholderText("保存文件夹")
        self.choose_folder_button = QPushButton("选择")
        self.choose_folder_button.setObjectName("secondaryButton")
        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.addWidget(self.save_folder_edit, 1)
        folder_row.addWidget(self.choose_folder_button)
        self.file_name_edit = QLineEdit("log.txt")
        save_layout.addRow("文件夹", folder_row)
        save_layout.addRow("文件名", self.file_name_edit)
        self.save_button = QPushButton("保存当前显示日志")
        self.save_button.setObjectName("primaryButton")
        save_layout.addRow("", self.save_button)
        self._add_shadow(save_group, blur_radius=18, y_offset=4, alpha=20)
        save_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        settings_stack.addWidget(save_group)

        hotkey_group = QGroupBox("快捷键")
        hotkey_layout = QVBoxLayout(hotkey_group)
        hotkey_layout.setContentsMargins(12, 18, 12, 12)
        hotkey_label = QLabel("全局显示 / 最小化")
        hotkey_label.setObjectName("mutedText")
        hotkey_layout.addWidget(hotkey_label)
        hotkey_layout.addWidget(self.window_hotkey_edit)
        self._add_shadow(hotkey_group, blur_radius=18, y_offset=4, alpha=20)
        hotkey_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        settings_stack.addWidget(hotkey_group)
        settings_stack.addStretch()
        self.sidebar_scroll.setWidget(settings_content)

        sidebar_tip = QLabel("实时串口  ·  接收、过滤、发送和保存日志")
        sidebar_tip.setObjectName("sidebarTipText")
        sidebar_tip.setWordWrap(True)
        sidebar_layout.addWidget(sidebar_tip)
        version = QLabel("SerialLog  ·  Windows")
        version.setObjectName("versionLabel")
        sidebar_layout.addWidget(version)
        content_splitter.addWidget(sidebar)

        workspace = QWidget()
        workspace.setObjectName("workspace")
        root = QVBoxLayout(workspace)
        root.setContentsMargins(6, 4, 8, 0)
        root.setSpacing(12)
        content_splitter.addWidget(workspace)
        content_splitter.setStretchFactor(0, 0)
        content_splitter.setStretchFactor(1, 1)
        content_splitter.setSizes([318, 760])
        shell.addWidget(content_splitter)

        topbar = QFrame()
        topbar.setObjectName("topbar")
        top_layout = QHBoxLayout(topbar)
        top_layout.setContentsMargins(16, 10, 16, 10)
        breadcrumb = QLabel("SerialLog  /  日志监视")
        breadcrumb.setObjectName("breadcrumb")
        top_layout.addWidget(breadcrumb)
        top_layout.addStretch()
        top_status = QLabel("● 本地运行")
        top_status.setObjectName("topStatus")
        top_layout.addWidget(top_status)
        self.top_hotkey_hint = QLabel("快捷键  Ctrl+Alt+S")
        self.top_hotkey_hint.setObjectName("topHint")
        top_layout.addWidget(self.top_hotkey_hint)
        root.addWidget(topbar)

        welcome_row = QHBoxLayout()
        welcome_text = QVBoxLayout()
        welcome_title = QLabel("串口日志监视")
        welcome_title.setObjectName("titleLabel")
        welcome_subtitle = QLabel("右侧查看日志，左侧管理连接、过滤、保存和快捷键")
        welcome_subtitle.setObjectName("subtitleLabel")
        welcome_text.addWidget(welcome_title)
        welcome_text.addWidget(welcome_subtitle)
        welcome_row.addLayout(welcome_text)
        welcome_row.addStretch()
        live_hint = QLabel("● LIVE SERIAL")
        live_hint.setObjectName("liveHint")
        welcome_row.addWidget(live_hint, 0, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(welcome_row)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)
        for title_text, value_text, object_name in (
            ("连接状态", "未连接", "statValueNeutral"),
            ("显示日志", "0", "statValueBlue"),
            ("当前编码", "UTF-8", "statValuePurple"),
            ("保存位置", "桌面 / log.txt", "statValueGreen"),
        ):
            card = QFrame()
            card.setObjectName("statCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(14, 11, 14, 11)
            card_layout.setSpacing(3)
            label = QLabel(title_text)
            label.setObjectName("statLabel")
            value = QLabel(value_text)
            value.setObjectName(object_name)
            if title_text == "连接状态":
                self.connection_stat_value = value
            elif title_text == "显示日志":
                self.log_stat_value = value
            elif title_text == "当前编码":
                self.encoding_stat_value = value
            else:
                self.save_stat_value = value
            card_layout.addWidget(label)
            card_layout.addWidget(value)
            stats_row.addWidget(card, 1)
            self._add_shadow(card, blur_radius=16, y_offset=3, alpha=18)
        root.addLayout(stats_row)

        log_card = QFrame()
        log_card.setObjectName("card")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(16, 14, 16, 14)
        log_layout.setSpacing(10)
        filter_row = QHBoxLayout()
        filter_title = QLabel("接收日志")
        filter_title.setObjectName("sectionTitle")
        filter_hint = QLabel("按换行实时显示 · 多个前缀用逗号分隔")
        filter_hint.setObjectName("mutedText")
        self.filter_checkbox = QCheckBox("前缀过滤")
        self.filter_prefix_edit = QLineEdit()
        self.filter_prefix_edit.setPlaceholderText("例如 [GPS], [HTTP]")
        self.filter_prefix_edit.setToolTip("可填写多个前缀，用逗号或分号分隔，例如 [GPS], [HTTP]")
        self.filter_prefix_edit.setMaximumWidth(240)
        self.clear_button = QPushButton("清空")
        self.clear_button.setObjectName("secondaryButton")
        self.pause_button = QPushButton("暂停滚动")
        self.pause_button.setObjectName("secondaryButton")
        filter_row.addWidget(filter_title)
        filter_row.addWidget(filter_hint)
        filter_row.addStretch()
        filter_row.addWidget(self.filter_checkbox)
        filter_row.addWidget(self.filter_prefix_edit)
        filter_row.addWidget(self.clear_button)
        filter_row.addWidget(self.pause_button)
        log_layout.addLayout(filter_row)

        self.log_output = QPlainTextEdit()
        self.log_output.setObjectName("logOutput")
        self.log_output.setReadOnly(True)
        self.log_output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_output.setFont(QFont("Consolas", 10))
        self.log_output.setPlaceholderText("打开串口后，接收到的日志会显示在这里")
        log_layout.addWidget(self.log_output, 1)

        send_group = QGroupBox("发送日志")
        send_layout = QVBoxLayout(send_group)
        preset_row = QHBoxLayout()
        preset_label = QLabel("预设")
        preset_label.setObjectName("mutedText")
        self.send_preset_combo = ElidedComboBox()
        self.send_preset_combo.setMinimumWidth(150)
        self.send_preset_combo.setPlaceholderText("选择发送指令")
        self.preset_name_edit = QLineEdit()
        self.preset_name_edit.setPlaceholderText("预设名称")
        self.preset_name_edit.setMaximumWidth(150)
        self.save_preset_button = QPushButton("保存预设")
        self.save_preset_button.setObjectName("secondaryButton")
        self.delete_preset_button = QPushButton("删除")
        self.delete_preset_button.setObjectName("secondaryButton")
        preset_row.addWidget(preset_label)
        preset_row.addWidget(self.send_preset_combo, 1)
        preset_row.addWidget(self.preset_name_edit)
        preset_row.addWidget(self.save_preset_button)
        preset_row.addWidget(self.delete_preset_button)
        send_layout.addLayout(preset_row)
        send_row = QHBoxLayout()
        self.send_input = QLineEdit()
        self.send_input.setPlaceholderText("输入要发送的文本")
        self.line_ending_combo = ElidedComboBox()
        self.line_ending_combo.addItems(["无换行", "LF (\\n)", "CRLF (\\r\\n)"])
        self.send_button = QPushButton("发送")
        self.send_button.setObjectName("primaryButton")
        send_row.addWidget(self.send_input, 1)
        send_row.addWidget(self.line_ending_combo)
        send_row.addWidget(self.send_button)
        send_layout.addLayout(send_row)
        log_layout.addWidget(send_group)
        self._add_shadow(send_group, blur_radius=18, y_offset=4, alpha=20)
        self._add_shadow(log_card, blur_radius=22, y_offset=5, alpha=25)
        root.addWidget(log_card, 1)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("就绪")

    def _add_shadow(self, widget: QWidget, blur_radius: int = 18, y_offset: int = 4, alpha: int = 24) -> None:
        shadow = QGraphicsDropShadowEffect(widget)
        shadow.setBlurRadius(blur_radius)
        shadow.setOffset(0, y_offset)
        shadow.setColor(QColor(46, 71, 89, alpha))
        widget.setGraphicsEffect(shadow)

    def _start_intro_animation(self) -> None:
        # 保留顶部光晕动画，主窗口使用稳定的不透明渲染，避免部分系统下控件消失。
        if self.hero_glow is not None:
            self.hero_animation = QPropertyAnimation(self.hero_glow, b"blurRadius", self)
            self.hero_animation.setDuration(2100)
            self.hero_animation.setStartValue(22)
            self.hero_animation.setEndValue(36)
            self.hero_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
            self.hero_animation.setLoopCount(-1)
            self.hero_animation.start()

    def _set_open_button_glow(self, connected: bool) -> None:
        if self.open_glow is None:
            return
        if self.glow_animation is not None:
            self.glow_animation.stop()
        if connected:
            self.open_glow.setColor(QColor(68, 188, 157, 130))
            self.glow_animation = QPropertyAnimation(self.open_glow, b"blurRadius", self)
            self.glow_animation.setDuration(1350)
            self.glow_animation.setStartValue(18)
            self.glow_animation.setEndValue(31)
            self.glow_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
            self.glow_animation.setLoopCount(-1)
            self.glow_animation.start()
        else:
            self.open_glow.setColor(QColor(91, 166, 214, 105))
            self.open_glow.setBlurRadius(21)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QWidget { color: #294354; font-size: 13px; }
            QMainWindow { background: #edf4f8; }
            #centralWidget { background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1, stop: 0 #f7fbfd, stop: 0.48 #edf6fa, stop: 1 #f0eff9); }
            #sidebar { background: #ffffff; border: 1px solid #e3edf1; border-radius: 18px; }
            #brandMark { background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1, stop: 0 #65c7de, stop: 1 #9b8fdf); color: white; border-radius: 11px; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; font-size: 18px; font-weight: 900; qproperty-alignment: AlignCenter; }
            #brandName { color: #263f50; font-size: 18px; font-weight: 900; }
            #brandSubtitle { color: #91a6b1; font-size: 11px; padding-left: 2px; }
            #sidebarTip { background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1, stop: 0 #effafe, stop: 1 #f4f0ff); border: 1px solid #e2edf3; border-radius: 13px; }
            #tipTitle { color: #3c7488; font-weight: 800; }
            #tipText { color: #78939f; font-size: 11px; line-height: 1.35; }
            #sidebarTipText { color: #91a6b1; font-size: 10px; padding: 3px 4px; }
            #versionLabel { color: #b0bdc4; font-size: 10px; padding-left: 4px; }
            #sidebarScroll, #sidebarSettings, #sidebarScroll > QWidget > QWidget { background: transparent; border: none; }
            #workspace { background: transparent; }
            #topbar { background: rgba(255,255,255,0.82); border: 1px solid #e7eff2; border-radius: 12px; }
            #breadcrumb { color: #78929e; font-size: 12px; }
            #topStatus { color: #3b9a7d; background: #edf9f4; border: 1px solid #ccebdd; border-radius: 8px; padding: 5px 9px; font-size: 11px; font-weight: 700; }
            #topHint { color: #879ba5; font-size: 11px; padding-left: 6px; }
            #titleLabel { color: #24495d; font-size: 25px; font-weight: 900; }
            #subtitleLabel { color: #7895a2; font-size: 13px; }
            #liveHint { color: #278c78; font-size: 11px; font-weight: 800; letter-spacing: 1px; padding: 6px 10px; border: 1px solid #a4ddce; border-radius: 8px; background: #e2faf3; }
            #statCard { background: rgba(255,255,255,0.92); border: 1px solid #e2edf1; border-radius: 13px; }
            #statLabel { color: #8aa0aa; font-size: 11px; }
            #statValueNeutral, #statValueBlue, #statValuePurple, #statValueGreen { font-size: 18px; font-weight: 900; }
            #statValueNeutral { color: #5f7884; }
            #statValueBlue { color: #398db0; }
            #statValuePurple { color: #8374b9; }
            #statValueGreen { color: #4c9a7f; }
            #card, QGroupBox { background: rgba(255,255,255,0.96); border: 1px solid #e1ebef; border-radius: 15px; }
            QGroupBox { margin-top: 8px; padding-top: 8px; font-weight: 800; color: #4b7183; }
            QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 7px; color: #5d8294; background: #f1f8fa; }
            #cardTitle { color: #3c687a; font-size: 14px; font-weight: 900; }
            #settingLabel { color: #6d8995; font-size: 12px; font-weight: 600; }
            QComboBox, QLineEdit, QSpinBox, QKeySequenceEdit { background: #ffffff; color: #294354; border: 1px solid #cfdee5; border-radius: 8px; padding: 6px 8px; min-height: 18px; }
            QComboBox { background: #f8fcfd; padding-right: 24px; }
            QComboBox:hover { border: 1px solid #b8dbe6; background: #fbfeff; }
            QComboBox:focus { border: 1px solid #9bcddd; background: #ffffff; }
            QComboBox::drop-down { width: 24px; border: 0; border-left: 1px solid #e3eef2; background: transparent; }
            QComboBox::drop-down:hover { background: #edf7fa; border-top-right-radius: 8px; border-bottom-right-radius: 8px; }
            QComboBox QAbstractItemView { background: #ffffff; color: #294354; selection-background-color: #e4f4f8; selection-color: #294354; border: 1px solid #c8dfe7; border-radius: 8px; padding: 4px; outline: 0; }
            QLineEdit:hover, QSpinBox:hover, QKeySequenceEdit:hover { border: 1px solid #94cbe0; background: #ffffff; }
            QLineEdit:focus, QSpinBox:focus, QKeySequenceEdit:focus { border: 1px solid #76bad8; background: #ffffff; }
            QPushButton { border: 0; border-radius: 9px; padding: 7px 13px; min-height: 18px; font-weight: 700; }
            QPushButton:pressed { padding-top: 9px; padding-bottom: 5px; }
            #primaryButton { background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1, stop: 0 #69c3df, stop: 0.52 #7fa9e6, stop: 1 #ad98dc); color: white; font-weight: 800; border: 1px solid #ffffff; }
            #primaryButton:hover { background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1, stop: 0 #7bd2e8, stop: 0.52 #91b9ef, stop: 1 #bda9e6); }
            #primaryButton:disabled { background: #c9d8df; color: #718895; border-color: #e4edf0; }
            #secondaryButton { background: #eef7fa; color: #557586; border: 1px solid #d2e4eb; }
            #secondaryButton:hover { background: #dcf0f7; color: #315d70; border-color: #a9d0df; }
            #statusPill { background: #edf8fb; color: #5c8b9d; border: 1px solid #c4e1e9; border-radius: 10px; padding: 5px 10px; font-weight: 700; }
            #sectionTitle { font-size: 15px; font-weight: 900; color: #365f73; }
            #mutedText { color: #94a7b0; font-size: 11px; }
            #logOutput { background: #fcfeff; color: #294354; border: 1px solid #d3e4eb; border-radius: 11px; padding: 8px; selection-background-color: #c7e9f4; selection-color: #1f475b; }
            QCheckBox { spacing: 6px; color: #557586; }
            QCheckBox::indicator { width: 15px; height: 15px; border-radius: 4px; border: 1px solid #b3cfda; background: #ffffff; }
            QCheckBox::indicator:checked { background: #74c9d7; border-color: #55aabb; }
            QStatusBar { color: #7594a2; background: #ffffff; border-top: 1px solid #dce8ed; }
            QScrollBar:vertical { background: #e5f1f6; width: 11px; margin: 2px; border-radius: 5px; }
            QScrollBar::handle:vertical { background: #b3d6e2; border-radius: 5px; min-height: 24px; }
            QScrollBar::handle:vertical:hover { background: #82bfd2; }
            QSplitter::handle { background: #e5eef2; width: 8px; }
            """
        )

    def _connect_signals(self) -> None:
        self.refresh_ports_button.clicked.connect(self.refresh_ports)
        self.open_button.clicked.connect(self.toggle_serial)
        self.clear_button.clicked.connect(self.clear_log_output)
        self.pause_button.clicked.connect(self.toggle_pause)
        self.send_button.clicked.connect(self.send_text)
        self.send_input.returnPressed.connect(self.send_text)
        self.send_preset_combo.currentIndexChanged.connect(self.apply_send_preset)
        self.save_preset_button.clicked.connect(self.save_send_preset)
        self.delete_preset_button.clicked.connect(self.delete_send_preset)
        self.choose_folder_button.clicked.connect(self.choose_save_folder)
        self.save_button.clicked.connect(self.save_logs)
        self.serial_port.readyRead.connect(self.read_serial_data)
        self.serial_port.errorOccurred.connect(self.handle_serial_error)
        self.baud_combo.currentTextChanged.connect(self.update_baud_rate)
        self.window_hotkey_edit.keySequenceChanged.connect(self.update_global_hotkey)

    def _load_defaults(self) -> None:
        desktop = Path.home() / "Desktop"
        if not desktop.exists():
            desktop = Path.home()

        self.saved_port_name = self.settings.value("port", "", type=str)
        self.baud_combo.setCurrentText(self.settings.value("baud_rate", "115200", type=str))
        self.data_bits_combo.setCurrentText(self.settings.value("data_bits", "8", type=str))
        self.parity_combo.setCurrentText(self.settings.value("parity", "None", type=str))
        self.stop_bits_combo.setCurrentText(self.settings.value("stop_bits", "1", type=str))
        self.encoding_combo.setCurrentText(self.settings.value("encoding", "utf-8", type=str))
        self.filter_checkbox.setChecked(self.settings.value("filter_enabled", False, type=bool))
        self.filter_prefix_edit.setText(self.settings.value("filter_prefix", "", type=str))
        self.save_folder_edit.setText(self.settings.value("save_folder", str(desktop), type=str))
        self.file_name_edit.setText(self.settings.value("file_name", "log.txt", type=str))
        if hasattr(self, "save_stat_value"):
            self.save_stat_value.setText(f"{Path(self.save_folder_edit.text()).name} / {self.file_name_edit.text()}")
        self.line_ending_combo.setCurrentText(self.settings.value("line_ending", "无换行", type=str))
        saved_hotkey = self.settings.value("window_hotkey", "Ctrl+Alt+S", type=str)
        self.window_hotkey_edit.setKeySequence(QKeySequence.fromString(saved_hotkey))
        self.update_global_hotkey(self.window_hotkey_edit.keySequence())
        self.load_send_presets()

    def update_global_hotkey(self, key_sequence: QKeySequence) -> None:
        success, error = self.hotkey_filter.register(key_sequence, int(self.winId()))
        if success:
            self.settings.setValue("window_hotkey", key_sequence.toString(QKeySequence.SequenceFormat.PortableText))
            if hasattr(self, "top_hotkey_hint"):
                native_hotkey = key_sequence.toString(QKeySequence.SequenceFormat.NativeText) or "未设置"
                self.top_hotkey_hint.setText(f"快捷键  {native_hotkey}")
            self.statusBar().showMessage(
                f"显示/最小化快捷键：{key_sequence.toString(QKeySequence.SequenceFormat.NativeText)}",
                3000,
            )
        elif error:
            self.statusBar().showMessage(error, 5000)

    def toggle_window_visibility(self) -> None:
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
            self.raise_()
            self.activateWindow()
            self.show_notice("窗口已显示", "info")
        else:
            self.showMinimized()

    def refresh_ports(self) -> None:
        port_infos = list(QSerialPortInfo.availablePorts())
        available = [info.portName() for info in port_infos]
        current = self.port_combo.currentData() or self.port_combo.currentText()
        self.last_ports = available
        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        for info in port_infos:
            description = info.description().strip()
            display_name = f"{info.portName()}:{description}" if description else info.portName()
            self.port_combo.addItem(display_name, info.portName())
            self.port_combo.setItemData(self.port_combo.count() - 1, display_name, Qt.ItemDataRole.ToolTipRole)
        preferred = current or self.saved_port_name
        preferred_index = self.port_combo.findData(preferred)
        if preferred_index >= 0:
            self.port_combo.setCurrentIndex(preferred_index)
        self.port_combo.blockSignals(False)

        if self.serial_port.isOpen() and self.serial_port.portName() not in available:
            disconnected_name = self.serial_port.portName()
            self.serial_port.close()
            self.update_connection_ui(False)
            self.show_notice(f"串口 {disconnected_name} 已断开", "warning")
        elif not available and not self.serial_port.isOpen():
            self.port_status.setText("未发现串口")

    def toggle_serial(self) -> None:
        if self.serial_port.isOpen():
            self.serial_port.close()
            self.update_connection_ui(False)
            self.show_notice("串口已关闭", "info")
            return
        self.open_serial()

    def open_serial(self) -> None:
        port_name = (self.port_combo.currentData() or self.port_combo.currentText()).strip()
        if not port_name:
            self.show_notice("请先选择可用串口", "warning")
            return

        self.serial_port.setPortName(port_name)
        self.serial_port.setBaudRate(int(self.baud_combo.currentText()))
        self.serial_port.setDataBits({"5": QSerialPort.DataBits.Data5, "6": QSerialPort.DataBits.Data6, "7": QSerialPort.DataBits.Data7, "8": QSerialPort.DataBits.Data8}[self.data_bits_combo.currentText()])
        self.serial_port.setParity({"None": QSerialPort.Parity.NoParity, "Even": QSerialPort.Parity.EvenParity, "Odd": QSerialPort.Parity.OddParity, "Mark": QSerialPort.Parity.MarkParity, "Space": QSerialPort.Parity.SpaceParity}[self.parity_combo.currentText()])
        self.serial_port.setStopBits({"1": QSerialPort.StopBits.OneStop, "1.5": QSerialPort.StopBits.OneAndHalfStop, "2": QSerialPort.StopBits.TwoStop}[self.stop_bits_combo.currentText()])
        self.serial_port.setFlowControl(QSerialPort.FlowControl.NoFlowControl)

        if self.serial_port.open(QIODeviceBase.OpenModeFlag.ReadWrite):
            self.partial_receive_timer.stop()
            self.receive_buffer.clear()
            self.update_connection_ui(True)
            self.show_notice(f"已打开 {port_name}", "success")
        else:
            error_text = self.serial_port.errorString() or "无法打开串口"
            self.show_notice(f"打开失败：{error_text}", "error")

    def update_connection_ui(self, connected: bool) -> None:
        self.open_button.setText("关闭串口" if connected else "打开串口")
        self.port_status.setText("已连接" if connected else "未连接")
        if hasattr(self, "connection_stat_value"):
            self.connection_stat_value.setText("已连接" if connected else "未连接")
        self.port_status.setStyleSheet(
            "background: #e7f4ec; color: #32804f; border-radius: 10px; padding: 5px 10px;"
            if connected else
            "background: #edf3f6; color: #5c7482; border-radius: 10px; padding: 5px 10px;"
        )
        self.port_combo.setEnabled(not connected)
        # 波特率可以在串口打开后修改，并立即应用到当前连接。
        self.baud_combo.setEnabled(True)
        self.data_bits_combo.setEnabled(not connected)
        self.parity_combo.setEnabled(not connected)
        self.stop_bits_combo.setEnabled(not connected)
        self._set_open_button_glow(connected)
        if hasattr(self, "encoding_stat_value"):
            self.encoding_stat_value.setText(self.encoding_combo.currentText().upper())

    def update_baud_rate(self, baud_text: str) -> None:
        if not self.serial_port.isOpen() or not baud_text:
            return
        if self.serial_port.setBaudRate(int(baud_text)):
            self.settings.setValue("baud_rate", baud_text)
            self.show_notice(f"波特率已切换为 {baud_text}", "success")
        else:
            self.show_notice(f"波特率切换失败：{self.serial_port.errorString()}", "error")

    def read_serial_data(self) -> None:
        self.receive_buffer.extend(bytes(self.serial_port.readAll()))
        # 设备可能使用 LF、CRLF 或单独的 CR 作为日志分隔符。
        # 以最先出现的换行字节切分，并把 CRLF 当成同一个分隔符处理。
        while True:
            line_feed_index = self.receive_buffer.find(b"\n")
            carriage_return_index = self.receive_buffer.find(b"\r")
            separator_indexes = [index for index in (line_feed_index, carriage_return_index) if index >= 0]
            if not separator_indexes:
                break

            separator_index = min(separator_indexes)
            raw_line = bytes(self.receive_buffer[:separator_index])
            separator_end = separator_index + 1
            if (
                self.receive_buffer[separator_index:separator_end] == b"\r"
                and separator_end < len(self.receive_buffer)
                and self.receive_buffer[separator_end:separator_end + 1] == b"\n"
            ):
                separator_end += 1
            self.receive_buffer = self.receive_buffer[separator_end:]
            self.append_received_line(raw_line)

        # 某些设备持续输出时不会及时发送换行符。短暂等待后先显示当前片段，
        # 后续收到换行符时仍会按完整日志继续切分。
        if self.receive_buffer and not self.partial_receive_timer.isActive():
            self.partial_receive_timer.start()

    def flush_partial_receive_buffer(self) -> None:
        if not self.receive_buffer:
            return
        raw_line = bytes(self.receive_buffer)
        self.receive_buffer.clear()
        self.append_received_line(raw_line)

    def append_received_line(self, raw_line: bytes) -> None:
        encoding = self.encoding_combo.currentText()
        try:
            text = raw_line.decode(encoding)
        except UnicodeDecodeError:
            text = raw_line.decode(encoding, errors="replace")
        self.append_log_line(text)

    def append_log_line(self, text: str) -> None:
        if self.filter_checkbox.isChecked():
            # 支持逗号、中文逗号、分号和换行分隔多个前缀。
            prefixes = [
                item.strip().lower()
                for item in re.split(r"[,，;；\n]+", self.filter_prefix_edit.text())
                if item.strip()
            ]
            if prefixes:
                normalized_text = text.strip().lower()
                # 支持两种形式
                # [spi] message
                # [00:00:04.595][LCD] message
                timestamp_removed = re.sub(
                    r"^\[\d{2}:\d{2}:\d{2}(?:\.\d+)?\]\s*",
                    "",
                    normalized_text,
                )
                if not any(timestamp_removed.startswith(prefix) for prefix in prefixes):
                    return
        horizontal_position = self.log_output.horizontalScrollBar().value()
        self.log_output.appendPlainText(text)
        if hasattr(self, "log_stat_value"):
            self.log_stat_value.setText(f"{self.log_output.blockCount():,}")
        # 只跟随垂直方向，保留用户当前的水平查看位置。
        self.log_output.horizontalScrollBar().setValue(horizontal_position)
        if not self.user_scrolling_paused:
            self.log_output.verticalScrollBar().setValue(
                self.log_output.verticalScrollBar().maximum()
            )

    def clear_log_output(self) -> None:
        self.log_output.clear()
        if hasattr(self, "log_stat_value"):
            self.log_stat_value.setText("0")

    def toggle_pause(self) -> None:
        self.user_scrolling_paused = not self.user_scrolling_paused
        self.pause_button.setText("恢复滚动" if self.user_scrolling_paused else "暂停滚动")
        self.show_notice("已暂停自动滚动" if self.user_scrolling_paused else "已恢复自动滚动", "info")

    def send_text(self) -> None:
        if not self.serial_port.isOpen():
            self.show_notice("请先打开串口", "warning")
            return
        text = self.send_input.text()
        if not text:
            return
        suffix = {"无换行": "", "LF (\\n)": "\n", "CRLF (\\r\\n)": "\r\n"}[self.line_ending_combo.currentText()]
        payload = (text + suffix).encode(self.encoding_combo.currentText(), errors="replace")
        written = self.serial_port.write(payload)
        if written == -1:
            self.show_notice(f"发送失败：{self.serial_port.errorString()}", "error")
            return
        self.show_notice(f"已发送 {written} 字节", "success")

    def load_send_presets(self) -> None:
        self.send_preset_combo.blockSignals(True)
        self.send_preset_combo.clear()
        size = self.settings.beginReadArray("send_presets")
        for index in range(size):
            self.settings.setArrayIndex(index)
            name = self.settings.value("name", "", type=str).strip()
            command = self.settings.value("command", "", type=str)
            if name:
                self.send_preset_combo.addItem(name, command)
        self.settings.endArray()
        self.send_preset_combo.blockSignals(False)

    def save_send_presets(self) -> None:
        self.settings.beginWriteArray("send_presets")
        for index in range(self.send_preset_combo.count()):
            self.settings.setArrayIndex(index)
            self.settings.setValue("name", self.send_preset_combo.itemText(index))
            self.settings.setValue("command", self.send_preset_combo.itemData(index) or "")
        self.settings.endArray()
        self.settings.sync()

    def apply_send_preset(self, index: int) -> None:
        if index < 0:
            return
        command = self.send_preset_combo.itemData(index)
        if command is not None:
            self.send_input.setText(str(command))
        self.preset_name_edit.setText(self.send_preset_combo.itemText(index))

    def save_send_preset(self) -> None:
        name = self.preset_name_edit.text().strip()
        command = self.send_input.text()
        if not name:
            self.show_notice("请输入预设名称", "warning")
            self.preset_name_edit.setFocus()
            return
        if not command:
            self.show_notice("请输入要保存的指令", "warning")
            self.send_input.setFocus()
            return

        index = self.send_preset_combo.findText(name, Qt.MatchFlag.MatchExactly)
        if index < 0:
            self.send_preset_combo.addItem(name, command)
            index = self.send_preset_combo.count() - 1
        else:
            self.send_preset_combo.setItemData(index, command)
        self.send_preset_combo.setCurrentIndex(index)
        self.save_send_presets()
        self.show_notice(f"预设“{name}”已保存", "success")

    def delete_send_preset(self) -> None:
        index = self.send_preset_combo.currentIndex()
        if index < 0:
            self.show_notice("请先选择要删除的预设", "warning")
            return
        name = self.send_preset_combo.itemText(index)
        self.send_preset_combo.removeItem(index)
        self.preset_name_edit.clear()
        self.save_send_presets()
        self.show_notice(f"预设“{name}”已删除", "info")

    def choose_save_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择保存文件夹", self.save_folder_edit.text())
        if folder:
            self.save_folder_edit.setText(folder)
            if hasattr(self, "save_stat_value"):
                self.save_stat_value.setText(f"{Path(folder).name} / {self.file_name_edit.text()}")

    def save_logs(self) -> None:
        folder = Path(self.save_folder_edit.text().strip()).expanduser()
        file_name = self.file_name_edit.text().strip()
        if not folder:
            self.show_notice("请选择保存文件夹", "warning")
            return
        if not file_name:
            self.show_notice("请输入文件名", "warning")
            return
        if Path(file_name).name != file_name:
            self.show_notice("文件名不能包含文件夹路径", "warning")
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / file_name
            if hasattr(self, "save_stat_value"):
                self.save_stat_value.setText(f"{folder.name} / {file_name}")
            target.write_text(self.log_output.toPlainText(), encoding="utf-8")
            self.show_notice(f"已保存到 {target}", "success")
        except OSError as exc:
            self.show_notice(f"保存失败：{exc}", "error")

    def handle_serial_error(self, error: QSerialPort.SerialPortError) -> None:
        if error == QSerialPort.SerialPortError.NoError or self.is_closing:
            return
        error_text = self.serial_port.errorString() or "串口发生错误"
        if error in {
            QSerialPort.SerialPortError.ResourceError,
            QSerialPort.SerialPortError.DeviceNotFoundError,
            QSerialPort.SerialPortError.PermissionError,
        }:
            port_name = self.serial_port.portName()
            self.serial_port.close()
            self.update_connection_ui(False)
            self.show_notice(f"串口 {port_name} 已断开：{error_text}", "error")
        else:
            self.show_notice(f"串口提示：{error_text}", "warning")

    def show_notice(self, message: str, level: str) -> None:
        self.statusBar().showMessage(message, 5000)
        colors = {"success": "#32804f", "warning": "#a66b1f", "error": "#b94a48", "info": "#5c7482"}
        self.port_status.setStyleSheet(
            f"background: #edf3f6; color: {colors.get(level, '#5c7482')}; border-radius: 10px; padding: 5px 10px;"
        )
        if self.status_opacity is not None:
            self.status_animation = QPropertyAnimation(self.status_opacity, b"opacity", self)
            self.status_animation.setDuration(280)
            self.status_animation.setStartValue(0.45)
            self.status_animation.setEndValue(1.0)
            self.status_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            self.status_animation.start()

    def save_settings(self) -> None:
        self.settings.setValue("port", self.port_combo.currentData() or self.port_combo.currentText())
        self.settings.setValue("baud_rate", self.baud_combo.currentText())
        self.settings.setValue("data_bits", self.data_bits_combo.currentText())
        self.settings.setValue("parity", self.parity_combo.currentText())
        self.settings.setValue("stop_bits", self.stop_bits_combo.currentText())
        self.settings.setValue("encoding", self.encoding_combo.currentText())
        self.settings.setValue("filter_enabled", self.filter_checkbox.isChecked())
        self.settings.setValue("filter_prefix", self.filter_prefix_edit.text())
        self.settings.setValue("save_folder", self.save_folder_edit.text())
        self.settings.setValue("file_name", self.file_name_edit.text())
        self.settings.setValue("line_ending", self.line_ending_combo.currentText())
        self.save_send_presets()
        self.settings.setValue(
            "window_hotkey",
            self.window_hotkey_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText),
        )
        self.settings.sync()

    def nativeEvent(self, event_type, message):
        if message:
            msg = ctypes.cast(int(message), ctypes.POINTER(ctypes.wintypes.MSG)).contents
            if msg.message == WindowsHotkeyFilter.WM_HOTKEY and msg.wParam == WindowsHotkeyFilter.HOTKEY_ID:
                self.toggle_window_visibility()
                return True, 0
        return super().nativeEvent(event_type, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self.hotkey_filter.registered:
            self.update_global_hotkey(self.window_hotkey_edit.keySequence())

    def closeEvent(self, event) -> None:
        self.save_settings()
        self.is_closing = True
        self.hotkey_filter.unregister()
        QApplication.instance().removeNativeEventFilter(self.hotkey_filter)
        if self.serial_port.isOpen():
            self.serial_port.close()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("串口日志工具")
    app.setStyle("Fusion")
    window = SerialLogWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

