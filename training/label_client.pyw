#!/usr/bin/env python3
"""ReID 标注客户端 (PyQt5) — 本地文件模式
工作流:
  1. 启动时从服务器下载完整数据集到本地 DATA_DIR
  2. 所有标注/删除操作在本地文件系统完成（秒级响应）
  3. 完成后点「同步到服务器」上传变更
"""
import sys, os, json, io, shutil, requests
from pathlib import Path
from PyQt5.QtWidgets import (QApplication, QMainWindow, QTabWidget, QWidget,
    QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem, QScrollArea,
    QLabel, QPushButton, QProgressBar, QDateEdit, QGridLayout,
    QGroupBox, QSplitter, QMessageBox, QFileDialog, QDialog)
from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal, QDate
from PyQt5.QtGui import QPixmap, QFont

SERVER = "http://192.168.0.77:10111"
COLS = 8
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "label_data")


def api_get(url):
    try:
        return requests.get(f"{SERVER}{url}", timeout=10).json()
    except: return {}

def api_post(url, data):
    try:
        return requests.post(f"{SERVER}{url}", json=data, timeout=10).json()
    except: return {"ok": False}


def ensure_local_dirs():
    for d in ["manual_body"]:
        os.makedirs(os.path.join(DATA_DIR, d), exist_ok=True)


class DownloadThread(QThread):
    progress = pyqtSignal(str)
    finished = pyqtSignal(bool)
    def run(self):
        try:
            self.progress.emit("下载数据集...")
            r = requests.get(f"{SERVER}/api/download", timeout=600, stream=True)
            if r.status_code != 200:
                self.progress.emit(f"下载失败 HTTP {r.status_code}")
                self.finished.emit(False)
                return
            # 保存临时 zip
            tmp = os.path.join(DATA_DIR, "_download.zip")
            total = int(r.headers.get("content-length", 0))
            downloaded = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(65536):
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        self.progress.emit(f"下载中 {downloaded//1024//1024}/{total//1024//1024}MB")
            self.progress.emit("解压中...")
            import zipfile
            with zipfile.ZipFile(tmp) as zf:
                zf.extractall(DATA_DIR)
            os.remove(tmp)
            self.progress.emit("下载完成")
            self.finished.emit(True)
        except Exception as e:
            self.progress.emit(f"错误: {e}")
            self.finished.emit(False)


class SyncThread(QThread):
    progress = pyqtSignal(str)
    finished = pyqtSignal(dict)
    def __init__(self, changes):
        super().__init__()
        self.changes = changes  # [(action, filename, person_id), ...]
    def run(self):
        ok = fail = 0
        for action, fn, pid in self.changes:
            if action == "assign":
                r = api_post("/api/assign", {"filename": fn, "person_id": pid})
            elif action == "delete":
                r = api_post("/api/delete", {"filename": fn})
            else:
                continue
            if r.get("ok"): ok += 1
            else: fail += 1
        self.finished.emit({"ok": ok, "fail": fail})


