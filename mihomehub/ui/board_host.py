"""多桌面卡片宿主：为每块“板”创建并管理一个 WidgetsBoard 实例。

放在 ui 层而不是 core：它持有的就是 WidgetsBoard（Qt 窗口）实例，
本质是「板配置 → 卡片窗口」的表现协调层，没有任何纯逻辑可复用。
早先放在 core 造成 core → ui 的反向依赖（core 包 import 了 ui 包）。
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from mihomehub.core import board_store, boards_store
from mihomehub.core.boards_store import BoardStoreView
from mihomehub.ui.widgets_board import WidgetsBoard

class BoardHost(QObject):
    boards_changed = Signal()
    import_room_requested = Signal(str)
    manage_requested = Signal(str)          # board_id
    appearance_requested = Signal(str)      # board_id
    manage_devices_requested = Signal(str)  # board_id
    open_device_requested = Signal(str)
    power_changed = Signal(str, object)

    def __init__(self, service, jobs, parent=None):
        super().__init__(parent)
        self._service = service
        self._jobs = jobs
        self._parent = parent
        self._boards: dict[str, WidgetsBoard] = {}
        self._devices: list = []
        # 最新电源状态缓存：删除/重载卡片后 refresh() 重推时，
        # 其余卡片的开关状态不会被空 known_power 清成未知
        self._last_power: dict = {}
        self._last_metrics: dict = {}
        # 启动自检：修复跨板重复归属（validate 内部只在有修复时写盘）
        try:
            boards_store.validate()
        except Exception:  # noqa: BLE001 - 自检失败不阻塞启动
            pass
        self.ensure()

    # ------------------------------------------------------------- 查询
    def meta(self, bid: str) -> dict | None:
        return boards_store.get(bid)

    def metas(self) -> list[dict]:
        return boards_store.boards()

    def board(self, bid: str) -> WidgetsBoard | None:
        return self._boards.get(bid)

    def instances(self) -> list[WidgetsBoard]:
        return [w for bid, w in self._boards.items() if boards_store.get(bid)]

    def primary(self) -> WidgetsBoard | None:
        metas = boards_store.boards()
        if not metas:
            return None
        return self._boards.get(metas[0]["id"])

    def visible_boards(self) -> list[WidgetsBoard]:
        return [w for w in self.instances() if w.isVisible()]

    # ------------------------------------------------------------- 创建
    def _make(self, meta: dict) -> WidgetsBoard:
        bid = meta["id"]
        # 注意：parent 必须为 None。Qt.Tool 窗口若挂在主窗口下，Windows 在
        # 用户点击任务栏激活主窗口时会连同 Tool 子窗一起抬起，表现为
        # “点主程序图标桌面卡片跟着跳到最前”以及反复点击时的闪烁。
        w = WidgetsBoard(self._service, self._jobs, None,
                         store=BoardStoreView(bid), board_id=bid, name=meta["name"])
        w.manage_requested.connect(lambda b=bid: self.manage_requested.emit(b))
        w.appearance_requested.connect(lambda b=bid: self.appearance_requested.emit(b))
        w.manage_devices_requested.connect(lambda b=bid: self.manage_devices_requested.emit(b))
        w.open_device_requested.connect(self.open_device_requested.emit)
        w.power_changed.connect(self.power_changed.emit)
        w.rename_requested.connect(lambda name, b=bid: self.rename_board(b, name))
        w.import_room_requested.connect(self.import_room_requested.emit)
        w.hide_requested.connect(lambda b=bid: self.set_board_visible(b, False))
        w.delete_requested.connect(lambda b=bid: self._delete_board(b))
        self._boards[bid] = w
        return w

    def ensure(self) -> None:
        """为布局里每块板补齐实例；删除已不存在的板。"""
        alive = {m["id"] for m in boards_store.boards()}
        for bid in list(self._boards):
            if bid not in alive:
                w = self._boards.pop(bid)
                w.hide()
                w.deleteLater()
        for meta in boards_store.boards():
            if meta["id"] not in self._boards:
                self._make(meta)
            else:
                # 让窗口标题/卡片主标题始终跟布局文件中的规范名称一致。
                w = self._boards[meta["id"]]
                if getattr(w, "_board_name", None) != meta.get("name"):
                    w.set_board_name(meta.get("name", "桌面卡片"))

    def reload(self) -> None:
        boards_store.invalidate()
        self.ensure()
        self.refresh()
        self.boards_changed.emit()

    # ------------------------------------------------------------- 设备
    def set_devices(self, devices: list, known_power=None, metrics=None) -> None:
        self._devices = list(devices)
        if known_power is not None:
            self._last_power = dict(known_power)
        if metrics is not None:
            self._last_metrics = dict(metrics)
        changed = boards_store.reconcile(devices)
        for w in self.instances():
            try:
                w.set_devices(self._devices, known_power or {})
                if metrics is not None:
                    w.set_metrics(metrics)
            except Exception:
                pass
        if changed:
            self.boards_changed.emit()

    def set_metrics(self, metrics):
        self._last_metrics = dict(metrics)
        for board in self.instances():
            board.set_metrics(metrics)

    def apply_power_states(self, states):
        self._last_power.update(states)
        for board in self.instances():
            board.apply_power_states(states)

    def devices(self) -> list:
        return self._devices

    def refresh(self) -> None:
        """把当前设备快照重推到每张活着的卡片。

        reload() 与卡片右键删除(_delete_board)都会走到这里；此前该方法缺失，
        AttributeError 会中断 _delete_board，导致 boards_changed 不发，
        桌面管理窗口收不到删除通知。
        """
        power = self._last_power or {}
        for w in self.instances():
            try:
                w.set_devices(self._devices, power)
                w.set_metrics(self._last_metrics)
            except Exception:
                pass

    # ------------------------------------------------------------- 显隐
    def apply_visibility(self) -> None:
        master = board_store.get_enabled()
        for meta in boards_store.boards():
            w = self._boards.get(meta["id"])
            if w is None:
                continue
            show = bool(master and meta.get("enabled", True))
            was = w.isVisible()
            if show:
                # 只在「由隐藏变为显示」时抬升，避免每次切换别的卡片
                # 都把已显示的卡片重新顶到最前。
                if not was:
                    w.show()
                    w.raise_()
            elif was:
                w.hide()
        self.boards_changed.emit()

    def set_board_visible(self, bid: str, visible: bool) -> None:
        boards_store.set_enabled(bid, bool(visible))
        self.apply_visibility()
        self.boards_changed.emit()

    def toggle_board(self, bid: str) -> bool:
        meta = boards_store.get(bid)
        if meta is None:
            return False
        new_state = not bool(meta.get("enabled", True))
        boards_store.set_enabled(bid, new_state)
        self.apply_visibility()
        self.boards_changed.emit()
        return new_state

    def show_all(self, visible: bool) -> None:
        for meta in boards_store.boards():
            boards_store.set_enabled(meta["id"], bool(visible))
        if visible:
            board_store.set_enabled(True)
        self.apply_visibility()

    # ------------------------------------------------------------- 增删改
    def create_board(self, name: str, dids: list[str] | None = None,
                     binding: dict | None = None) -> dict:
        meta = boards_store.create(name, dids, binding)
        self.ensure()
        w = self._boards.get(meta["id"])
        if w is not None:
            # 新建卡片时回填已缓存的电源状态，避免开关显示成未知等下一轮轮询
            w.set_devices(self._devices, self._last_power or {})
            w.set_metrics(self._last_metrics)
        board_store.set_enabled(True)
        self.apply_visibility()
        self.boards_changed.emit()
        return meta

    def delete_board(self, bid: str) -> None:
        w = self._boards.pop(bid, None)
        if w is not None:
            w.hide()
            w.deleteLater()
        boards_store.delete(bid)
        self.ensure()
        self.boards_changed.emit()

    def _delete_board(self, bid: str) -> None:
        """卡片右键删除：删配置 + 销毁窗口；至少保留一张卡片。

        顺序必须是「先销毁窗口、再删存储」：窗口 hide/close 会经
        BoardStoreView 保存几何，若板已从 boards_store 移除会抛
        KeyError，异常中断本方法导致 boards_changed 不发，桌面管理
        列表就收不到删除通知（卡片消失了但列表还在显示）。
        """
        if len(boards_store.boards()) <= 1:
            return
        w = self._boards.pop(bid, None)
        if w is not None:
            try:
                w.hide()
                w.deleteLater()
            except Exception:
                pass
        boards_store.delete(bid)
        self.ensure()
        self.refresh()
        self.boards_changed.emit()

    def rename_board(self, bid: str, name: str) -> None:
        if not boards_store.rename(bid, name):
            return
        w = self._boards.get(bid)
        if w is not None:
            w.set_board_name(name)
        self.boards_changed.emit()

    def resize_to_content(self, bid: str) -> None:
        w = self._boards.get(bid)
        if w is not None:
            w.show()
            w.raise_()
            w.activateWindow()
