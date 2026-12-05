from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEventLoop, QSettings, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QSizePolicy

from file_searcher.copier import CopyOptions
from file_searcher.main_window import CopyTaskDialog, MainWindow


class CopyUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.source = self.base / "source"
        self.dest = self.base / "dest"
        self.source.mkdir()
        (self.source / "one.txt").write_text("one", encoding="utf-8")
        (self.source / "nested").mkdir()
        (self.source / "nested" / "two.txt").write_text("two", encoding="utf-8")
        (self.source / "ignore.log").write_text("log", encoding="utf-8")
        self.settings = QSettings(
            str(self.base / "settings.ini"), QSettings.Format.IniFormat
        )
        self.window = MainWindow(
            database_path=self.base / "history.db",
            settings=self.settings,
            favorites_root=self.base / "favorites",
        )
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        for run in list(self.window._runs.values()):
            if run.worker is not None and run.active:
                run.worker.stop()
                run.worker.wait(5000)
        self.window._really_quit = True
        self.window.close()
        self.app.processEvents()
        self.tmp.cleanup()

    def _wait_for_copy(self) -> None:
        # 复制任务在自己的标签页里运行；这里等到所有复制线程结束。
        pending = [
            run.worker
            for run in self.window._runs_of("copy")
            if run.active and run.worker is not None
        ]
        self.assertTrue(pending, "复制任务没有启动")
        deadline = QEventLoop()
        QTimer.singleShot(15000, deadline.quit)
        for worker in pending:
            worker.finished.connect(deadline.quit)
        deadline.exec()
        QTest.qWait(250)
        self.app.processEvents()

    def test_copy_tab_runs_and_saves_history(self) -> None:
        self.window._show_tab("copy")
        self.window.copy_source_edit.setText(str(self.source))
        self.window.copy_destination_edit.setText(str(self.dest))
        self.window.copy_mode_combo.setCurrentIndex(
            self.window.copy_mode_combo.findData("flatten")
        )
        self.window.copy_suffix_filters_edit.setText(".txt")
        self.window.copy_task_name_edit.setText("测试复制")
        self.window._start_copy()
        self._wait_for_copy()

        self.assertTrue((self.dest / "one.txt").is_file())
        self.assertTrue((self.dest / "two.txt").is_file())
        self.assertFalse((self.dest / "ignore.log").exists())
        runs = self.window.database.list_copy_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].copied_count, 2)
        self.assertEqual(runs[0].task_name, "测试复制")
        self.assertEqual(self.window.copy_history_table.rowCount(), 1)
        self.assertEqual(self.window.copy_log_table.rowCount(), 2)
        self.assertEqual(self.window.copy_progress_bar.value(), 100)
        self.assertIn("复制完成", self.window.copy_phase_label.text())
        # 复制结果页不再有“复制结果”标题和角标：任务标签页的标题上有状态。
        current = self.window.copy_results_tabs.current_key()
        index = self.window.copy_results_tabs.index_of(current)
        self.assertIn("已完成", self.window.copy_results_tabs.tabText(index))
        self.assertEqual(self.window.copy_runs_count_badge.text(), "1 条")

    def test_start_button_click_starts_copy(self) -> None:
        """A real button click used to pass ``checked`` as the task record."""

        self.window.copy_source_edit.setText(str(self.source))
        self.window.copy_destination_edit.setText(str(self.dest))
        self.window.copy_mode_combo.setCurrentIndex(
            self.window.copy_mode_combo.findData("flatten")
        )
        self.window.copy_suffix_filters_edit.setText(".txt")
        self.window.copy_start_button.click()
        # 每个复制任务在自己的标签页里运行。
        self.assertTrue(
            any(run.active for run in self.window._runs_of("copy")),
            "复制任务没有启动",
        )
        self._wait_for_copy()

        self.assertTrue((self.dest / "one.txt").is_file())
        self.assertTrue((self.dest / "two.txt").is_file())
        runs = self.window.database.list_copy_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].copied_count, 2)
        self.assertIn("复制完成", self.window.copy_phase_label.text())

    def test_copy_task_dialog_and_schedule_table(self) -> None:
        options = CopyOptions(
            source=str(self.source),
            destination=str(self.dest),
            mode="overwrite",
            filename_filters=("one", "two"),
            suffix_filters=(".txt",),
        )
        dialog = CopyTaskDialog(self.window, options=options, name="收藏复制")
        dialog.name_edit.setText("收藏复制")
        dialog.interval_spin.setValue(45)
        dialog.enabled_checkbox.setChecked(True)
        dialog.accept()
        values = dialog.values()
        self.assertEqual(values["name"], "收藏复制")
        self.assertEqual(values["interval_minutes"], 45)
        self.assertTrue(values["enabled"])
        self.assertEqual(values["options"].filename_filters, ("one", "two"))

        task_id = self.window.database.create_copy_task(
            values["name"],
            values["options"],
            schedule_enabled=values["enabled"],
            interval_minutes=values["interval_minutes"],
            start_at=values["start_at"],
        )
        self.window._refresh_copy_tasks(select_id=task_id)
        self.assertEqual(self.window.copy_task_table.rowCount(), 1)
        self.assertEqual(
            self.window.copy_task_table.item(0, 0).text(), "收藏复制"
        )
        self.assertEqual(
            self.window.copy_task_table.item(0, 2).text(), str(self.dest)
        )
        self.assertEqual(self.window.copy_schedule_badge.text(), "1 个任务")
        # 搜索任务 / 复制任务共用同一页，用分段按钮切换，不再有子标签。
        self.assertEqual(self.window.schedule_segments.count(), 2)
        self.window.copy_task_table.selectRow(0)
        self.app.processEvents()
        selected = self.window._selected_copy_task()
        self.assertIsNotNone(selected)
        self.assertEqual(selected.mode, "overwrite")
        self.assertTrue(self.window.copy_task_edit_button.isEnabled())

    def test_copy_result_tab_is_separate_and_stable(self) -> None:
        self.window._show_tab("copy")
        self.app.processEvents()
        labels = (
            self.window.copy_counters_label,
            self.window.copy_current_label,
            self.window.copy_speed_label,
            self.window.copy_phase_label,
        )
        widths = [label.width() for label in labels]
        card_height = self.window.copy_progress_bar.parentWidget().height()
        self.window._on_copy_progress(
            {
                "phase": "copying",
                "percent": 1.0,
                "done_files": 1,
                "total_files": 123456,
                "copied": 1,
                "skipped": 0,
                "failed": 0,
                "current": "C:/a/very/long/path/for/testing.jpg",
                "speed": 1024,
                "done_bytes": 1024,
                "total_bytes": 999999999,
            }
        )
        self.app.processEvents()
        self.window._on_copy_progress(
            {
                "phase": "copying",
                "percent": 99.0,
                "done_files": 123456,
                "total_files": 123456,
                "copied": 120000,
                "skipped": 3000,
                "failed": 456,
                "current": "C:/b.jpg",
                "speed": 987654321,
                "done_bytes": 999999999,
                "total_bytes": 999999999,
            }
        )
        self.app.processEvents()
        self.assertEqual([label.width() for label in labels], widths)
        self.assertEqual(
            self.window.copy_progress_bar.parentWidget().height(), card_height
        )
        self.assertEqual(self.window.copy_counters_label.minimumSizeHint().width(), 0)
        self.assertEqual(self.window.copy_current_label.minimumSizeHint().width(), 0)
        self.assertEqual(self.window.copy_speed_label.minimumSizeHint().width(), 0)

    def test_tab_order_is_saved_and_restored(self) -> None:
        self.window._show_tab("records")
        self.window.copy_segments.set_current_index(2)
        self.app.processEvents()
        bar = self.window.tabs.tabBar()
        bar.moveTab(0, 4)
        self.app.processEvents()
        # 拖动后当前页跟着移动，这里显式回到“记录”页再保存。
        self.window._show_tab("records")
        self.app.processEvents()
        expected = self.window._tab_order_keys()
        saved_order = [
            str(self.window.tabs.tabBar().tabData(i))
            for i in range(self.window.tabs.tabBar().count())
        ]
        self.assertEqual(saved_order, expected)
        # 拖动后 key 顺序变化，但标签与页面仍然一一对应
        self.assertEqual(saved_order[4], "search")
        self.assertEqual(bar.tabText(4), "搜索")
        self.assertIs(self.window.tabs.widget(4), self.window.search_tab)
        self.window._save_tab_order()
        self.window._save_settings()
        self.settings.sync()

        other = MainWindow(
            database_path=self.base / "history2.db",
            settings=self.settings,
            favorites_root=self.base / "favorites2",
        )
        try:
            self.assertEqual(other._tab_order_keys(), expected)
            self.assertIs(other.tabs.widget(4), other.search_tab)
            self.assertEqual(other.tabs.tabText(4), "搜索")
            self.assertEqual(
                other.tabs.tabBar().tabData(other.tabs.currentIndex()),
                "records",
            )
            # Ctrl+N 按当前显示位置选择，拖动后依然正确。
            other._show_tab_at(5)
            self.assertEqual(
                other.tabs.tabBar().tabData(other.tabs.currentIndex()), "search"
            )
            other._show_tab_at(1)
            self.assertEqual(
                other.tabs.tabBar().tabData(other.tabs.currentIndex()), "copy"
            )
        finally:
            other._really_quit = True
            other.close()
            self.app.processEvents()


    def test_copy_schedule_due_and_future_start(self) -> None:
        from datetime import datetime, timedelta

        from file_searcher.copier import CopyOptions

        start_at = (datetime.now().astimezone() + timedelta(days=1)).isoformat(
            timespec="seconds"
        )
        task_id = self.window.database.create_copy_task(
            "定时复制",
            CopyOptions(
                source=str(self.source),
                destination=str(self.dest),
                mode="mirror",
            ),
            schedule_enabled=True,
            interval_minutes=1,
            start_at=start_at,
        )
        task = self.window.database.get_copy_task(task_id)
        self.assertFalse(self.window._copy_task_due(task))

        self.window.database.update_copy_task(
            task_id,
            "定时复制",
            task.options(),
            schedule_enabled=True,
            interval_minutes=1,
            start_at="",
        )
        self.window.database.mark_copy_task_run(
            task_id,
            run_at=(
                datetime.now().astimezone() - timedelta(hours=2)
            ).isoformat(timespec="seconds"),
            status="已完成",
            copied_count=0,
            failed_count=0,
        )
        task = self.window.database.get_copy_task(task_id)
        self.assertTrue(self.window._copy_task_due(task))

    # ---- 单文件进度 ---------------------------------------------------------
    def _copy_run_page(self):
        """起一次复制并返回它的运行页（不等待完成）。"""
        self.window._show_tab("copy")
        self.window.copy_source_edit.setText(str(self.source))
        self.window.copy_destination_edit.setText(str(self.dest))
        self.window._start_copy()
        run = self.window._runs_of("copy")[0]
        return run, run.page

    def test_copy_run_page_has_single_file_progress(self) -> None:
        """每个复制任务页都有一根“单个文件”进度条。"""

        run, page = self._copy_run_page()
        try:
            bar = page.property("file_progress_bar")
            self.assertIsNotNone(bar)
            self.assertEqual(bar.objectName(), "CopyFileProgress")
            phase = page.property("file_phase_label")
            self.assertEqual(phase.text(), "单个文件")
            # 总进度条与单文件进度条是两个不同的控件。
            self.assertIsNot(bar, page.property("progress_bar"))
            self.assertTrue(hasattr(page.property("file_counters_label"), "setText"))
        finally:
            if run.worker is not None:
                run.worker.stop()
                run.worker.wait(5000)
            self.app.processEvents()

    def test_single_file_progress_tracks_current_file_bytes(self) -> None:
        """复制大文件时，单文件进度按“当前文件已复制字节 / 该文件大小”前进。"""

        big = self.source / "big.bin"
        # 文件要够大才有多帧进度：小文件在缓存里几乎瞬间复制完。
        big.write_bytes(b"z" * (320 * 1024 * 1024))
        run, page = self._copy_run_page()
        seen: list[tuple[int, int, float]] = []
        # 在 worker 的信号上再挂一个槽，拿到界面收到的同一份 payload。
        worker = run.worker
        worker.progress_ready.connect(
            lambda payload: (
                payload.get("current") == str(big)
                and seen.append(
                    (
                        int(payload.get("file_done", 0)),
                        int(payload.get("file_size", 0)),
                        float(payload.get("file_percent", 0.0)),
                    )
                )
            )
        )
        self._wait_for_copy()

        self.assertTrue(seen, "没有收到 big.bin 的进度")
        sizes = {size for _done, size, _pct in seen}
        self.assertEqual(sizes, {320 * 1024 * 1024})
        self.assertGreaterEqual(max(pct for _d, _s, pct in seen), 99.0)
        # 进度必须按字节递增；有中间值时还要能落在 0~100 之间。
        done_values = [done for done, _s, _p in seen]
        self.assertEqual(done_values, sorted(done_values))
        self.assertGreater(done_values[0], -1)
        if len(seen) > 2:
            self.assertTrue(
                any(0.0 < pct < 100.0 for _d, _s, pct in seen),
                f"单文件进度没有中间值：{seen[:8]}",
            )

    def test_single_file_progress_bar_and_counters_are_updated(self) -> None:
        """界面上的单文件进度条与计数文案会跟着进度变化。"""

        run, page = self._copy_run_page()
        payload = {
            "phase": "copying",
            "current": str(self.source / "one.txt"),
            "copied": 0,
            "skipped": 0,
            "failed": 0,
            "done_files": 0,
            "total_files": 2,
            "done_bytes": 512,
            "total_bytes": 1024,
            "percent": 0.0,
            "speed": 0.0,
            "file_size": 1024,
            "file_done": 512,
            "file_percent": 50.0,
        }
        self._stop_run(run)
        # _on_copy_progress 通过 sender() 找运行页；这里把它指向本次运行。
        original_running = self.window._running_for
        self.window._running_for = lambda _sender: run
        try:
            self.window._on_copy_progress(payload)
        finally:
            self.window._running_for = original_running
            self.app.processEvents()

        bar = page.property("file_progress_bar")
        self.assertEqual(bar.value(), 50)
        counters = page.property("file_counters_label")
        self.assertIn("512 B", counters.text())
        self.assertIn("50%", counters.text())

    def _stop_run(self, run) -> None:
        if run.worker is not None and run.active:
            run.worker.stop()
            run.worker.wait(5000)
        self.app.processEvents()

    def test_copy_page_progress_bars_visible_in_small_window(self) -> None:
        """最小窗口下三段进度条都要在可视区里，不能被挤出屏幕。"""

        big = self.source / "big.bin"
        big.write_bytes(b"z" * (24 * 1024 * 1024))
        self.window.resize(self.window.minimumWidth(), self.window.minimumHeight())
        run, page = self._copy_run_page()
        try:
            self.app.processEvents()
            viewport = page.scroll_area.viewport()
            for name in ("scan_progress_bar", "progress_bar", "file_progress_bar"):
                bar = page.property(name)
                self.assertTrue(bar.isVisible(), f"{name} 不可见")
                top = bar.mapTo(viewport, bar.rect().topLeft()).y()
                self.assertGreaterEqual(top, 0, f"{name} 跑到视口上方")
                self.assertLess(
                    top + bar.height(),
                    viewport.height(),
                    f"{name} 被挤出视口下方",
                )
        finally:
            if run.worker is not None:
                run.worker.stop()
                run.worker.wait(5000)
            self.app.processEvents()

    def test_two_progress_bars_are_not_squashed(self) -> None:
        """两段复制进度条要有正常高度（样式表不许把它们压成细线）。"""

        run, page = self._copy_run_page()
        try:
            self.assertGreaterEqual(
                page.layoutMinimumHeight(),
                300,
                "复制页内容高度不足，进度区会被压扁",
            )
            for name in ("progress_bar", "file_progress_bar"):
                bar = page.property(name)
                # 两段进度条都用可见的独立高度，而不是 4px 的细线。
                self.assertEqual(
                    bar.sizePolicy().verticalPolicy(),
                    QSizePolicy.Policy.Fixed,
                    f"{name} 高度策略可被压缩",
                )
        finally:
            if run.worker is not None:
                run.worker.stop()
                run.worker.wait(5000)
            self.app.processEvents()

    def test_copy_page_has_no_title_or_empty_tab_label(self) -> None:
        """复制结果页不再写“复制结果”标题，也没有“暂无任务”标签。"""

        from PyQt6.QtWidgets import QLabel

        page = self.window.copy_results_tab
        texts = [
            label.text()
            for label in page.findChildren(QLabel)
            if label.isVisible()
        ]
        self.assertNotIn("复制结果", texts)
        self.assertFalse(any("暂无" in text for text in texts))
        labels = [self.window.copy_results_tabs.tabText(i) for i in range(1)]
        self.assertEqual(labels, [""])


if __name__ == "__main__":
    unittest.main()
