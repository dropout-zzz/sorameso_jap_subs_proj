#!/usr/bin/env python

# this program is authored by ChatGPT

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QBrush, QFont
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QPlainTextEdit,
    QFileDialog,
    QMessageBox,
    QGroupBox,
    QSplitter,
)

from dropout_ass import dropout_parse_ass


# ---------------------------------------------------------------------
# Time utilities
# ---------------------------------------------------------------------

def parse_time(value: str) -> int:
    """Parse HH:MM:SS.mmm into milliseconds."""

    value = value.strip()
    parts = value.split(":")

    if len(parts) != 3:
        raise ValueError(f"Invalid timestamp: {value}")

    hours = int(parts[0])
    minutes = int(parts[1])

    sec_parts = parts[2].split(".")

    seconds = int(sec_parts[0])
    milliseconds = int(sec_parts[1].ljust(3, "0")[:3]) if len(sec_parts) > 1 else 0

    if not (0 <= minutes < 60 and 0 <= seconds < 60):
        raise ValueError(f"Invalid timestamp: {value}")

    return (
        hours * 3_600_000
        + minutes * 60_000
        + seconds * 1_000
        + milliseconds
    )


def format_time(ms: int) -> str:
    ms = max(0, ms)

    hours, remainder = divmod(ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1_000)

    return (
        f"{hours:02}:{minutes:02}:"
        f"{seconds:02}.{milliseconds:03}"
    )


def parse_ranges(text: str) -> list[tuple[int, int]]:
    """
    Parse manually completed ranges.

    Format:
        00:01:00.000 - 00:03:00.000
        00:10:00.000 - 00:12:30.000
    """

    result = []

    for line_number, line in enumerate(text.splitlines(), 1):
        line = line.strip()

        if not line or line.startswith("#"):
            continue

        try:
            start_text, end_text = line.split("-", maxsplit=1)

            start = parse_time(start_text)
            end = parse_time(end_text)

            if start >= end:
                raise ValueError("End must be after start")

            result.append((start, end))

        except ValueError as e:
            raise ValueError(
                f"Line {line_number}: {e}"
            ) from e

    return result


