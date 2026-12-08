#!/usr/bin/env python3
"""PySide6 interface for MYMSG. Uses the same networking modules as tui_mode.py."""

import html
import queue
import os
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressDialog,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from discovery import Discovery
from receiver import Receiver
from destination import Destination
from chat_store import ChatStore
from file_transfer import send_file


class MessageInput(QLineEdit):
    """Single-line composer; PageUp/PageDown are reserved for chat scrolling."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scroll_chat = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_PageUp:
            if self.scroll_chat:
                self.scroll_chat(-8)
            event.accept()
            return
        if event.key() == Qt.Key_PageDown:
            if self.scroll_chat:
                self.scroll_chat(8)
            event.accept()
            return
        super().keyPressEvent(event)


class Interface(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MYMSG — Decentralized Messenger")
        self.resize(1050, 680)
        self.setMinimumSize(720, 460)

        self.events = queue.Queue()
        self.store = ChatStore()
        self.messages = self.store.load_messages()
        self.peers = []
        self.paired = self.store.paired_peers()
        self.selected_host = None
        self.pending_request = None
        self.transfers = {}
        self.running = True

        self.discovery = Discovery()
        self.receiver = Receiver()
        self.receiver.on_message = self.network_message
        self.receiver.on_request = self.network_request
        self.receiver.on_file = self.network_file
        self.receiver.on_file_progress = self.network_file_progress
        self.receiver.on_file_error = self.network_file_error

        self._build_ui()
        self._apply_style()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_state)
        self.timer.start(100)

        self.discovery.start()
        self.receiver.start()
        self.statusBar().showMessage("Searching for peers…")

    # ---------------- UI ----------------

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("appRoot")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)

        header = QHBoxLayout()
        branding = QVBoxLayout()
        title = QLabel("MYMSG")
        title.setObjectName("brandTitle")
        subtitle = QLabel("DECENTRALIZED MESSENGER")
        subtitle.setObjectName("subtitle")
        branding.addWidget(title)
        branding.addWidget(subtitle)
        header.addLayout(branding)
        header.addStretch(1)
        self.connection_label = QLabel("●  Initializing")
        self.connection_label.setObjectName("connectionLabel")
        header.addWidget(self.connection_label, alignment=Qt.AlignVCenter)
        layout.addLayout(header)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        peer_panel = QWidget()
        peer_panel.setObjectName("glassPanel")
        peer_layout = QVBoxLayout(peer_panel)
        peer_layout.setContentsMargins(16, 16, 16, 16)
        peer_layout.setSpacing(12)
        peer_heading = QLabel("Nearby people")
        peer_heading.setObjectName("sectionHeading")
        peer_layout.addWidget(peer_heading)
        peer_hint = QLabel("Private, direct connections")
        peer_hint.setObjectName("panelHint")
        peer_layout.addWidget(peer_hint)
        self.peer_list = QListWidget()
        self.peer_list.setObjectName("peerList")
        self.peer_list.currentItemChanged.connect(self.select_peer)
        peer_layout.addWidget(self.peer_list, 1)
        self.connect_button = QPushButton("Connect to peer")
        self.connect_button.setObjectName("primaryButton")
        self.connect_button.clicked.connect(self.connect_selected)
        peer_layout.addWidget(self.connect_button)
        self.file_button = QPushButton("Send a file or photo…")
        self.file_button.clicked.connect(self.choose_file)
        peer_layout.addWidget(self.file_button)
        splitter.addWidget(peer_panel)

        chat_panel = QWidget()
        chat_panel.setObjectName("glassPanel")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(18, 16, 18, 16)
        chat_layout.setSpacing(12)

        chat_header = QHBoxLayout()
        self.chat_title = QLabel("Conversation")
        self.chat_title.setObjectName("chatTitle")
        chat_header.addWidget(self.chat_title)
        chat_header.addStretch(1)
        self.peer_state = QLabel("Select a peer")
        self.peer_state.setObjectName("peerState")
        chat_header.addWidget(self.peer_state)
        chat_layout.addLayout(chat_header)

        self.conversation = QTextBrowser()
        self.conversation.setObjectName("conversation")
        self.conversation.setOpenExternalLinks(False)
        self.conversation.setPlaceholderText("Select a peer to begin.")
        chat_layout.addWidget(self.conversation, 1)

        self.input = MessageInput()
        self.input.setObjectName("messageInput")
        self.input.setPlaceholderText("Write a message…")
        self.input.returnPressed.connect(self.send_message)
        self.input.scroll_chat = self.scroll_chat
        chat_layout.addWidget(self.input)
        splitter.addWidget(chat_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([270, 730])
        layout.addWidget(splitter, 1)

        self.setCentralWidget(root)
        self._update_controls()

    def _apply_style(self):
        # Layered translucent surfaces and soft accent lighting suggest glass
        # while keeping text and controls crisp in Qt's raster widgets.
        self.setStyleSheet("""
            QMainWindow, QWidget#appRoot {
                background-color: #0b1020;
                color: #edf2ff;
                font-family: "Inter", "SF Pro Display", "Segoe UI", sans-serif;
                font-size: 13px;
            }
            QWidget#appRoot {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #111b32, stop:0.48 #0b1020, stop:1 #17132b);
            }
            QLabel#brandTitle { color: #f7f9ff; font-size: 25px; font-weight: 800; letter-spacing: 1px; }
            QLabel#subtitle { color: #8d9ab7; font-size: 10px; font-weight: 700; letter-spacing: 2px; }
            QLabel#connectionLabel { color: #89e4c1; background: rgba(89, 210, 169, 24); border: 1px solid rgba(112, 236, 193, 55); border-radius: 14px; padding: 7px 12px; font-weight: 650; }
            QWidget#glassPanel { background-color: rgba(255,255,255,13); border: 1px solid rgba(220,232,255,32); border-radius: 18px; }
            QLabel#sectionHeading { color: #f4f6ff; font-size: 16px; font-weight: 700; }
            QLabel#chatTitle { color: #f4f6ff; font-size: 18px; font-weight: 700; }
            QLabel#panelHint, QLabel#peerState { color: #91a0bd; font-size: 11px; }
            QListWidget, QTextBrowser {
                background-color: rgba(8,13,27,135); color: #edf2ff;
                border: 1px solid rgba(220,232,255,24); border-radius: 13px;
                padding: 8px; selection-background-color: rgba(121,146,255,80);
                selection-color: #ffffff;
            }
            QListWidget { outline: 0; }
            QListWidget::item { padding: 13px 10px; border-radius: 9px; color: #dce5f8; }
            QListWidget::item:hover { background-color: rgba(255,255,255,12); }
            QListWidget::item:selected { background-color: rgba(123,148,255,48); border: 1px solid rgba(153,174,255,72); color: #ffffff; }
            QLineEdit {
                background-color: rgba(8,13,27,160); border: 1px solid rgba(220,232,255,35);
                border-radius: 13px; padding: 13px 15px; color: #f2f5ff;
                selection-background-color: #7188ff; selection-color: white;
            }
            QLineEdit:focus { border: 1px solid #91a2ff; background-color: rgba(17,24,47,225); }
            QPushButton {
                background-color: rgba(255,255,255,12); color: #eaf0ff;
                border: 1px solid rgba(220,232,255,38); border-radius: 12px;
                padding: 11px 14px; font-weight: 650;
            }
            QPushButton#primaryButton { background-color: #7187f5; border: 1px solid #9cacff; color: #fff; }
            QPushButton:hover { background-color: rgba(255,255,255,23); border-color: rgba(178,195,255,110); }
            QPushButton#primaryButton:hover { background-color: #8296ff; }
            QPushButton:disabled { color: #78839a; background-color: rgba(255,255,255,6); border-color: rgba(220,232,255,14); }
            QStatusBar { color: #9aa8c4; background: transparent; }
            QSplitter::handle { background-color: rgba(255,255,255,18); width: 5px; }
        """)

    # ---------------- Networking callbacks ----------------

    def network_message(self, data, address):
        message = data.decode("utf-8", errors="replace")
        self.events.put(("message", address[0], message))

    def network_request(self, host):
        request = {
            "host": host,
            "accepted": False,
            "event": threading.Event(),
        }
        self.events.put(("request", request))
        request["event"].wait(30)
        return request["accepted"]

    def network_file(self, path, address):
        self.events.put(("file_received", path, address[0]))

    def network_file_progress(self, received, total, address):
        self.events.put(("file_progress_in", address[0], received, total))

    def network_file_error(self, error, address):
        self.events.put(("file_error_in", address[0], error))

    def choose_file(self):
        host = self.selected_host
        if not host:
            self.statusBar().showMessage("Select a peer first.", 4000)
            return
        if host not in self.paired:
            self.statusBar().showMessage("Connect to this peer before sending files.", 4000)
            return

        path, _ = QFileDialog.getOpenFileName(self, "Send a file or photo")
        if not path:
            return

        token = object()
        cancel_event = threading.Event()
        dialog = QProgressDialog(
            f"Sending {os.path.basename(path)}…", "Cancel", 0, 1000, self
        )
        dialog.setWindowTitle("File transfer")
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.canceled.connect(cancel_event.set)
        self.transfers[token] = (dialog, cancel_event)

        def worker():
            try:
                send_file(
                    host,
                    path,
                    progress=lambda sent, total: self.events.put(
                        ("file_progress_out", token, path, sent, total)
                    ),
                    cancel_event=cancel_event,
                )
                self.events.put(("file_sent", token, path, host, None))
            except Exception as error:
                self.events.put(("file_sent", token, path, host, str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def connect_selected(self):
        host = self.selected_host
        if not host:
            return
        if host in self.paired:
            self.statusBar().showMessage(f"Already connected to {host}", 4000)
            return

        self.connect_button.setEnabled(False)
        self.statusBar().showMessage(f"Requesting connection to {host}…")

        def worker():
            try:
                accepted = Destination(host).request_connection()
                self.events.put(("connected", host, accepted, None))
            except Exception as error:
                self.events.put(("connected", host, False, str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def send_message(self):
        host = self.selected_host
        message = self.input.text()
        if not message.strip():
            return
        if not host:
            self.statusBar().showMessage("Select a peer first.", 4000)
            return
        if host not in self.paired:
            self.statusBar().showMessage("Connect to this peer before sending.", 4000)
            return

        self.input.clear()

        def worker():
            try:
                Destination(host).send(message.encode("utf-8"))
                self.events.put(("sent", host, message, None))
            except Exception as error:
                self.events.put(("sent", host, message, str(error)))

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- State and rendering ----------------

    def update_state(self):
        self._process_events()
        self.refresh_peers()
        self._update_controls()

    def _process_events(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break

            kind = event[0]
            if kind == "message":
                _, host, message = event
                self.messages.setdefault(host, []).append(
                    ("Peer", message, time.strftime("%H:%M"))
                )
                self.store.add_message(host, "Peer", message)
                self.statusBar().showMessage(f"Message received from {host}", 5000)
                if host == self.selected_host:
                    self.render_conversation()

            elif kind == "file_progress_out":
                _, token, path, sent, total = event
                state = self.transfers.get(token)
                if state:
                    dialog, _cancel = state
                    dialog.setValue(int(sent * 1000 / total) if total else 1000)
                    dialog.setLabelText(
                        f"Sending {os.path.basename(path)}"
                        f" — {sent / 1048576:.1f} / {total / 1048576:.1f} MB"
                    )

            elif kind == "file_sent":
                _, token, path, host, error = event
                state = self.transfers.pop(token, None)
                if state:
                    state[0].close()
                if error:
                    message = "File transfer cancelled" if "cancelled" in error.lower() else f"File transfer failed: {error}"
                    self.statusBar().showMessage(message, 7000)
                else:
                    self.statusBar().showMessage(
                        f"Sent {os.path.basename(path)} to {host}", 6000
                    )

            elif kind == "file_progress_in":
                _, host, received, total = event
                token = ("receive", host)
                state = self.transfers.get(token)
                if not state:
                    dialog = QProgressDialog(
                        f"Receiving from {host}…", "Close", 0, 1000, self
                    )
                    dialog.setWindowTitle("Incoming file")
                    dialog.setMinimumDuration(0)
                    dialog.setAutoClose(False)
                    dialog.setCancelButton(None)
                    self.transfers[token] = (dialog, None)
                    state = self.transfers[token]
                dialog = state[0]
                dialog.setValue(int(received * 1000 / total) if total else 1000)
                dialog.setLabelText(
                    f"Receiving from {host} — {received / 1048576:.1f} / "
                    f"{total / 1048576:.1f} MB"
                )

            elif kind == "file_received":
                _, path, host = event
                state = self.transfers.pop(("receive", host), None)
                if state:
                    state[0].close()
                self.statusBar().showMessage(
                    f"Received {os.path.basename(path)} from {host}", 8000
                )
                QMessageBox.information(
                    self,
                    "File received",
                    f"Received {os.path.basename(path)} from {host}.\n\nSaved to:\n{path}",
                )

            elif kind == "file_error_in":
                _, host, error = event
                state = self.transfers.pop(("receive", host), None)
                if state:
                    state[0].close()
                self.statusBar().showMessage(
                    f"File from {host} failed: {error}", 8000
                )

            elif kind == "sent":
                _, host, message, error = event
                sender = "Failed" if error else "You"
                self.messages.setdefault(host, []).append(
                    (sender, message, time.strftime("%H:%M"))
                )
                if not error:
                    self.store.add_message(host, "You", message)
                self.statusBar().showMessage(
                    f"Send failed: {error}" if error else f"Message sent to {host}", 5000
                )
                if host == self.selected_host:
                    self.render_conversation()
                self.input.setFocus()

            elif kind == "connected":
                _, host, accepted, error = event
                if error:
                    self.statusBar().showMessage(f"Connection failed: {error}", 7000)
                elif accepted:
                    self.paired.add(host)
                    self.store.set_paired(host)
                    self.statusBar().showMessage(f"Connected to {host}", 5000)
                else:
                    self.statusBar().showMessage(f"{host} declined the request", 5000)

            elif kind == "request":
                request = event[1]
                answer = QMessageBox.question(
                    self,
                    "Pairing request",
                    f"{request['host']} wants to connect.\n\nAccept this connection?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                request["accepted"] = answer == QMessageBox.Yes
                request["event"].set()
                if request["accepted"]:
                    self.paired.add(request["host"])
                    self.store.set_paired(request["host"])
                    self.statusBar().showMessage(f"Accepted {request['host']}", 5000)
                else:
                    self.statusBar().showMessage(f"Rejected {request['host']}", 5000)

    def refresh_peers(self):
        discovered = set(self.discovery.peers)
        hosts = sorted(discovered | self.paired | self.store.known_peers())
        if hosts == self.peers:
            self._refresh_peer_appearance(discovered)
            return

        previous = self.selected_host
        self.peers = hosts
        self.peer_list.blockSignals(True)
        self.peer_list.clear()
        for host in hosts:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, host)
            self.peer_list.addItem(item)
        self.peer_list.blockSignals(False)

        row = hosts.index(previous) if previous in hosts else (0 if hosts else -1)
        if row >= 0:
            self.peer_list.setCurrentRow(row)
        else:
            self.selected_host = None
            self.render_conversation()
        self._refresh_peer_appearance(discovered)

    def _refresh_peer_appearance(self, discovered):
        names = self.discovery.peer_names
        for index, host in enumerate(self.peers):
            item = self.peer_list.item(index)
            paired = host in self.paired
            marker = "●" if paired else "○"
            state = "Connected" if paired else "Discovered"
            name = names.get(host)
            label = f"{name}  ({host})" if name else host
            item.setText(f"{marker}  {label}\n     {state}")
            if paired and host in discovered:
                item.setForeground(QColor("#70d6a0"))
                item.setToolTip("Paired · Online")
            elif paired:
                item.setForeground(QColor("#7f8792"))
                item.setToolTip("Paired · Offline or not currently discovered")
            else:
                item.setForeground(QColor("#d5d9df"))
                item.setToolTip("Discovered · Not paired")

    def select_peer(self, current, _previous=None):
        self.selected_host = current.data(Qt.UserRole) if current else None
        self.render_conversation()
        self._update_controls()

    def render_conversation(self):
        host = self.selected_host
        if not host:
            self.chat_title.setText("Conversation")
            self.peer_state.setText("Select a peer")
            self.conversation.clear()
            return

        self.chat_title.setText(self.discovery.peer_names.get(host, host))
        self.peer_state.setText("PAIRED" if host in self.paired else "NOT PAIRED")
        text_color = "#edf2ff"
        muted_color = "#94a1bd"
        own_color = "#aab8ff"
        failed_color = "#ff9b9b"
        chunks = []
        for sender, message, timestamp in self.messages.get(host, []):
            safe_message = html.escape(message).replace("\n", "<br>")
            safe_sender = html.escape(sender)
            if sender == "You":
                color = own_color
                align = "right"
            elif sender == "Failed":
                color = failed_color
                align = "left"
            else:
                color = text_color
                align = "left"
            chunks.append(
                f'<div style="margin: 10px 5px; text-align: {align};">'
                f'<span style="color: {color}; font-weight: 700;">{safe_sender}</span> '
                f'<span style="color: {muted_color};">{timestamp}</span><br>'
                f'<span style="color: {text_color}; line-height: 1.5;">{safe_message}</span></div>'
            )
        self.conversation.setHtml(
            '<div style="font-family: sans-serif;">' + "".join(chunks) + "</div>"
        )
        cursor = self.conversation.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.conversation.setTextCursor(cursor)
        self.conversation.ensureCursorVisible()

    def scroll_chat(self, direction):
        bar = self.conversation.verticalScrollBar()
        bar.setValue(bar.value() + direction * max(1, bar.singleStep()))

    def _update_controls(self):
        host = self.selected_host
        self.connect_button.setEnabled(bool(host) and host not in self.paired)
        self.file_button.setEnabled(bool(host) and host in self.paired)
        self.input.setEnabled(bool(host) and host in self.paired)
        if host and host in self.paired:
            self.input.setPlaceholderText("Write a message…  (Enter to send)")
        else:
            self.input.setPlaceholderText("Connect to this peer to send messages")
        discovered = set(self.discovery.peers)
        online_count = len(discovered)
        self.connection_label.setText(f"●  {online_count} peer{'s' if online_count != 1 else ''} online")

    # ---------------- Shutdown ----------------

    def closeEvent(self, event):
        self.running = False
        self.timer.stop()
        for component in (self.discovery, self.receiver):
            try:
                component.stop()
            except Exception:
                pass
        self.store.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    window = Interface()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
