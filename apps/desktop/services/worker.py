"""通用后台任务。

实现为守护线程 + Qt 信号：任务在 Python 线程里执行，结果经信号投递回 GUI 线程。
不用 QThread 的原因：QThread 对象在线程仍运行时被析构会直接 abort 进程，
应用退出时只要有未完成的耗时任务（长音频转写、首次加载语音模型）就会崩溃；
守护线程在解释器退出时被直接丢弃，不触发该问题。
"""
import logging
import threading
import time

from PySide6.QtCore import QObject, Qt, Signal, Slot

log = logging.getLogger("app.worker")


class Worker(QObject):
    _completed = Signal(bool, object)

    def __init__(self, fn, parent=None, done=None, failed=None, finished=None):
        super().__init__(parent)
        self._fn = fn
        self._done = done
        self._failed = failed
        self._finished = finished
        self._completed.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._thread = threading.Thread(target=self._run, daemon=True, name="app-worker")

    def start(self):
        self._thread.start()

    def wait(self, timeout_ms: int = 3000) -> bool:
        """等待任务结束，返回是否已结束。"""
        self._thread.join(timeout_ms / 1000)
        return not self._thread.is_alive()

    def _run(self):
        try:
            ok, value = True, self._fn()
        except Exception as exc:
            log.exception("worker error")
            ok, value = False, str(exc)
        try:
            self._completed.emit(ok, value)
        except RuntimeError:
            pass  # 应用已退出，Qt 父对象已销毁

    @Slot(bool, object)
    def _deliver(self, ok, value):
        """一次排队投递，所有回调和资源释放在创建 Worker 的线程顺序完成。"""
        try:
            callback = self._done if ok else self._failed
            if callback is not None:
                callback(value)
        finally:
            finished = self._finished
            self._fn = self._done = self._failed = self._finished = None
            self.deleteLater()
            if finished is not None:
                finished()


def run_task(parent: QObject, fn, done=None, failed=None, finished=None):
    """由 Qt 父对象持有任务，结果投递完毕后在 GUI 线程释放。"""
    Worker(fn, parent, done, failed, finished).start()


def wait_for_tasks(parent: QObject, timeout_ms: int = 3000):
    """所有未结束的任务共享同一份退出等待时间。"""
    deadline = time.monotonic() + timeout_ms / 1000
    for worker in parent.findChildren(Worker):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        worker.wait(int(remaining * 1000))


class LatestRequest(QObject):
    """只投递最新请求的结果和错误。允许新查询越过慢请求，连续操作最多再保留一次提交。"""

    def __init__(self, parent):
        super().__init__(parent)
        self._running = 0
        self._pending = None
        self._generation = 0

    def invalidate(self):
        self._generation += 1
        self._pending = None

    def submit(self, fn, done, failed):
        self.invalidate()
        self._pending = (fn, done, failed)
        self._dispatch()

    def _dispatch(self):
        if self._running >= 2 or self._pending is None:
            return
        fn, done, failed = self._pending
        self._pending = None
        self._running += 1
        gen = self._generation

        def deliver(callback):
            def receive(value):
                if gen == self._generation:
                    callback(value)
            return receive

        run_task(self, fn, deliver(done), deliver(failed), self._finished)

    @Slot()
    def _finished(self):
        self._running -= 1
        self._dispatch()