def merge_ranges(
    ranges: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Merge overlapping or adjacent intervals."""

    if not ranges:
        return []

    ranges = sorted(ranges)
    merged = [ranges[0]]

    for start, end in ranges[1:]:
        previous_start, previous_end = merged[-1]

        if start <= previous_end:
            merged[-1] = (
                previous_start,
                max(previous_end, end),
            )
        else:
            merged.append((start, end))

    return merged


def get_unfinished_ranges(
    duration: int,
    completed: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Calculate the complement of completed ranges."""

    completed = merge_ranges([
        (max(0, start), min(duration, end))
        for start, end in completed
        if start < duration and end > 0
    ])

    result = []
    cursor = 0

    for start, end in completed:
        if cursor < start:
            result.append((cursor, start))

        cursor = max(cursor, end)

    if cursor < duration:
        result.append((cursor, duration))

    return result


# ---------------------------------------------------------------------
# Timeline widget
# ---------------------------------------------------------------------

class TimelineWidget(QWidget):
    selectionChanged = Signal(int, int)
    positionChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.duration = 0
        self.completed: list[tuple[int, int]] = []
        self.subtitles = []

        self.position = 0
        self.selection_start = 0
        self.selection_end = 0

        self.dragging = False
        self.drag_origin = 0

        self.setMinimumHeight(190)
        self.setMouseTracking(True)

    def set_data(
        self,
        duration: int,
        completed: list[tuple[int, int]],
        subtitles: list,
    ):
        self.duration = duration
        self.completed = completed
        self.subtitles = subtitles

        self.position = min(self.position, duration)

        self.update()

    def time_to_x(self, ms: int) -> float:
        left = 65
        right = self.width() - 15

        if self.duration <= 0:
            return left

        return left + (ms / self.duration) * (right - left)

    def x_to_time(self, x: float) -> int:
        left = 65
        right = self.width() - 15

        if self.duration <= 0:
            return 0

        ratio = (x - left) / max(1, right - left)
        ratio = max(0.0, min(1.0, ratio))

        return int(ratio * self.duration)

    def get_unique_subtitle_timings(self):
        """Return unique (start, end) pairs for timeline display."""

        return sorted({
            subtitle.timing
            for subtitle in self.subtitles
        })

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return

        self.dragging = True
        self.drag_origin = self.x_to_time(event.position().x())

        self.selection_start = self.drag_origin
        self.selection_end = self.drag_origin

        self.position = self.drag_origin

        self.positionChanged.emit(self.position)
        self.selectionChanged.emit(
            self.selection_start,
            self.selection_end,
        )

        self.update()

    def mouseMoveEvent(self, event):
        if not self.dragging:
            return

        current = self.x_to_time(event.position().x())

        self.selection_start = min(self.drag_origin, current)
        self.selection_end = max(self.drag_origin, current)

        self.position = current

        self.positionChanged.emit(self.position)
        self.selectionChanged.emit(
            self.selection_start,
            self.selection_end,
        )

        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.fillRect(self.rect(), QColor("#20242b"))

        if self.duration <= 0:
            painter.setPen(QColor("#aaaaaa"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Set video duration to display timeline",
            )
            return

        left = 65
        right = self.width() - 15
        width = right - left

        # Timeline lane positions
        completed_y = 48
        subtitle_y = 105

        lane_height = 24

        # Lane labels
        painter.setPen(QColor("#dddddd"))
        painter.drawText(5, completed_y + 17, "DONE")
        painter.drawText(5, subtitle_y + 17, "ASS")

        # Background lanes
        painter.setPen(Qt.PenStyle.NoPen)

        painter.setBrush(QColor("#353b45"))
        painter.drawRoundedRect(
            QRectF(left, completed_y, width, lane_height),
            4, 4,
        )
        painter.drawRoundedRect(
            QRectF(left, subtitle_y, width, lane_height),
            4, 4,
        )

        # Completed ranges
        painter.setBrush(QColor("#19a66a"))

        for start, end in merge_ranges(self.completed):
            x1 = self.time_to_x(start)
            x2 = self.time_to_x(end)

            painter.drawRoundedRect(
                QRectF(
                    x1,
                    completed_y,
                    max(1, x2 - x1),
                    lane_height,
                ),
                3, 3,
            )

        # Subtitle entries (deduplicated by exact timestamps)
        painter.setBrush(QColor("#3989e8"))

        for start, end in self.get_unique_subtitle_timings():
            if start >= self.duration or end <= 0:
                continue

            x1 = self.time_to_x(max(0, start))
            x2 = self.time_to_x(min(self.duration, end))

            painter.drawRoundedRect(
                QRectF(
                    x1,
                    subtitle_y,
                    max(1.5, x2 - x1),
                    lane_height,
                ),
                2, 2,
            )

        # Selection overlay
        if self.selection_end > self.selection_start:
            x1 = self.time_to_x(self.selection_start)
            x2 = self.time_to_x(self.selection_end)

            painter.setPen(QPen(QColor("#f5c451"), 1))
            painter.setBrush(QColor(245, 196, 81, 45))

            painter.drawRect(
                QRectF(
                    x1,
                    completed_y - 5,
                    x2 - x1,
                    subtitle_y + lane_height - completed_y + 10,
                )
            )

        # Time ruler
        painter.setPen(QPen(QColor("#777f8c"), 1))
        painter.setFont(QFont("Sans Serif", 8))

        tick_count = 6

        for i in range(tick_count + 1):
            x = left + width * i / tick_count
            ms = int(self.duration * i / tick_count)

            painter.drawLine(
                int(x), 140,
                int(x), 145,
            )

            painter.setPen(QColor("#aeb5c0"))
            painter.drawText(
                int(x) - 25,
                163,
                50,
                18,
                Qt.AlignmentFlag.AlignCenter,
                format_time(ms)[:8],
            )

            painter.setPen(QPen(QColor("#777f8c"), 1))

        # Playhead
        playhead_x = self.time_to_x(self.position)

        painter.setPen(
            QPen(QColor("#ff5555"), 2)
        )

        painter.drawLine(
            int(playhead_x),
            30,
            int(playhead_x),
            135,
        )

        painter.setBrush(QColor("#ff5555"))
        painter.drawEllipse(
            QRectF(playhead_x - 4, 25, 8, 8)
        )


# ---------------------------------------------------------------------
# Main application
# ---------------------------------------------------------------------

class SubtitleTracker(QMainWindow):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("Subtitle Progress Tracker")
        self.resize(1100, 620)

        self.duration = 0
        self.subtitles = []
        self.ass_path = None

        self.setup_ui()
        self.refresh()

    def setup_ui(self):
        root = QWidget()
        self.setCentralWidget(root)

        layout = QVBoxLayout(root)

        # -------------------------------------------------------------
        # Top controls
        # -------------------------------------------------------------

        controls = QHBoxLayout()

        self.duration_edit = QLineEdit("00:24:00.000")
        self.duration_edit.setPlaceholderText("HH:MM:SS.mmm")

        set_duration_btn = QPushButton("Set duration")
        set_duration_btn.clicked.connect(self.set_duration)

        load_ass_btn = QPushButton("Load ASS")
        load_ass_btn.clicked.connect(self.load_ass)

        load_project_btn = QPushButton("Open project")
        load_project_btn.clicked.connect(self.load_project)

        save_project_btn = QPushButton("Save project")
        save_project_btn.clicked.connect(self.save_project)

        controls.addWidget(QLabel("Video duration:"))
        controls.addWidget(self.duration_edit)
        controls.addWidget(set_duration_btn)
        controls.addStretch()
        controls.addWidget(load_ass_btn)
        controls.addWidget(load_project_btn)
        controls.addWidget(save_project_btn)

        layout.addLayout(controls)

        # -------------------------------------------------------------
        # Timeline
        # -------------------------------------------------------------

        self.timeline = TimelineWidget()
        self.timeline.selectionChanged.connect(
            self.on_selection_changed
        )
        self.timeline.positionChanged.connect(
            self.on_position_changed
        )

        layout.addWidget(self.timeline)

        # -------------------------------------------------------------
        # Information
        # -------------------------------------------------------------

        info = QHBoxLayout()

        self.position_label = QLabel("Position: 00:00:00.000")
        self.selection_label = QLabel("Selection: none")

        info.addWidget(self.position_label)
        info.addStretch()
        info.addWidget(self.selection_label)

        layout.addLayout(info)

        # -------------------------------------------------------------
        # Lower panels
        # -------------------------------------------------------------

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Completed range editor
        completed_group = QGroupBox("Completed ranges")
        completed_layout = QVBoxLayout(completed_group)

        self.ranges_edit = QPlainTextEdit()
        self.ranges_edit.setPlaceholderText(
            "One completed range per line:\n\n"
            "00:01:00.000 - 00:03:00.000\n"
            "00:10:00.000 - 00:12:00.000"
        )

        self.ranges_edit.textChanged.connect(
            self.on_ranges_changed
        )

        completed_layout.addWidget(self.ranges_edit)

        completed_layout.addWidget(
            QLabel("Completed intervals and durations:")
        )

        self.completed_list = QPlainTextEdit()
        self.completed_list.setReadOnly(True)
        self.completed_list.setMaximumHeight(130)

        completed_layout.addWidget(self.completed_list)

        mark_btn = QPushButton("Mark selected range as completed")
        mark_btn.clicked.connect(self.mark_selected)

        completed_layout.addWidget(mark_btn)

        # Statistics and unfinished ranges
        stats_group = QGroupBox("Progress / unfinished ranges")
        stats_layout = QVBoxLayout(stats_group)

        self.progress_label = QLabel("Coverage: 0%")

        self.total_duration_label = QLabel("Total duration: 00:00:00.000")
        self.finished_duration_label = QLabel("Finished: 00:00:00.000")
        self.unfinished_duration_label = QLabel("Unfinished: 00:00:00.000")

        self.subtitle_label = QLabel("Unique subtitle blocks: 0")

        stats_layout.addWidget(self.progress_label)
        stats_layout.addWidget(self.total_duration_label)
        stats_layout.addWidget(self.finished_duration_label)
        stats_layout.addWidget(self.unfinished_duration_label)
        stats_layout.addWidget(self.subtitle_label)

        self.unfinished_list = QPlainTextEdit()
        self.unfinished_list.setReadOnly(True)

        stats_layout.addWidget(
            QLabel("Unfinished intervals:")
        )
        stats_layout.addWidget(self.unfinished_list)

        splitter.addWidget(completed_group)
        splitter.addWidget(stats_group)

        splitter.setSizes([550, 550])

        layout.addWidget(splitter)

        # -------------------------------------------------------------
        # Status
        # -------------------------------------------------------------

        self.status = QLabel("Ready")
        layout.addWidget(self.status)

    # -----------------------------------------------------------------
    # Data updates
    # -----------------------------------------------------------------

    def set_duration(self):
        try:
            duration = parse_time(
                self.duration_edit.text()
            )

            if duration <= 0:
                raise ValueError("Duration must be positive")

            self.duration = duration

            self.refresh()

        except ValueError as e:
            QMessageBox.warning(
                self,
                "Invalid duration",
                str(e),
            )

    def load_ass(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open ASS file",
            "",
            "Advanced SubStation Alpha (*.ass);;All files (*)",
        )

        if not path:
            return

        try:
            text = Path(path).read_text(
                encoding="utf-8-sig"
            )

            # Use your existing parser.
            subtitles = list(dropout_parse_ass(text))

            self.subtitles = subtitles
            self.ass_path = path

            self.refresh()

            self.status.setText(
                f"Loaded {len(subtitles)} subtitle entries: {path}"
            )

        except Exception as e:
            QMessageBox.critical(
                self,
                "ASS parsing error",
                str(e),
            )

    def on_ranges_changed(self):
        try:
            ranges = parse_ranges(
                self.ranges_edit.toPlainText()
            )

            self.timeline.completed = ranges

            self.status.setText("Completed ranges updated")
            self.refresh_statistics()
            self.timeline.update()

        except ValueError as e:
            self.status.setText(str(e))

    def on_selection_changed(self, start, end):
        if end > start:
            self.selection_label.setText(
                f"Selection: {format_time(start)} - "
                f"{format_time(end)}"
            )
        else:
            self.selection_label.setText("Selection: none")

    def on_position_changed(self, position):
        self.position_label.setText(
            f"Position: {format_time(position)}"
        )

    # -----------------------------------------------------------------
    # Completed ranges
    # -----------------------------------------------------------------

    def mark_selected(self):
        start = self.timeline.selection_start
        end = self.timeline.selection_end

        if end <= start:
            QMessageBox.information(
                self,
                "No selection",
                "Drag on the timeline to select a range first.",
            )
            return

        ranges = parse_ranges(
            self.ranges_edit.toPlainText()
        )

        ranges.append((start, end))
        ranges = merge_ranges(ranges)

        self.ranges_edit.setPlainText(
            "\n".join(
                f"{format_time(s)} - {format_time(e)}"
                for s, e in ranges
            )
        )

        self.timeline.selection_start = 0
        self.timeline.selection_end = 0
        self.timeline.update()

    # -----------------------------------------------------------------
    # Statistics
    # -----------------------------------------------------------------

    def refresh_statistics(self):
        if self.duration <= 0:
            return

        ranges = merge_ranges(
            self.timeline.completed
        )

        covered = sum(
            end - start
            for start, end in ranges
        )

        unfinished = get_unfinished_ranges(
            self.duration,
            ranges,
        )

        unfinished_duration = sum(
            end - start
            for start, end in unfinished
        )

        percentage = covered / self.duration * 100

        # Overall statistics
        self.progress_label.setText(
            f"Coverage: {percentage:.2f}%"
        )

        self.total_duration_label.setText(
            f"Total duration: {format_time(self.duration)}"
        )

        self.finished_duration_label.setText(
            f"Finished duration: {format_time(covered)}"
        )

        self.unfinished_duration_label.setText(
            f"Unfinished duration: {format_time(unfinished_duration)}"
        )

        # Completed intervals with individual durations
        completed_text = "\n".join(
            f"{format_time(start)} - {format_time(end)}"
            f"  ({format_time(end - start)})"
            for start, end in ranges
        )

        self.completed_list.setPlainText(
            completed_text or "No completed intervals"
        )

        # Unfinished intervals with individual durations
        unfinished_text = "\n".join(
            f"{format_time(start)} - {format_time(end)}"
            f"  ({format_time(end - start)})"
            for start, end in unfinished
        )

        self.unfinished_list.setPlainText(
            unfinished_text or "No unfinished intervals"
        )

        # Count unique timestamp pairs, not raw ASS entries
        unique_count = len(
            self.timeline.get_unique_subtitle_timings()
        )

        self.subtitle_label.setText(
            f"Unique subtitle blocks: {unique_count} "
            f"(raw entries: {len(self.subtitles)})"
        )

    def refresh(self):
        self.timeline.set_data(
            self.duration,
            parse_ranges(
                self.ranges_edit.toPlainText()
            ),
            self.subtitles,
        )

        self.refresh_statistics()

    # -----------------------------------------------------------------
    # Project persistence
    # -----------------------------------------------------------------

    def save_project(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save project",
            "",
            "Subtitle Tracker Project (*.json)",
        )

        if not path:
            return

        try:
            project_path = Path(path).resolve()

            ranges = parse_ranges(
                self.ranges_edit.toPlainText()
            )

            ass_path = None

            if self.ass_path:
                ass_path = Path(self.ass_path).resolve()

                try:
                    ass_path = str(
                        ass_path.relative_to(project_path.parent)
                    )
                except ValueError:
                    # ASS file is outside the project directory.
                    # Store a relative path using .. where necessary.
                    ass_path = Path(
                        __import__("os").path.relpath(
                            ass_path,
                            project_path.parent,
                        )
                    ).as_posix()

            data = {
                "duration": self.duration,
                "completed": ranges,
                "ass_path": ass_path,
            }

            project_path.write_text(
                json.dumps(data, indent=2),
                encoding="utf-8",
            )

            self.status.setText(
                f"Project saved: {project_path}"
            )

        except Exception as e:
            QMessageBox.critical(
                self,
                "Save error",
                str(e),
            )

    def load_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open project",
            "",
            "Subtitle Tracker Project (*.json)",
        )

        if not path:
            return

        try:
            project_path = Path(path).resolve()

            data = json.loads(
                project_path.read_text(encoding="utf-8")
            )

            self.duration = int(data["duration"])

            ranges = [
                (int(s), int(e))
                for s, e in data["completed"]
            ]

            self.ranges_edit.setPlainText(
                "\n".join(
                    f"{format_time(s)} - {format_time(e)}"
                    for s, e in ranges
                )
            )

            self.duration_edit.setText(
                format_time(self.duration)
            )

            stored_ass_path = data.get("ass_path")

            self.ass_path = None
            self.subtitles = []

            if stored_ass_path:
                ass_path = (
                    project_path.parent / stored_ass_path
                ).resolve()

                if ass_path.exists():
                    text = ass_path.read_text(
                        encoding="utf-8-sig"
                    )

                    self.subtitles = list(
                        dropout_parse_ass(text)
                    )

                    self.ass_path = str(ass_path)
                else:
                    QMessageBox.warning(
                        self,
                        "ASS file not found",
                        f"Could not find ASS file:\n{ass_path}",
                    )

            self.refresh()

            self.status.setText(
                f"Project loaded: {project_path}"
            )

        except Exception as e:
            QMessageBox.critical(
                self,
                "Project loading error",
                str(e),
            )


# ---------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------

if __name__ == "__main__":
    app = QApplication(sys.argv)

    window = SubtitleTracker()
    window.show()

    sys.exit(app.exec())