class LabelTab(QWidget):
    def __init__(self):
        super().__init__()
        self.page = 1
        self.total_pages = 1
        self.selected_file = None
        self.persons = []
        self.key_map = {}
        self.changes = []  # 待同步的变更
        self.image_files = []  # 当前页图片列表

        layout = QHBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)

        # ── 左侧 ──
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(5, 5, 5, 5)
        ll.addWidget(QLabel("人员 (1-9 键分配, 双击查看)"))
        self.person_list = QListWidget()
        self.person_list.setFont(QFont("Microsoft YaHei", 11))
        self.person_list.clicked.connect(self.on_person_clicked)
        self.person_list.doubleClicked.connect(self.on_person_double)
        ll.addWidget(self.person_list)
        self.lbl_manual = QLabel("待标注: -")
        ll.addWidget(self.lbl_manual)
        self.lbl_changes = QLabel("待同步: 0")
        self.lbl_changes.setStyleSheet("color:#fa0;")
        ll.addWidget(self.lbl_changes)
        splitter.addWidget(left)

        # ── 右侧 ──
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(5, 5, 5, 5)
        bar = QHBoxLayout()
        btn_prev = QPushButton("← 上页")
        btn_prev.clicked.connect(self.prev_page)
        bar.addWidget(btn_prev)
        self.page_info = QLabel()
        bar.addWidget(self.page_info)
        btn_next = QPushButton("下页 →")
        btn_next.clicked.connect(self.next_page)
        bar.addWidget(btn_next)
        bar.addStretch()
        self.sel_label = QLabel("选中: -")
        bar.addWidget(self.sel_label)
        btn_del = QPushButton("🗑")
        btn_del.clicked.connect(self.delete_selected)
        btn_del.setStyleSheet("color:#f44;")
        bar.addWidget(btn_del)
        btn_sync = QPushButton("📤 同步到服务器")
        btn_sync.clicked.connect(self.sync_to_server)
        btn_sync.setStyleSheet("color:#0f0;")
        bar.addWidget(btn_sync)
        btn_dl = QPushButton("📥 下载数据集")
        btn_dl.clicked.connect(self.download_dataset)
        bar.addWidget(btn_dl)
        rl.addLayout(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.grid_widget = QWidget()
        self.grid = QGridLayout(self.grid_widget)
        self.grid.setSpacing(4)
        self.scroll.setWidget(self.grid_widget)
        rl.addWidget(self.scroll)

        self.status_bar = QLabel("")
        rl.addWidget(self.status_bar)
        splitter.addWidget(right)
        splitter.setSizes([220, 800])
        layout.addWidget(splitter)

        self.load_persons()
        self.load_page(1)

    def load_persons(self):
        data = api_get("/api/persons")
        if isinstance(data, list):
            self.persons = data
            self.person_list.clear()
            self.key_map = {}
            for i, p in enumerate(data):
                k = str(i + 1) if i < 9 else ""
                item = QListWidgetItem(f"[{k or p['id']}] {p['name']}")
                item.setData(Qt.UserRole, p["id"])
                self.person_list.addItem(item)
                if k: self.key_map[k] = p["id"]

    def download_dataset(self):
        self.status_bar.setText("下载中...")
        self.dl_thread = DownloadThread()
        self.dl_thread.progress.connect(self.status_bar.setText)
        self.dl_thread.finished.connect(lambda ok: [
            self.status_bar.setText("下载完成!" if ok else "下载失败"),
            self.load_page(1)
        ])
        self.dl_thread.start()

    def load_page(self, p):
        self.page = p
        self.selected_file = None
        self.sel_label.setText("选中: -")
        manual_dir = os.path.join(DATA_DIR, "manual_body")
        if not os.path.isdir(manual_dir):
            self.page_info.setText("尚未下载数据，请先点「📥 下载数据集」")
            return
        all_files = sorted(f for f in os.listdir(manual_dir) if f.endswith(".jpg"))
        total = len(all_files)
        self.total_pages = max(1, (total + 39) // 40)
        start = (p - 1) * 40
        self.image_files = all_files[start:start + 40]
        self.page_info.setText(f"第 {p}/{self.total_pages} 页 (共 {total} 张)")
        self.lbl_manual.setText(f"待标注: {total}")
        self.lbl_changes.setText(f"待同步: {len(self.changes)}")

        while self.grid.count():
            w = self.grid.takeAt(0)
            if w.widget(): w.widget().deleteLater()

        for i, fn in enumerate(self.image_files):
            lp = os.path.join(manual_dir, fn)
            lbl = QLabel()
            lbl.setFixedSize(100, 130)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("border:1px solid #333; background:#111;")
            lbl.setToolTip(fn)
            lbl.mousePressEvent = lambda ev, f=fn, l=lbl: self.on_image_clicked(f, l)
            if os.path.isfile(lp):
                pix = QPixmap(lp).scaled(100, 130, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                lbl.setPixmap(pix)
            else:
                lbl.setText("?")
            self.grid.addWidget(lbl, i // COLS, i % COLS)

        # 更新 person 计数
        self.update_person_counts()

    def update_person_counts(self):
        for i in range(self.person_list.count()):
            item = self.person_list.item(i)
            pid = item.data(Qt.UserRole)
            # 找本地 person 目录
            cnt = 0
            for d in os.listdir(DATA_DIR):
                if d.startswith(f"person_{pid}-"):
                    body = os.path.join(DATA_DIR, d, "body")
                    if os.path.isdir(body):
                        cnt = len([f for f in os.listdir(body) if f.endswith(".jpg")])
                    break
            name = item.text().split("]", 1)[-1].split(" (")[0].strip()
            item.setText(f"[{item.text().split(']')[0][1:]}] {name} ({cnt})")

    def on_image_clicked(self, fn, label):
        self.selected_file = fn
        self.sel_label.setText(f"选中: {fn[-25:]}")
        for i in range(self.grid.count()):
            w = self.grid.itemAt(i).widget()
            if w:
                w.setStyleSheet(
                    "border:2px solid #0cf; background:#111;" if w.toolTip() == fn
                    else "border:1px solid #333; background:#111;"
                )

    def on_person_clicked(self):
        item = self.person_list.currentItem()
        if item and self.selected_file:
            self.assign_local(item.data(Qt.UserRole))

    def on_person_double(self):
        item = self.person_list.currentItem()
        if not item: return
        pid = item.data(Qt.UserRole)
        person_dir = None
        for d in os.listdir(DATA_DIR):
            if d.startswith(f"person_{pid}-"):
                person_dir = d
                break
        if person_dir:
            dlg = PersonViewer(person_dir, self)
            dlg.exec_()

    def assign_local(self, pid):
        if not self.selected_file: return
        manual_dir = os.path.join(DATA_DIR, "manual_body")
        src = os.path.join(manual_dir, self.selected_file)
        if not os.path.isfile(src): return
        # 找 person 目录
        person_dir = None
        for d in os.listdir(DATA_DIR):
            if d.startswith(f"person_{pid}-"):
                person_dir = d
                break
        if not person_dir:
            pname = next((p["name"] for p in self.persons if p["id"] == pid), f"unknown{pid}")
            person_dir = f"person_{pid}-{pname}"
        dst_dir = os.path.join(DATA_DIR, person_dir, "body")
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, self.selected_file)
        shutil.move(src, dst)
        # 记录变更
        self.changes.append(("assign", self.selected_file, pid))
        self.lbl_changes.setText(f"待同步: {len(self.changes)}")
        pname = next((p["name"] for p in self.persons if p["id"] == pid), str(pid))
        self.status_bar.setText(f"✓ → {pname}")
        # 刷新
        self.load_page(self.page)

    def delete_selected(self):
        if not self.selected_file: return
        if QMessageBox.question(self, "确认", f"删除 {self.selected_file[-20:]}?") != QMessageBox.Yes: return
        manual_dir = os.path.join(DATA_DIR, "manual_body")
        fp = os.path.join(manual_dir, self.selected_file)
        if os.path.isfile(fp):
            os.remove(fp)
            self.changes.append(("delete", self.selected_file, None))
            self.lbl_changes.setText(f"待同步: {len(self.changes)}")
        self.load_page(self.page)

    def sync_to_server(self):
        if not self.changes:
            self.status_bar.setText("无变更需要同步")
            return
        self.status_bar.setText(f"同步 {len(self.changes)} 条变更...")
        self.sync_thread = SyncThread(self.changes.copy())
        self.sync_thread.finished.connect(self.on_sync_done)
        self.sync_thread.start()

    def on_sync_done(self, result):
        ok, fail = result["ok"], result["fail"]
        self.status_bar.setText(f"✓ 同步完成: {ok} 成功, {fail} 失败")
        if fail == 0:
            self.changes.clear()
            self.lbl_changes.setText("待同步: 0")

    def prev_page(self):
        if self.page > 1: self.load_page(self.page - 1)
    def next_page(self):
        if self.page < self.total_pages: self.load_page(self.page + 1)

    def keyPressEvent(self, e):
        k = e.text()
        if k in self.key_map: self.assign_local(self.key_map[k])
        elif e.key() == Qt.Key_Delete: self.delete_selected()
        elif e.key() == Qt.Key_Left: self.prev_page()
        elif e.key() == Qt.Key_Right: self.next_page()
        elif e.key() == Qt.Key_S and not e.modifiers():
            self.selected_file = None
            self.sel_label.setText("选中: -")


class PersonViewer(QDialog):
    def __init__(self, person_dir, parent=None):
        super().__init__(parent)
        self.person_dir = person_dir
        self.setWindowTitle(person_dir)
        self.resize(900, 600)
        self.checkboxes = []
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel(f"👤 {person_dir}"))
        bar.addStretch()
        cb_all = QPushButton("☐ 全选")
        cb_all.setCheckable(True)
        cb_all.clicked.connect(lambda: self.toggle_all(cb_all))
        bar.addWidget(cb_all)
        btn_del = QPushButton("🗑 删除选中")
        btn_del.clicked.connect(self.delete_selected)
        btn_del.setStyleSheet("color:#f44;")
        bar.addWidget(btn_del)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.close)
        bar.addWidget(btn_close)
        layout.addLayout(bar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.gw = QWidget()
        self.grid = QGridLayout(self.gw)
        self.grid.setSpacing(4)
        self.scroll.setWidget(self.gw)
        layout.addWidget(self.scroll)
        self.load_images()

    def load_images(self):
        while self.grid.count():
            w = self.grid.takeAt(0)
            if w.widget(): w.widget().deleteLater()
        self.checkboxes.clear()
        body_dir = os.path.join(DATA_DIR, self.person_dir, "body")
        if not os.path.isdir(body_dir): return
        files = sorted(f for f in os.listdir(body_dir) if f.endswith(".jpg"))
        for i, fn in enumerate(files):
            fp = os.path.join(body_dir, fn)
            c = QWidget()
            vl = QVBoxLayout(c)
            vl.setContentsMargins(0, 0, 0, 0)
            vl.setSpacing(2)
            cb = QPushButton("☐")
            cb.setCheckable(True)
            cb.setFixedSize(20, 20)
            cb.clicked.connect(lambda _, b=cb: b.setText("☑" if b.isChecked() else "☐"))
            self.checkboxes.append((cb, fn))
            lbl = QLabel()
            lbl.setFixedSize(100, 130)
            lbl.setAlignment(Qt.AlignCenter)
            if os.path.isfile(fp):
                lbl.setPixmap(QPixmap(fp).scaled(100, 130, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            vl.addWidget(cb)
            vl.addWidget(lbl)
            self.grid.addWidget(c, i // COLS, i % COLS)

    def toggle_all(self, btn):
        c = btn.isChecked()
        btn.setText("☑ 全选" if c else "☐ 全选")
        for cb, _ in self.checkboxes:
            cb.setChecked(c)
            cb.setText("☑" if c else "☐")

    def delete_selected(self):
        sel = [fn for cb, fn in self.checkboxes if cb.isChecked()]
        if not sel: return
        if QMessageBox.question(self, "确认", f"删除 {len(sel)} 张?") != QMessageBox.Yes: return
        body_dir = os.path.join(DATA_DIR, self.person_dir, "body")
        for fn in sel:
            fp = os.path.join(body_dir, fn)
            if os.path.isfile(fp):
                os.remove(fp)
        self.load_images()


class NvrTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        g1 = QGroupBox("日期范围")
        g1l = QHBoxLayout(g1)
        g1l.addWidget(QLabel("开始:"))
        self.date_start = QDateEdit(QDate.currentDate().addDays(-60))
        self.date_start.setCalendarPopup(True)
        g1l.addWidget(self.date_start)
        g1l.addWidget(QLabel("结束:"))
        self.date_end = QDateEdit(QDate.currentDate())
        self.date_end.setCalendarPopup(True)
        g1l.addWidget(self.date_end)
        layout.addWidget(g1)
        g2 = QGroupBox("快速")
        g2l = QHBoxLayout(g2)
        for l, d in [("今天",0),("3天",2),("7天",6),("30天",29),("60天",59)]:
            b = QPushButton(l)
            b.clicked.connect(lambda _, d=d: self.set_range(d))
            g2l.addWidget(b)
        layout.addWidget(g2)
        bar = QHBoxLayout()
        self.btn_dl = QPushButton("▶ 开始下载+检测")
        self.btn_dl.clicked.connect(self.start)
        self.btn_dl.setStyleSheet("font-size:14px;padding:8px 20px;background:#0a0;color:#fff;")
        bar.addWidget(self.btn_dl)
        self.btn_stop = QPushButton("⏹ 停止")
        self.btn_stop.clicked.connect(self.stop)
        self.btn_stop.setStyleSheet("font-size:14px;padding:8px 20px;background:#a00;color:#fff;")
        self.btn_stop.setEnabled(False)
        bar.addWidget(self.btn_stop)
        layout.addLayout(bar)
        self.phase = QLabel("就绪")
        self.phase.setStyleSheet("font-size:16px;font-weight:bold;color:#0cf;")
        layout.addWidget(self.phase)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("等待...")
        layout.addWidget(self.progress)
        self.info = QLabel("点击「开始」: 远端 NVR下载 → YOLO检测 → 去重 → 删除mp4")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#8ab;")
        layout.addWidget(self.info)
        layout.addStretch()
        self.timer = QTimer()
        self.timer.timeout.connect(self.poll)
        self.count = 0

    def set_range(self, d):
        t = QDate.currentDate()
        self.date_start.setDate(t.addDays(-d))
        self.date_end.setDate(t)

    def start(self):
        d1 = self.date_start.date().toString("yyyy-MM-dd")
        d2 = self.date_end.date().toString("yyyy-MM-dd")
        self.phase.setText("⚡ 启动...")
        self.btn_dl.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.progress.setValue(0)
        self.count = 0
        r = api_post("/api/nvr/download", {"date_start": d1, "date_end": d2})
        if r.get("ok"): self.timer.start(3000)
        else:
            self.info.setText(f"✗ {r.get('error','')}")
            self.btn_dl.setEnabled(True)
            self.btn_stop.setEnabled(False)

    def stop(self):
        api_post("/api/nvr/stop", {})
        self.timer.stop()
        self.phase.setText("⏹ 已停止")
        self.progress.setFormat("已停止")
        self.btn_dl.setEnabled(True)
        self.btn_stop.setEnabled(False)

    def poll(self):
        self.count += 1
        s = api_get("/api/nvr/status")
        if not isinstance(s, dict): return
        if s.get("running"):
            self.phase.setText(f"🔄 {s.get('phase','处理中')}")
            p = s.get("pct", -1)
            if p >= 0:
                self.progress.setRange(0, 100)
                self.progress.setValue(p)
                self.progress.setFormat(f"%p%")
            else:
                self.progress.setRange(0, 0)
            self.info.setText(s.get("progress", ""))
        else:
            self.timer.stop()
            self.phase.setText(s.get("phase", "✓"))
            self.progress.setRange(0, 100)
            self.progress.setValue(100)
            self.progress.setFormat("完成")
            self.btn_dl.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.info.setText("任务完成。切到标注 Tab → 📥 下载数据集 获取新图片")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ReID 标注工具")
        self.resize(1200, 750)
        ensure_local_dirs()
        self.tabs = QTabWidget()
        self.tabs.addTab(LabelTab(), "📋 标注")
        self.tabs.addTab(NvrTab(), "📡 NVR 下载")
        self.setCentralWidget(self.tabs)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QWidget{background:#1a1a2e;color:#e0e0e0;font-size:13px}
        QListWidget{background:#16213e;border:1px solid #1a3a5c}
        QListWidget::item{padding:5px}
        QListWidget::item:selected{background:#0cf;color:#000}
        QScrollArea{border:none}
        QPushButton{background:#16213e;border:1px solid #0cf;color:#0cf;padding:5px 12px;border-radius:3px}
        QPushButton:hover{background:rgba(0,204,255,0.2)}
        QPushButton:disabled{opacity:0.4}
        QDateEdit{background:#16213e;border:1px solid #1a3a5c;padding:4px;color:#e0e0e0}
        QGroupBox{border:1px solid #1a3a5c;border-radius:4px;margin-top:8px;padding-top:16px}
        QGroupBox::title{color:#0cf;padding:0 5px}
        QProgressBar{border:1px solid #1a3a5c;border-radius:3px;text-align:center}
        QProgressBar::chunk{background:#0a0}
        QDialog{background:#1a1a2e}
    """)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())
